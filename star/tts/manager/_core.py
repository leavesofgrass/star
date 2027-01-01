"""The speech service's logic, without its thread.

:class:`SpeechCore` reads a document aloud one utterance at a time and says
where the voice is.  It never waits: each command changes its state, and
:meth:`SpeechCore.step` does what is due and returns when to call it again.
``_service.py`` runs it on a thread; the tests run it under a fake clock.

There is one way back from everything that interrupts an utterance (a pause, a
moved cursor, a new rate, a failed engine): cut the utterance at the last word
known to be heard, and speak what is left.  A word may repeat; none is skipped.
"""
from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING, Any, Callable, Deque, Dict, Optional, Sequence, Set, Tuple, Union,
)

from ...ttstext import narration
from ...ttstext.narration import Plan, Utterance
from .. import status
from ..status import Position, Status
from ._engine import WORD, Engine, Event
from ._pacer import WordPacer, word_at, word_interval
from ._planner import Planner
from ._rates import RateMeter

if TYPE_CHECKING:
    from . import TTSManager

__all__ = ["LOOKAHEAD", "MAX_RESTARTS", "REPEAT_SECONDS", "STALL_SECONDS", "SpeechCore"]

#: Utterances kept ready after the one being spoken.
LOOKAHEAD = 2
#: An engine that gives no sign of life for this long has stalled.
STALL_SECONDS = 12.0
#: Restarts of one sentence before another engine takes over.
MAX_RESTARTS = 3
#: The same message is not sent twice within this many seconds.
REPEAT_SECONDS = 3.0

#: A word longer than this, such as a web address, may take long to say.
_LONG_WORD = 20

_IDLE, _READING, _PAUSED = "idle", "reading", "paused"


@dataclass(slots=True)
class _Item:
    """An utterance that waits for its turn."""

    #: What is left to speak of it.
    utterance: Utterance
    #: The plan it came from, or None for a short text of star's own.
    plan: Optional[Plan]
    #: The utterance before any part of it was cut off.
    whole: Utterance
    #: True for the message that another engine took over.
    notice: bool = False


@dataclass(slots=True)
class _Playing:
    """The utterance the engine is speaking."""

    item: _Item
    utterance: Utterance
    words: Tuple[Tuple[int, int], ...]
    pacer: WordPacer
    rate: int
    #: When the engine has stalled, unless it gives a sign of life first.
    limit_at: float = math.inf
    #: The last source range sent for it, in a tuple, or empty.
    sent: Tuple[Any, ...] = ()

    @property
    def uid(self) -> Tuple[int, int]:
        return (self.utterance.generation, self.utterance.chunk)


class SpeechCore:
    """Reads aloud through the engine that *manager* has chosen.

    *post* takes each :class:`Position` and :class:`Status`.  *wake* is called,
    on any thread, when the engine has reported something and :meth:`step`
    should run.  *call_on_ui* runs a function on the window's thread, for the
    engine that works only there.  Everything else is called on one thread.
    """

    def __init__(
        self,
        manager: TTSManager,
        post: Callable[[Union[Position, Status]], None],
        *,
        wake: Callable[[], None] = lambda: None,
        call_on_ui: Optional[Callable[[Callable[[], None]], None]] = None,
        clock: Callable[[], float] = time.monotonic,
        meter: Optional[RateMeter] = None,
    ) -> None:
        self._manager = manager
        self._settings = manager.settings
        self._post = post
        self._wake = wake
        self._call_on_ui = call_on_ui
        self._clock = clock
        self._meter = meter or RateMeter()
        self._engine = self._adapt()
        self._events: Deque[Event] = deque()
        self._rate = int(self._settings["tts_rate"])
        self._state = _IDLE
        self._reading = 0
        self._began = False
        self._note = ""
        self._planner: Optional[Planner] = None
        self._queue: Deque[_Item] = deque()
        self._current: Optional[_Playing] = None
        self._generation = 0
        self._chunk = 0
        #: When the next utterance may start; later than now in a pause.
        self._start_at = 0.0
        #: What was left of that pause when the reading was paused.
        self._pause_left = 0.0
        self._paused_at = 0.0
        #: The end of the sentence that last failed, and its restarts.
        self._failed_sentence: Union[int, str, None] = None
        self._restarts = 0
        self._failed_engines: Set[type] = set()
        self._said: Dict[str, float] = {}

    # Commands ---------------------------------------------------------------

    def read(
        self,
        reading: int,
        text: str,
        start: int,
        blocks: Sequence[Any] = (),
        note: str = "",
    ) -> None:
        """Read *text* from *start* on, as reading generation *reading*.

        It replaces any reading there is.  *note* goes out with ``STARTED``.
        """
        self._clear()
        self._begin(reading, note)
        self._planner = Planner(text, start, self._settings, blocks)

    def say(self, reading: int, text: str) -> None:
        """Speak a short *text* with no highlight, as generation *reading*.

        It ends the reading there is, which hears ``STOPPED`` under its own
        generation.
        """
        self.stop()
        self._begin(reading)
        if text.strip():
            spoken = narration.announcement(text)
            self._queue.append(_Item(spoken, None, spoken))

    def stop(self) -> None:
        """Stop the reading, in a pause too."""
        if self._state != _IDLE:
            self._clear()
            self._say(status.STOPPED)

    def give_up(self, message: str) -> None:
        """Stop the reading and say why."""
        if self._state != _IDLE:
            self._clear()
            self._say(status.STOPPED, message)

    def pause(self) -> None:
        """Pause at the word being heard."""
        now = self._clock()
        if self._state == _READING:
            self._take_events(now)
        if self._state != _READING:
            return
        self._pause_left = 0.0
        if self._current is None:
            self._pause_left = max(0.0, self._start_at - now)
        elif self._engine.can_pause:
            self._engine.pause()
            self._paused_at = now
        else:
            self._take_back(self._current.pacer.resume_word(now))
        self._state = _PAUSED
        self._say(status.PAUSED)

    def resume(self) -> None:
        """Go on with a paused reading."""
        if self._state != _PAUSED:
            return
        now = self._clock()
        self._state = _READING
        if self._current is None:
            self._start_at = now + self._pause_left
        else:
            stood_still = now - self._paused_at
            self._current.pacer.shift(stood_still)
            self._current.limit_at += stood_still
            self._engine.resume()
        self._say(status.RESUMED)

    def resume_at(self, src_pos: int) -> None:
        """Go on with a paused reading from source position *src_pos*.

        A position outside what was left to read when the reading was paused
        changes nothing: it goes on from where it was.
        """
        if self._state != _PAUSED:
            return
        if self._current is not None:
            self._take_back(self._current.pacer.resume_word(self._paused_at))
        if self._seek(src_pos):
            self._pause_left = 0.0
        self.resume()

    def set_rate(self, wpm: int) -> None:
        """Follow a new rate, which the engine has been given already.

        An engine that reports its words is started again from the last one.
        Any other finishes the sentence at the old rate.
        """
        now = self._clock()
        self._rate = wpm
        if self._state == _READING:
            self._take_events(now)
        current = self._current
        if current is None:
            return
        if self._engine.live_rate:
            current.rate = wpm
        elif self._state == _READING and self._engine.words_reported == 2:
            self._take_back(current.pacer.resume_word(now))
            self._start_at = now
            self._say(status.RESTARTED)

    # The loop ---------------------------------------------------------------

    def step(self) -> Optional[float]:
        """Do what is due.  Return when to call again, or None for an event."""
        now = self._clock()
        if self._state == _READING:
            self._take_events(now)
        if self._state == _READING and self._current is None and now >= self._start_at:
            self._start_next(now)
        # Events first: a word timer must not run for speech that has failed.
        if self._state == _READING and not self._events:
            self._run_timers(now)
        return self._next_step(now)

    def _next_step(self, now: float) -> Optional[float]:
        if self._state != _READING:
            return None
        if self._events:
            return now
        current = self._current
        if current is None:
            return self._start_at
        word_at_time = current.pacer.next_at
        if word_at_time is None:
            word_at_time = self._silent_end(current)
        return min(word_at_time, current.limit_at)

    def _take_events(self, now: float) -> None:
        """Take what the engine has reported.  Old news is dropped here."""
        for _ in range(len(self._events)):
            kind, uid, start, length, error = self._events.popleft()
            current = self._current
            if current is None or uid != current.uid:
                continue
            if kind == WORD:
                i = word_at(current.words, start, length)
                if i >= 0 and current.pacer.confirm(i, now, self._interval(current)):
                    if current.pacer.seen > 1:
                        self._engine.words_reported = 2
                    self._show_word(current)
                current.limit_at = self._limit(current, now)
            elif error:
                self._fail(now, "failed")
            elif not self._engine.silent:
                self._finish_utterance(current, now)

    def _run_timers(self, now: float) -> None:
        current = self._current
        if current is None:
            return
        while current.pacer.next_at is not None and current.pacer.next_at <= now:
            if current.pacer.tick(self._interval(current)):
                self._show_word(current)
        if now >= self._silent_end(current):
            self._finish_utterance(current, now)
        elif now >= current.limit_at:
            self._fail(now, "went quiet", stalled=True)

    def _start_next(self, now: float) -> None:
        """Give the next utterance to the engine."""
        self._refill(1)
        if not self._queue:
            self._finish_reading()
            return
        engine, item = self._engine, self._queue.popleft()
        words = item.utterance.words()
        current = self._current = _Playing(
            item,
            item.utterance.stamped(self._generation, self._chunk),
            words,
            WordPacer(
                len(words),
                now,
                waits_for_event=engine.emits_words and engine.words_reported != 0,
                events_live=engine.words_reported not in (0, 1),
                max_ahead=engine.max_ahead,
            ),
            self._rate,
        )
        self._chunk += 1
        if not engine.silent:
            current.limit_at = self._limit(current, now)
        engine.speak(current.uid, current.utterance.text)
        # After the engine has its text, so that none of this delays it.
        self._refill(LOOKAHEAD)
        if engine.words_reported != 2:
            self._meter.request(engine.backend, self._rate)

    def _finish_utterance(self, current: _Playing, now: float) -> None:
        self._say_began()
        if self._engine.emits_words and len(current.words) > 2:
            self._engine.words_reported = min(current.pacer.seen, 2)
        self._current = None
        self._refill(1)
        if not self._queue:
            self._finish_reading()
            return
        self._start_at = now
        if current.item.plan is not None:
            pause = current.item.plan.pause_after(current.item.whole, self._rate)
            self._start_at += pause / 1000.0

    def _finish_reading(self) -> None:
        self._clear()
        self._say(status.FINISHED)

    def _refill(self, count: int) -> None:
        """Plan ahead until *count* utterances wait, or the text has ended."""
        while len(self._queue) < count and self._planner is not None:
            found = self._planner.more()
            if not found:
                self._planner = None
            self._queue.extend(_Item(one, plan, one) for one, plan in found)

    def _begin(self, reading: int, note: str = "") -> None:
        """Start generation *reading* with the engine the manager has now."""
        if self._engine.backend is not self._manager.backend:
            self._engine = self._adapt()
        # An engine that failed is used again once the user chooses it.
        self._failed_engines.discard(type(self._engine.backend))
        self._rate = int(self._settings["tts_rate"])
        self._reading = reading
        self._began = False
        self._note = note
        self._start_at = self._clock()
        self._state = _READING

    # Interruptions ----------------------------------------------------------

    def _clear(self) -> None:
        """Silence the engine and forget the reading."""
        self._generation += 1
        self._chunk = 0
        playing, self._current = self._current, None
        self._queue.clear()
        self._planner = None
        self._state = _IDLE
        self._failed_sentence = None
        self._restarts = 0
        if playing is not None:
            self._engine.stop()

    def _take_back(self, word: int) -> None:
        """Stop the engine and queue its utterance again, from *word* on."""
        current = self._current
        assert current is not None
        rest = current.item.utterance
        if word > 0:
            rest = rest.trim(current.words[word][0])
        item = current.item
        self._queue.appendleft(_Item(rest, item.plan, item.whole, item.notice))
        self._current = None
        self._generation += 1
        self._engine.stop()

    def _seek(self, src_pos: int) -> bool:
        """Drop what comes before *src_pos*.  False if it is not in the queue."""
        while True:
            first = True
            for count, item in enumerate(self._queue):
                cover = item.whole.src_range()
                if cover is None:
                    continue
                if first and src_pos < cover[0]:
                    return False
                first = False
                if cover[1] <= src_pos:
                    continue
                # At its first character the words star put in are spoken too.
                at = item.whole.to_spoken(src_pos) if src_pos > cover[0] else 0
                rest = item.whole.trim(at)
                if not rest.text.strip():
                    continue
                for _ in range(count + 1):
                    self._queue.popleft()
                self._queue.appendleft(_Item(rest, item.plan, item.whole))
                return True
            waiting = len(self._queue)
            self._refill(waiting + 1)
            if len(self._queue) == waiting:
                return False

    def _fail(self, now: float, reason: str, stalled: bool = False) -> None:
        """Start the failed engine again, or move on to another one.

        Only a word the engine reported counts as heard here: the timer may
        have run on while the engine was silent.
        """
        current = self._current
        assert current is not None
        cover = current.item.whole.src_range()
        sentence = current.item.whole.text if cover is None else cover[1]
        if sentence != self._failed_sentence:
            self._failed_sentence, self._restarts = sentence, 0
        # The word a restart repeats is no progress; a second stall on it is
        # not worth another twelve seconds.
        stuck = stalled and self._restarts > 0 and current.pacer.confirmed < 1
        self._take_back(current.pacer.confirmed)
        self._start_at = now
        if stuck or self._restarts >= MAX_RESTARTS:
            self._change_engine()
            return
        self._restarts += 1
        self._say(status.RESTARTED, f"Speech restarted, {self._engine.name} {reason}")

    def _change_engine(self) -> None:
        """Read on with the next engine, which says so first."""
        name = self._engine.name
        self._failed_engines.add(type(self._engine.backend))
        backend = self._manager.next_backend(self._failed_engines)
        if backend is None:
            self.give_up(f"Speech stopped, {name} failed")
            return
        self._engine = self._adapt()
        self._failed_sentence, self._restarts = None, 0
        message = f"{name} failed, using {backend.name}"
        if name == backend.name:  # star drives eSpeak and DECtalk in two ways
            message = f"{name} failed, trying it another way"
        while self._queue and self._queue[0].notice:
            self._queue.popleft()
        if self._say(status.RESTARTED, message):
            spoken = narration.announcement(message)
            self._queue.appendleft(_Item(spoken, None, spoken, notice=True))

    # Small parts ------------------------------------------------------------

    def _adapt(self) -> Engine:
        return Engine(
            self._manager.backend, self._on_event, self._settings, self._call_on_ui
        )

    def _on_event(self, event: Event) -> None:
        """Take an event from the engine, on whatever thread it comes."""
        self._events.append(event)
        self._wake()

    def _interval(self, current: _Playing) -> float:
        wpm = self._meter.wpm(self._engine.backend, current.rate)
        return word_interval(wpm, float(self._settings.get("highlight_speed", 1.0)))

    def _silent_end(self, current: _Playing) -> float:
        """Return when a silent engine is done with *current*; else infinity."""
        if not self._engine.silent or current.pacer.next_at is not None:
            return math.inf
        last_word = self._interval(current) if current.words else 0.0
        return current.pacer.shown_at + last_word

    def _limit(self, current: _Playing, now: float) -> float:
        """Return when *current* has stalled, if nothing is heard from now on.

        That is twelve seconds after the next sign of life is due.  An engine
        that reports word after word owes one at the next word.  Any other may
        say nothing until the end, so it gets ample time for all that is left.
        """
        per_word = 60.0 / self._meter.wpm(self._engine.backend, current.rate)
        heard = max(0, current.pacer.confirmed)
        start, end = current.words[heard] if current.words else (0, 0)
        if self._engine.words_reported == 2:
            words = max(0, end - start - _LONG_WORD)
        else:
            words = len(current.utterance.text) - start
        return now + STALL_SECONDS + words * per_word

    def _show_word(self, current: _Playing) -> None:
        """Send the place of the word being heard, once."""
        self._say_began()
        if not current.utterance.spans:
            return  # a short text of star's own, or text with no map
        src_range = current.utterance.to_source(*current.words[current.pacer.shown])
        if current.sent != (src_range,):
            current.sent = (src_range,)
            self._post(Position(self._reading, current.uid, src_range))

    def _say_began(self) -> None:
        """Send ``STARTED`` once, when the first speech is under way."""
        if not self._began:
            self._began = True
            self._say(status.STARTED, self._note)

    def _say(self, kind: str, message: str = "") -> bool:
        """Send a status.  False if its message was left out as a repeat."""
        now = self._clock()
        repeat = bool(message) and now - self._said.get(message, -math.inf) < REPEAT_SECONDS
        if message and not repeat:
            self._said[message] = now
        self._post(Status(kind, self._reading, "" if repeat else message))
        return not repeat
