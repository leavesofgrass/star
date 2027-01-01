"""What the speech service tells the user interfaces.

Two counters, both called a generation, keep late news out:

* The **utterance generation** is inside the speech service.  It stamps every
  utterance given to an engine, so the service can drop an event from speech it
  has already stopped.  It is the first half of an utterance's id.
* The **reading generation** is what an interface checks.  It starts at 1 and
  rises on every new reading, and every :class:`Position` and :class:`Status`
  carries it, so an interface can ignore one that belongs to an earlier reading.
  One reading can span many utterance generations.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

__all__ = [
    "STARTED", "PAUSED", "STOPPED", "FINISHED", "RESTARTED",
    "Position", "Status",
]

# Status kinds.
#: A reading began.
STARTED = "started"
#: The reading is paused and can resume.
PAUSED = "paused"
#: The reading was stopped before its end.
STOPPED = "stopped"
#: The reading reached its end.
FINISHED = "finished"
#: The engine failed and was started again, and the reading goes on.
RESTARTED = "restarted"


@dataclass(frozen=True, slots=True)
class Position:
    """Where the reading is now.

    *utterance_id* is (generation, chunk).  *src_range* is the (start, end)
    source range being heard, or None while inserted text is spoken.
    """

    reading_generation: int
    utterance_id: Tuple[int, int]
    src_range: Optional[Tuple[int, int]]


@dataclass(frozen=True, slots=True)
class Status:
    """A change in the reading.

    *message* is for the user: meaning first, within 40 characters where it can
    be, for a 40-cell Braille display.
    """

    kind: str
    reading_generation: int
    message: str = ""
