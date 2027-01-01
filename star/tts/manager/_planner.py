"""Plans a reading a part at a time, so a whole book starts at once.

:func:`star.ttstext.narration.plan` normalizes all the text it is given.  The
planner gives it the document up to a point a few minutes ahead, and the next
part only when the reading gets near.

``plan`` drops every block when one lies past the end of its text, so each part
gets only the blocks that end inside it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Sequence, Tuple

from ...ttstext import narration
from ...ttstext.narration import Plan, Utterance

if TYPE_CHECKING:
    from ...settings import Settings

__all__ = ["PART_CHARS", "Planner"]

#: About how much text is planned at once: three minutes at the default rate.
PART_CHARS = 4000


class Planner:
    """The utterances of *text* from *start* on, in parts.

    *blocks* says where headings and the like are.  The planner reads where each
    one ends, and nothing else.  A block that the end of a part cuts in two is
    left out of that part.
    """

    def __init__(
        self, text: str, start: int, settings: Settings, blocks: Sequence[Any] = ()
    ) -> None:
        self._text = text
        self._next = max(0, start)
        self._settings = settings
        self._blocks = blocks
        self._done = False

    def more(self) -> List[Tuple[Utterance, Plan]]:
        """Return the next utterances, each with its plan.  Empty at the end.

        The last utterance of a part is not returned but planned again with the
        next one: its sentence may go on past the part, and the pause after it
        depends on what follows.
        """
        size = PART_CHARS
        while not self._done:
            end = self._part_end(size)
            self._done = end >= len(self._text)
            plan = self._plan(self._text if self._done else self._text[:end])
            found = list(plan.utterances)
            if not self._done:
                resume_at = end
                while found:
                    cover = found.pop().src_range()
                    if cover is not None:
                        resume_at = cover[0]
                        break
                if resume_at <= self._next:  # one utterance fills the part
                    size *= 2
                    continue
                self._next = resume_at
            if found:
                return [(utterance, plan) for utterance in found]
        return []

    def _plan(self, text: str) -> Plan:
        blocks = [block for block in self._blocks if block.end <= len(text)]
        if blocks:
            return narration.plan(text, self._next, self._settings, blocks)
        return narration.plan(text, self._next, self._settings)

    def _part_end(self, size: int) -> int:
        """Return where the next part ends: a blank line, a line end or a space."""
        text, low = self._text, self._next + size
        if low >= len(text):
            return len(text)
        for mark in ("\n\n", "\n", " "):
            at = text.find(mark, low, low + size)
            if at >= 0:
                return at + len(mark)
        return min(low + size, len(text))
