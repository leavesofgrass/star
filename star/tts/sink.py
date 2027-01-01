"""Where star's own audio goes, and how much of it has been heard.

An engine pushes samples into an :class:`AudioSink`.  The sink counts what was
pushed and what the output has consumed, and the consumed count is the clock
that words are timed by.

Only the contract and a sink for tests are here.  Nothing in this module opens
a sound device.
"""
from __future__ import annotations

import abc

__all__ = ["AudioSink", "FakeSink"]

_BYTES_PER_SAMPLE = 2


class AudioSink(abc.ABC):
    """An output for signed 16-bit little-endian mono PCM."""

    #: Samples per second of the audio this sink takes.
    sample_rate: int

    @abc.abstractmethod
    def push(self, samples: bytes) -> None:
        """Queue *samples*, signed 16-bit little-endian mono PCM."""

    @property
    @abc.abstractmethod
    def pushed(self) -> int:
        """How many samples were pushed since the last :meth:`clear`."""

    @property
    @abc.abstractmethod
    def consumed(self) -> int:
        """How many of those samples the output has taken."""

    @abc.abstractmethod
    def pause(self) -> None:
        """Stop consuming, and keep what is queued."""

    @abc.abstractmethod
    def resume(self) -> None:
        """Go on consuming from where :meth:`pause` stopped."""

    @abc.abstractmethod
    def clear(self) -> None:
        """Drop what is queued and set both counts to 0.

        A paused sink stays paused.
        """


class FakeSink(AudioSink):
    """A sink that plays nothing: a test moves it on with :meth:`advance`."""

    def __init__(self, sample_rate: int = 22050) -> None:
        self.sample_rate = sample_rate
        self._pushed = 0
        self._consumed = 0
        self._paused = False

    def push(self, samples: bytes) -> None:
        """Count *samples* as queued.  Half a sample raises ``ValueError``."""
        count, rest = divmod(len(samples), _BYTES_PER_SAMPLE)
        if rest:
            raise ValueError("16-bit samples need an even number of bytes")
        self._pushed += count

    @property
    def pushed(self) -> int:
        return self._pushed

    @property
    def consumed(self) -> int:
        return self._consumed

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def clear(self) -> None:
        self._pushed = 0
        self._consumed = 0

    def advance(self, n: int) -> int:
        """Consume up to *n* queued samples and return how many it was.

        A paused sink consumes none.
        """
        if self._paused:
            return 0
        taken = min(max(0, n), self._pushed - self._consumed)
        self._consumed += taken
        return taken
