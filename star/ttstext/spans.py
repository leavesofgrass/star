"""Spans: how spoken text stays tied to the text it came from.

Star never lines the spoken text up with the document afterwards.  Every rule
that changes the text says, as it does so, which part of its input each part of
its output stands for.  Two rules run one after the other are joined by
:func:`compose`, so a chain of rules still points back at the document.

Every index counts Python code points.

* :class:`Span` ties one run of output to one run of input.
* :class:`Mapped` is a text with the spans that cover it.
* :class:`Rule` is a regular expression with a replacement made of pieces, and
  :func:`apply_rules` runs a list of them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable, List, NamedTuple, Optional, Sequence, Tuple, Union

__all__ = [
    "LITERAL", "EXPANDED", "INSERTED", "ELIDED",
    "Span", "Mapped", "MapBuilder", "Rule", "Piece",
    "apply_rules", "chain", "compose", "identity",
]

#: The same text in both, character for character.
LITERAL = "literal"
#: Spoken words that stand for a whole source token ("Doctor" for "Dr.").
EXPANDED = "expanded"
#: Spoken text with no source ("heading level 2, ").
INSERTED = "inserted"
#: Source text that is not spoken (Markdown stars).
ELIDED = "elided"


@dataclass(frozen=True, slots=True)
class Span:
    """Ties one run of spoken text to one run of source text."""

    spoken_start: int
    spoken_end: int
    src_start: int
    src_end: int
    kind: str


class Mapped(NamedTuple):
    """A text and the spans that tie all of it to its source."""

    text: str
    spans: Tuple[Span, ...]


#: One piece of a replacement: a string is spoken, a number keeps that group.
Piece = Union[str, int]


class MapBuilder:
    """Builds a :class:`Mapped` from left to right."""

    def __init__(self) -> None:
        self._parts: List[str] = []
        self._spans: List[Span] = []
        self._length = 0

    @property
    def last(self) -> str:
        """The last character so far, or an empty string."""
        for part in reversed(self._parts):
            if part:
                return part[-1]
        return ""

    def literal(self, text: str, start: int) -> None:
        """Add *text*, which stands in the source at *start*, as it is."""
        self.add(text, start, start + len(text), LITERAL)

    def replace(self, text: str, start: int, end: int) -> None:
        """Add *text* in place of the source from *start* to *end*.

        With no text the source is elided, and with no source the text is
        inserted.  With neither, nothing is added.
        """
        if start == end:
            self.add(text, start, start, INSERTED)
        else:
            self.add(text, start, end, EXPANDED if text else ELIDED)

    def add(self, text: str, start: int, end: int, kind: str) -> None:
        """Add *text* with the source range *start* to *end*.

        A span that shares source with the one before it is the other half of
        the same token, so the two become one expansion.
        """
        if not text and start == end:
            return
        self._parts.append(text)
        spoken, self._length = self._length, self._length + len(text)
        spans = self._spans
        while spans and start < spans[-1].src_end:
            last = spans.pop()
            spoken = last.spoken_start
            start, end = min(start, last.src_start), max(end, last.src_end)
            kind = EXPANDED if self._length > spoken else ELIDED
        if spans and spans[-1].kind == kind and kind != EXPANDED:
            last = spans[-1]
            if last.src_end == start:
                spans.pop()
                spoken, start = last.spoken_start, last.src_start
        spans.append(Span(spoken, self._length, start, end, kind))

    def extend(self, mapped: Mapped, offset: int) -> None:
        """Add *mapped*, whose source starts at *offset* in this source."""
        for span in mapped.spans:
            self.add(
                mapped.text[span.spoken_start:span.spoken_end],
                span.src_start + offset, span.src_end + offset, span.kind,
            )

    def finish(self) -> Mapped:
        """Return the text and its spans."""
        return Mapped("".join(self._parts), tuple(self._spans))


def identity(text: str, offset: int = 0) -> Mapped:
    """Return *text* unchanged, tied to the source at *offset*."""
    if not text:
        return Mapped("", ())
    return Mapped(text, (Span(0, len(text), offset, offset + len(text), LITERAL),))


def compose(first: Mapped, second: Mapped) -> Mapped:
    """Return the text of *second* tied to the source of *first*.

    *second* must have been made from the text of *first*, and its spans must
    account for all of that text.  A token one rule expanded stays one token,
    even where the next rule changed only a part of it.
    """
    built = MapBuilder()
    inner = first.spans
    at = 0  # the first inner span that is not finished with

    def elided_before(position: int) -> None:
        """Pass on the silent source that stands at *position*."""
        nonlocal at
        while at < len(inner) and inner[at].spoken_end <= position:
            span = inner[at]
            if span.kind == ELIDED and span.spoken_start == position:
                built.add("", span.src_start, span.src_end, ELIDED)
            at += 1

    def anchor(position: int) -> int:
        """Return the source position that *position* stands at."""
        for span in inner[at:]:
            if span.spoken_end > position or span.spoken_start == position:
                if span.kind == LITERAL:
                    return span.src_start + position - span.spoken_start
                return span.src_start
        return inner[-1].src_end if inner else 0

    for outer in second.spans:
        text = second.text[outer.spoken_start:outer.spoken_end]
        a, b = outer.src_start, outer.src_end
        if outer.kind == INSERTED:
            where = anchor(a)
            built.add(text, where, where, INSERTED)
            continue
        elided_before(a)
        cover: Optional[Tuple[int, int]] = None
        index = at
        while index < len(inner) and inner[index].spoken_start < b:
            span = inner[index]
            index += 1
            low, high = max(a, span.spoken_start), min(b, span.spoken_end)
            if span.kind == LITERAL:
                shift = span.src_start - span.spoken_start
                source = (low + shift, high + shift)
            else:
                source = (span.src_start, span.src_end)
            if outer.kind == LITERAL:
                built.add(text[low - a:high - a], *source, span.kind)
            elif span.kind != INSERTED:
                cover = (cover[0] if cover else source[0], source[1])
        if outer.kind != LITERAL:
            if cover:
                built.replace(text, *cover)
            else:  # it stands only for text that was inserted
                where = anchor(a)
                built.add(text, where, where, INSERTED)
        while at < len(inner) and inner[at].spoken_end < b:
            at += 1
    elided_before(len(first.text))
    return built.finish()


def chain(
    text: str, steps: Iterable[Callable[[str], Optional[Mapped]]]
) -> Optional[Mapped]:
    """Run *steps* in order, each on the text the one before gave.

    A step returns None when it changes nothing.  So does this function.
    """
    result: Optional[Mapped] = None
    for step in steps:
        changed = step(text)
        if changed is None:
            continue
        result = changed if result is None else compose(result, changed)
        text = changed.text
    return result


class Rule(NamedTuple):
    """One substitution.

    *pieces* is a fixed replacement, or a function that is given the match and
    returns one, or None to leave this match alone; the search then goes on one
    character later.  A group a piece names is kept as it is.  The source
    between two kept groups is replaced by the text between them.

    A *padded* rule puts a space at each edge of its text only where a word
    would otherwise run into the next one.
    """

    pattern: "re.Pattern[str]"
    pieces: Union[Sequence[Piece], Callable[["re.Match[str]"], Optional[Sequence[Piece]]]]
    padded: bool = False

    def apply(self, text: str) -> Optional[Mapped]:
        """Return *text* with the rule applied, or None if it changes nothing."""
        match = self.pattern.search(text)
        if match is None:
            return None
        built = MapBuilder()
        done = 0
        changed = False
        while match is not None:
            pieces = self.pieces(match) if callable(self.pieces) else self.pieces
            start, end = match.span()
            if pieces is None or start == end:
                if start >= len(text):
                    break
                match = self.pattern.search(text, start + 1)
                continue
            built.literal(text[done:start], done)
            self._emit(built, match, pieces)
            done, changed = end, True
            match = self.pattern.search(text, end)
        if not changed:
            return None
        built.literal(text[done:], done)
        return built.finish()

    def _emit(
        self, built: MapBuilder, match: "re.Match[str]", pieces: Sequence[Piece]
    ) -> None:
        source = match.string
        at, end = match.span()
        spoken = ""
        fresh = True  # nothing of this match has been spoken yet
        for piece in pieces:
            if isinstance(piece, str):
                spoken += piece
                continue
            low, high = match.span(piece)
            if low >= high:
                continue
            if self.padded and fresh:
                spoken = _pad_left(spoken, built.last)
            fresh = False
            built.replace(spoken, at, low)
            built.literal(source[low:high], low)
            at, spoken = high, ""
        if self.padded:
            if fresh:
                spoken = _pad_left(spoken, built.last)
            spoken = _pad_right(spoken, source[end:end + 1])
        built.replace(spoken, at, end)


#: Marks a word may stand right before, so padding adds no space there.
_CLOSING = frozenset(".,;:!?)]}'\"\u2019\u201d\u2026")
#: Marks a word may stand right after.
_OPENING = frozenset("([{'\"\u2018\u201c")


def _pad_left(text: str, before: str) -> str:
    """Drop the space at the start of *text* where it is not needed."""
    if text.startswith(" ") and (not before or before.isspace() or before in _OPENING):
        return text[1:]
    return text


def _pad_right(text: str, after: str) -> str:
    """Drop the space at the end of *text* where it is not needed."""
    if text.endswith(" ") and (not after or after.isspace() or after in _CLOSING):
        return text[:-1]
    return text


def apply_rules(text: str, rules: Iterable[Rule]) -> Optional[Mapped]:
    """Apply *rules* in order, or return None if none changes *text*."""
    return chain(text, (rule.apply for rule in rules))
