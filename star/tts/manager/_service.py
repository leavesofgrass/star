"""The speech service: what a user interface calls to speak.

:class:`SpeechService` is a thin loop around :class:`~._core.SpeechCore` on one
thread.  A command goes into a queue and returns at once; what happened comes
back through a second queue, which the interface empties with
:meth:`SpeechService.news`.
"""
from __future__ import annotations

import itertools
import logging
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Any, Callable, Deque, List, Optional, Sequence, Union

from ..status import Position, Status
from ._core import SpeechCore

if TYPE_CHECKING:
    from . import TTSManager

__all__ = ["SpeechService"]

_log = logging.getLogger("star.tts.service")

News = Union[Position, Status]


class SpeechService:
    """Speaks with the engine *manager* has chosen: documents and short texts.

    Call every method from the thread the interface runs on.  *on_news* is
    called on the speech thread when :meth:`news` has something; it must only
    pass the word on, for example by emitting a Qt signal.  *call_on_ui* runs a
    function on the window's thread.  Qt speech works only there, so without it
    that engine counts as failed.
    """

    def __init__(
        self,
        manager: TTSManager,
        *,
        on_news: Optional[Callable[[], None]] = None,
        call_on_ui: Optional[Callable[[Callable[[], None]], None]] = None,
    ) -> None:
        self._manager = manager
        self._on_news = on_news
        self._commands: Deque[Callable[[], None]] = deque()
        self._news: Deque[News] = deque()
        self._readings = itertools.count(1)
        self._wake = threading.Event()
        #: What :meth:`say` found out about the voice, for the next reading.
        self._note = ""
        self._closed = False
        self._thread: Optional[threading.Thread] = None
        self._core = SpeechCore(
            manager, self._news.append, wake=self._wake.set, call_on_ui=call_on_ui
        )

    def read(self, text: str, start: int = 0, blocks: Sequence[Any] = ()) -> int:
        """Read *text* from source position *start*, and return its generation.

        *text* is the document's TTS plain text.  *blocks* says where its
        headings and the like are.  A new reading replaces the one before it,
        so this is also how to skip.  Every :class:`Position` and
        :class:`Status` of this reading carries the number returned here;
        ignore those that carry another.
        """
        reading = next(self._readings)
        note = self._manager.fit_voice() or self._note
        self._note = ""
        self._send(lambda: self._core.read(reading, text, start, blocks, note))
        return reading

    def say(self, text: str) -> int:
        """Speak a short *text* with no highlight, and return its generation.

        It ends the reading.  A later ``say`` or :meth:`read` replaces it, so
        the text asked for last is the one heard.  The speech rules are not
        applied to *text*.
        """
        reading = next(self._readings)
        self._note = self._manager.fit_voice() or self._note
        self._send(lambda: self._core.say(reading, text))
        return reading

    def stop(self) -> None:
        """Stop the speech, a reading or a short text."""
        self._send(self._core.stop)

    def pause(self) -> None:
        """Pause the reading at the word being heard."""
        self._send(self._core.pause)

    def resume(self) -> None:
        """Go on with a paused reading.  The last word heard may repeat."""
        self._send(self._core.resume)

    def resume_at(self, src_pos: int) -> None:
        """Go on with a paused reading from source position *src_pos*.

        For a position before the paused sentence call :meth:`read`: here it
        goes on from where it was paused.
        """
        self._send(lambda: self._core.resume_at(src_pos))

    def set_rate(self, wpm: int) -> None:
        """Save a new rate, and use it in the reading under way."""
        self._manager.set_rate(wpm)
        self._send(lambda: self._core.set_rate(wpm))

    def news(self) -> List[News]:
        """Return what happened since the last call, oldest first."""
        found = []
        while self._news:
            found.append(self._news.popleft())
        return found

    def close(self) -> None:
        """Stop the speech and end the thread, before the interface goes."""
        self._on_news = None
        self.stop()
        self._closed = True
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _send(self, command: Callable[[], None]) -> None:
        if self._closed:
            return
        self._commands.append(command)
        self._wake.set()
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, daemon=True, name="star-speech"
            )
            self._thread.start()

    def _run(self) -> None:
        wait: Optional[float] = None
        while True:
            self._wake.wait(wait)
            self._wake.clear()
            closed = self._closed
            try:
                while self._commands:
                    self._commands.popleft()()
                due = self._core.step()
            except Exception:  # noqa: BLE001 - the thread must outlive a fault
                _log.exception("The speech service had a fault")
                self._core.give_up("Speech stopped, star had a fault")
                due = None
            wait = None if due is None else max(0.0, due - time.monotonic())
            self._pass_on()
            if closed:
                return

    def _pass_on(self) -> None:
        """Tell the interface that there is news."""
        on_news = self._on_news
        if not self._news or on_news is None:
            return
        try:
            on_news()
        except Exception:  # noqa: BLE001 - a closing window must not stop speech
            _log.exception("The interface could not take the news")
