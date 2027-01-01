"""Which word of an utterance is being heard.

Engine word events are the truth.  Between them, and for an engine that sends
none, a timer estimates: one word per interval.  :class:`WordPacer` holds both
for one utterance.  It reads no clock; the caller passes the time in.
"""
from __future__ import annotations

import bisect
from typing import Optional, Sequence, Tuple

__all__ = [
    "EVENT_FRESH", "EVENT_DEAD", "FIRST_EVENT_WAIT", "AHEAD_PACED", "AHEAD_LOOSE",
    "WordPacer", "word_at", "word_interval",
]

#: For this many seconds after a word event the highlight stays on its word.
EVENT_FRESH = 1.5
#: After this many seconds with no event the events are taken to have ended,
#: and the timer runs free.  Until then it stays near the last word heard.
EVENT_DEAD = 6.0
#: How long the first word waits for an engine that should report it.
FIRST_EVENT_WAIT = 0.75
#: Words the estimate may run past the last event, when events come as heard.
AHEAD_PACED = 1
#: The same for events that lag or come in bursts (SAPI 5).
AHEAD_LOOSE = 4


def word_interval(wpm: float, highlight_speed: float) -> float:
    """Return the seconds one word takes at *wpm*, scaled by the user's setting."""
    return 60.0 / max(1.0, wpm * max(0.1, highlight_speed))


def word_at(words: Sequence[Tuple[int, int]], start: int, length: int) -> int:
    """Return the index of the word an engine event names, or -1.

    The first word the event's range touches wins, so an engine token that
    carries leading punctuation still lands on its word.  An event just past
    the end of a word counts as that word.
    """
    end = start + max(1, length)
    i = bisect.bisect_right(words, start, key=lambda word: word[1])
    if i < len(words) and words[i][0] < end:
        return i
    if i > 0 and words[i - 1][1] == start:
        return i - 1
    return -1


class WordPacer:
    """The word being heard in one utterance of *count* words.

    *waits_for_event* holds the first word back for a short time, so that it
    shows when the audio starts.  *events_live* is False for an engine known to
    report only the start of each utterance: its event starts the timer, and
    the timer then runs free.
    """

    def __init__(
        self,
        count: int,
        now: float,
        *,
        waits_for_event: bool,
        events_live: bool,
        max_ahead: int,
    ) -> None:
        #: The word shown now, or -1 before the first.
        self.shown = -1
        #: When it was shown.
        self.shown_at = now
        #: The last word an event named, or -1.
        self.confirmed = -1
        #: How many different words events have named.
        self.seen = 0
        #: When :meth:`tick` is due, or None when there is nothing to wait for.
        self.next_at: Optional[float] = None
        if count:
            self.next_at = now + (FIRST_EVENT_WAIT if waits_for_event else 0.0)
        self._last = count - 1
        self._live = events_live
        self._ahead = max_ahead
        self._dead_at = 0.0

    def confirm(self, i: int, now: float, interval: float) -> bool:
        """Take an event for word *i*.  False if it is older than the last one."""
        if i < self.confirmed:
            return False
        if i > self.confirmed:
            self.seen += 1
        self.confirmed = self.shown = i
        self.shown_at = now
        self._dead_at = now + EVENT_DEAD
        if i >= self._last:
            self.next_at = None
        else:
            self.next_at = now + (EVENT_FRESH if self._live else interval)
        return True

    def tick(self, interval: float) -> bool:
        """Run the timer step that is due.  True if it moved to the next word."""
        at = self.next_at
        if at is None:
            return False
        if (
            self._live
            and self.confirmed >= 0
            and at < self._dead_at
            and self.shown >= self.confirmed + self._ahead
        ):
            self.next_at = self._dead_at
            return False
        self.shown += 1
        self.shown_at = at
        self.next_at = at + interval if self.shown < self._last else None
        return True

    def resume_word(self, now: float) -> int:
        """Return the word to go on from, or -1 for the start of the utterance.

        It is the last word an event named.  A timer that ran free may be a
        little ahead of the voice, so it gives the word before the one shown:
        a word may repeat, and none is skipped.
        """
        if self._live and self.confirmed >= 0 and now < self._dead_at:
            return self.confirmed
        return max(self.confirmed, self.shown - 1)

    def shift(self, seconds: float) -> None:
        """Move every time later, after the audio stood still for *seconds*."""
        self.shown_at += seconds
        self._dead_at += seconds
        if self.next_at is not None:
            self.next_at += seconds
