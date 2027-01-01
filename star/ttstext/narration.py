"""Narration: the spoken text of a reading, and the map back to its source.

A reading is a :class:`Plan`, a tuple of utterances.  Each :class:`Utterance`
holds the text an engine speaks and the spans that tie every part of it to the
document, so a word event can be turned into a place to highlight, and a cursor
into a place to start from.

Every index here, in the spoken text and in the source, counts Python code
points.  The source is the document's TTS plain text, the string that
``WordPos.tts_offset`` indexes (``star/documents/model.py``).  An engine or a
toolkit that counts bytes or UTF-16 units converts at its own edge.

:func:`plan` makes the reading: it finds the sentences, speaks each one by the
rules of ``star/ttstext/pipeline.py``, which keep the map, and splits what is
too long for one utterance.
"""
from __future__ import annotations

import math
import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass, replace
from operator import attrgetter
from typing import (
    TYPE_CHECKING, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple,
)

from .pipeline import speech_steps
from .sentences import sentences
from .spans import (
    ELIDED, EXPANDED, INSERTED, LITERAL, MapBuilder, Mapped, Span, chain, compose, identity,
)

if TYPE_CHECKING:
    from ..settings import Settings

__all__ = [
    "LITERAL", "EXPANDED", "INSERTED", "ELIDED",
    "TEXT", "CHARACTER", "ANNOUNCEMENT",
    "HEADING", "LIST_ITEM", "TABLE_ROW", "TABLE_CELL", "CODE", "FRONT_MATTER",
    "MAX_UTTERANCE_CHARS", "PAUSE_BASE_WPM",
    "NarrationError", "Span", "Utterance", "Block", "Plan",
    "plan", "announcement", "scale_pause", "spoken_words",
]

# Utterance kinds.
#: A part of the document.
TEXT = "text"
#: One character, read on its own.
CHARACTER = "character"
#: A message from star, not from the document.
ANNOUNCEMENT = "announcement"

# Block kinds.
#: A heading; its level is 1 to 6.
HEADING = "heading"
#: A list item; its level is how deep the list is, from 1, and its label is its
#: number ("2.") if it has one.
LIST_ITEM = "list_item"
#: A line of a table.
TABLE_ROW = "table_row"
#: A part of a table row, which can be empty, that is spoken as its label.  It
#: is the only block that lies inside another, and it comes after its row.
TABLE_CELL = "table_cell"
#: A line of code.
CODE = "code"
#: The front matter of the document, which is not spoken.
FRONT_MATTER = "front_matter"

#: The longest text handed to an engine at once.
MAX_UTTERANCE_CHARS = 400

#: The reading rate that pause lengths are written for.
PAUSE_BASE_WPM = 265

_SPAN_KINDS = frozenset((LITERAL, EXPANDED, INSERTED, ELIDED))
_UTTERANCE_KINDS = frozenset((TEXT, CHARACTER, ANNOUNCEMENT))

_NON_SPACE_RE = re.compile(r"\S+")
# Two line breaks with nothing between them: the end of a paragraph.
_START = attrgetter("start")
_BLANK_LINE_RE = re.compile(r"\n[^\S\n]*\n|\r[^\S\r\n]*\r")

#: The longest pause a setting can ask for, in milliseconds.
_MAX_PAUSE_MS = 3000


class NarrationError(ValueError):
    """An utterance whose spans break a rule of the map."""


@dataclass(frozen=True, slots=True)
class Utterance:
    """One piece of speech and its map.

    *generation* and *chunk* are its id, stamped by the speech service.
    *spans* is empty for an announcement, which has no source.
    """

    generation: int
    chunk: int
    text: str
    kind: str
    spans: Tuple[Span, ...]

    def check(self) -> None:
        """Raise :class:`NarrationError`, naming the rule, if the map is broken.

        A text with no spans is broken unless it is an announcement.  The one
        place star makes such an utterance is :meth:`trim`, as its fallback.
        """
        if self.kind not in _UTTERANCE_KINDS:
            raise NarrationError(f"unknown utterance kind: {self.kind!r}")
        if self.kind == ANNOUNCEMENT:
            if self.spans:
                raise NarrationError("an announcement has no spans")
            return
        spoken = source = 0
        for number, span in enumerate(self.spans):
            _check_span(span, number)
            if span.spoken_start != spoken:
                raise NarrationError(
                    f"spans must tile the text: span {number} starts at "
                    f"{span.spoken_start}, not {spoken}"
                )
            if span.src_start < source:
                raise NarrationError(
                    f"source ranges must not go backwards or overlap: span "
                    f"{number} starts at {span.src_start}, before {source}"
                )
            spoken, source = span.spoken_end, span.src_end
        if spoken != len(self.text):
            raise NarrationError(
                f"spans must tile the text: they end at {spoken}, "
                f"the text at {len(self.text)}"
            )

    def src_range(self) -> Optional[Tuple[int, int]]:
        """Return the source range all the spans cover, or None with no spans."""
        if not self.spans:
            return None
        return (
            min(span.src_start for span in self.spans),
            max(span.src_end for span in self.spans),
        )

    def to_source(self, a: int, b: int) -> Optional[Tuple[int, int]]:
        """Return the source range for the spoken range *a* to *b*, or None.

        Literal text gives its exact part, at least one character, so an empty
        range means the character at *a*.  An expansion gives its whole token.
        Inserted and elided spans give nothing; None means there is nothing to
        highlight.
        """
        b = max(b, a + 1)
        start: Optional[int] = None
        end = 0
        for span in self.spans:
            if span.spoken_end <= a:
                continue
            if span.spoken_start >= b:
                break
            if span.kind == LITERAL:
                shift = span.src_start - span.spoken_start
                low = max(a, span.spoken_start) + shift
                high = min(b, span.spoken_end) + shift
            elif span.kind == EXPANDED:
                low, high = span.src_start, span.src_end
            else:
                continue
            if start is None:
                start = low
            end = high
        return None if start is None else (start, end)

    def to_spoken(self, src_pos: int) -> int:
        """Return the spoken index to start from for a cursor at *src_pos*.

        Literal text gives the exact character and an expansion its start.  A
        position with no spoken text of its own gives the next thing spoken.
        The first source character, or any before it, gives 0, so a reading
        that starts at a heading says the words that announce it.  Past the
        utterance is the length of the text.  With no spans the answer is 0:
        with no map, say it all.
        """
        if not self.spans or src_pos <= self.spans[0].src_start:
            return 0
        for span in self.spans:
            if src_pos < span.src_start:
                return span.spoken_start
            if src_pos < span.src_end:
                if span.kind == LITERAL:
                    return span.spoken_start + src_pos - span.src_start
                return span.spoken_start
        return len(self.text)

    def resume_source(self, i: int) -> Optional[int]:
        """Return the source position to resume from for spoken index *i*.

        Literal text gives the exact character, an expansion the start of its
        token, and inserted text its anchor.  The end of the text gives the end
        of the source range.  None means there are no spans, so no source.
        """
        cover = self.src_range()
        if cover is None:
            return None
        i = max(0, i)
        span = self._span_at(i)
        if span is None:
            return cover[1]
        if span.kind == LITERAL:
            return span.src_start + i - span.spoken_start
        return span.src_start

    def snap(self, i: int) -> int:
        """Return *i*, moved back to the start of its span if not literal.

        A whole expansion, or a whole inserted "heading level 2", then repeats
        instead of starting in its middle.
        """
        span = self._span_at(i)
        if span is None or span.kind == LITERAL:
            return i
        return span.spoken_start

    def trim(self, i: int) -> Utterance:
        """Return the utterance that is left from :meth:`snap` of *i* on.

        Its spans start at 0 again.  If the result is not a sound map it comes
        back with no spans, and is spoken with no highlight.
        """
        cut = self.snap(min(max(0, i), len(self.text)))
        spans = []
        for span in self.spans:
            if span.spoken_start >= cut:
                skipped = 0
            elif span.spoken_end > cut:
                skipped = cut - span.spoken_start
            else:
                continue
            spans.append(Span(
                span.spoken_start + skipped - cut,
                span.spoken_end - cut,
                span.src_start + skipped,
                span.src_end,
                span.kind,
            ))
        rest = replace(self, text=self.text[cut:], spans=tuple(spans))
        try:
            rest.check()
        except NarrationError:
            return replace(rest, spans=())
        return rest

    def stamped(self, generation: int, chunk: int) -> Utterance:
        """Return the same utterance with a new id."""
        return replace(self, generation=generation, chunk=chunk)

    def words(self) -> Tuple[Tuple[int, int], ...]:
        """Return the spoken range of each word; see :func:`spoken_words`."""
        return spoken_words(self.text)

    def _span_at(self, i: int) -> Optional[Span]:
        """Return the span that holds spoken index *i*, or None."""
        for span in self.spans:
            if span.spoken_start <= i < span.spoken_end:
                return span
        return None


@dataclass(frozen=True, slots=True)
class Block:
    """A part of the source that is not a plain paragraph.

    *start* and *end* are a range of the source, without the line break after
    it.  ``star.ttstext.markdown.markdown_blocks`` finds the blocks of a text.
    """

    start: int
    end: int
    kind: str
    level: int = 0
    label: str = ""


@dataclass(frozen=True, slots=True)
class Plan:
    """A reading: its utterances, and the pauses between them.

    *pauses* maps the source position where an utterance ends to a pause in
    milliseconds at :data:`PAUSE_BASE_WPM` words per minute.
    """

    utterances: Tuple[Utterance, ...]
    pauses: Mapping[int, int]

    def pause_after(self, utterance: Utterance, wpm: float) -> int:
        """Return the pause after *utterance* at *wpm*, in ms, or 0."""
        cover = utterance.src_range()
        if cover is None:
            return 0
        return scale_pause(self.pauses.get(cover[1], 0), wpm)


def plan(
    plain_text: str, start: int, settings: Settings, blocks: Sequence[Block] = ()
) -> Plan:
    """Return the :class:`Plan` for *plain_text* from *start* on.

    One utterance per sentence, spoken by the rules that *settings* turns on.
    None is longer than :data:`MAX_UTTERANCE_CHARS`, unless one expansion alone
    is; a longer sentence is split at whitespace, or inside a run that has
    none, and never inside an expansion.  Whitespace at either edge belongs to
    no utterance.  ``generation`` is 0 and ``chunk`` counts from 0, for the
    service to stamp.

    *blocks* are in order and do not overlap, but for the cells in a table row;
    if they do not fit the text, none of them is used.  A sentence ends where a
    block does.  A heading, a list, a numbered item and a code block are
    announced in inserted words, and front matter is not spoken.

    A heading, a blank line and a list item each give a pause, which the
    settings ``pause_heading_ms``, ``pause_paragraph_ms`` and
    ``pause_list_item_ms`` hold.  There is none after the last utterance.
    """
    start = max(0, start)
    if not _fit(blocks, len(plain_text)):
        blocks = ()
    cells = [block for block in blocks if block.kind == TABLE_CELL]
    blocks = [block for block in blocks if block.kind != TABLE_CELL]
    steps = speech_steps(settings)
    announced = _announcements(plain_text, blocks)
    utterances: List[Utterance] = []
    owners: List[Optional[Block]] = []
    for low, high, block in _segments(blocks, start, len(plain_text)):
        for a, b in _sentences(plain_text, low, high, block, cells):
            a, b = _strip(plain_text, a, b)
            if a == b:
                continue
            sentence = _fill(plain_text, a, b, cells)
            mapped = chain(sentence.text, steps)
            mapped = compose(sentence, mapped) if mapped else sentence
            if block is not None and a == block.start and a in announced:
                built = MapBuilder()
                built.replace(announced[a], 0, 0)
                built.extend(mapped, 0)
                mapped = built.finish()
            for text, spans in _split(mapped):
                placed = tuple(
                    Span(
                        span.spoken_start, span.spoken_end,
                        span.src_start + a, span.src_end + a, span.kind,
                    )
                    for span in spans
                )
                utterances.append(Utterance(0, len(utterances), text, TEXT, placed))
                owners.append(block)
    return Plan(tuple(utterances), _pauses(plain_text, utterances, owners, settings))


def _fit(blocks: Sequence[Block], length: int) -> bool:
    """Return whether *blocks* are in order, apart, and inside the text."""
    done = 0
    cell, row_end = 0, -1  # where the next cell can start, and its row ends
    try:
        for block in blocks:
            if block.kind == TABLE_CELL:
                if not cell <= block.start <= block.end <= row_end:
                    return False
                cell = block.end
                continue
            if not done <= block.start < block.end <= length:
                return False
            done = block.end
            cell, row_end = block.start, done if block.kind == TABLE_ROW else -1
    except (AttributeError, TypeError):
        return False
    return True


def _segments(
    blocks: Sequence[Block], start: int, length: int
) -> Iterator[Tuple[int, int, Optional[Block]]]:
    """Yield the parts of the text that are read, with the block each is in."""
    for block in blocks:
        if block.end <= start:
            continue
        if start < block.start:
            yield start, block.start, None
            start = block.start
        if block.kind != FRONT_MATTER:
            yield start, block.end, block
        start = block.end
    if start < length:
        yield start, length, None


def _sentences(
    text: str, low: int, high: int, block: Optional[Block], cells: List[Block]
) -> Iterator[Tuple[int, int]]:
    """Yield the sentences of one part of the text.

    A table row or a code line that fits in one utterance is not divided, and no
    cell ever is.
    """
    whole = block is not None and block.kind in (TABLE_ROW, CODE)
    if whole and high - low <= MAX_UTTERANCE_CHARS:
        yield low, high
        return
    for start, end in sentences(text, low, high):
        if any(cell.start < end < cell.end for cell in _inside(cells, low, high)):
            continue
        yield low, end
        low = end


def _inside(cells: List[Block], low: int, high: int) -> List[Block]:
    """Return the cells that start in the range from *low* to *high*."""
    first = bisect_left(cells, low, key=_START)
    return cells[first:bisect_left(cells, high, first, key=_START)]


def _fill(text: str, low: int, high: int, cells: List[Block]) -> Mapped:
    """Return a part of the text with the words of its table cells."""
    inside = _inside(cells, low, high)
    if not inside:
        return identity(text[low:high])
    built = MapBuilder()
    done = low
    for cell in inside:
        built.literal(text[done:cell.start], done - low)
        built.replace(cell.label, cell.start - low, cell.end - low)
        done = cell.end
    built.literal(text[done:high], done - low)
    return built.finish()


def _announcements(text: str, blocks: Sequence[Block]) -> Dict[int, str]:
    """Return what is said before each block, by where the block starts."""
    said: Dict[int, str] = {}
    lists: List[List] = []  # the open lists: [first item, number of items]
    previous: Optional[Block] = None
    for block in blocks:
        joined = previous is not None and not text[previous.end:block.start].strip()
        if block.kind != LIST_ITEM or not joined:
            lists.clear()
        if block.kind == HEADING:
            said[block.start] = f"heading level {block.level}, "
        elif block.kind == CODE and not (joined and previous.kind == CODE):
            said[block.start] = "code block, "
        elif block.kind == LIST_ITEM:
            while lists and lists[-1][0].level > block.level:
                lists.pop()
            if lists and _same_list(lists[-1][0], block):
                lists[-1][1] += 1
            else:
                lists.append([block, 1])
            first, count = lists[-1]
            number = f"{block.label} " if block.label else ""
            said[block.start] = number
            said[first.start] = (
                f"list with {count} item{'' if count == 1 else 's'}, "
                + (f"{first.label} " if first.label else "")
            )
        previous = block
    return {start: words for start, words in said.items() if words}


def _same_list(first: Block, item: Block) -> bool:
    """Return whether *item* is in the list that *first* started."""
    return first.level == item.level and bool(first.label) == bool(item.label)


def _pauses(
    plain_text: str,
    utterances: List[Utterance],
    owners: List[Optional[Block]],
    settings: Settings,
) -> Dict[int, int]:
    """Return the pauses of a reading, as :class:`Plan` holds them.

    *owners* has the block that each utterance is in.  A heading counts before
    a blank line, and a blank line before a list item: the last item of a list
    also ends the list.  The plain text keeps no blank line before a list, so
    what stands before one counts as a paragraph.
    """
    heading = _pause_setting(settings, "pause_heading_ms", 400)
    paragraph = _pause_setting(settings, "pause_paragraph_ms", 300)
    list_item = _pause_setting(settings, "pause_list_item_ms", 150)
    pauses: Dict[int, int] = {}
    for number, after in enumerate(utterances[1:]):
        before, block = utterances[number], owners[number]
        end, start = before.spans[-1].src_end, after.spans[0].src_start
        following = owners[number + 1]
        kind = block.kind if block and following is not block else None
        starts_list = following is not None and following.kind == LIST_ITEM and (
            block is None or block.kind != LIST_ITEM
        )
        if kind == HEADING:
            pauses[end] = heading
        elif starts_list or _BLANK_LINE_RE.search(plain_text, end, start):
            pauses[end] = paragraph
        elif kind == LIST_ITEM:
            pauses[end] = list_item
    return {end: ms for end, ms in pauses.items() if ms}


def _pause_setting(settings: Settings, key: str, default: int) -> int:
    """Return a pause from *settings*, from 0 to 3000 ms."""
    try:
        ms = int(settings.get(key, default))
    except (TypeError, ValueError, OverflowError):
        ms = default
    return min(max(ms, 0), _MAX_PAUSE_MS)


def announcement(text: str) -> Utterance:
    """Return an utterance for a message of star's own, with no source."""
    return Utterance(0, 0, text, ANNOUNCEMENT, ())


def scale_pause(ms: int, wpm: float) -> int:
    """Return a pause of *ms*, written for 265 words per minute, at *wpm*.

    At or below 265 it is *ms*.  Above, it shrinks in proportion, and is never
    below a quarter of *ms*.  A part of a millisecond rounds up.
    """
    if wpm <= PAUSE_BASE_WPM:
        return ms
    return math.ceil(max(ms * PAUSE_BASE_WPM / wpm, ms / 4))


def spoken_words(text: str) -> Tuple[Tuple[int, int], ...]:
    """Return the (start, end) range of each word in *text*.

    A word is a run of non-whitespace that holds a letter or a digit, without
    the punctuation at its edges.  Symbols such as "$" and "+" are not
    punctuation and stay, and so does an accent written as its own character.
    """
    words = []
    for match in _NON_SPACE_RE.finditer(text):
        a, b = match.span()
        if not any(ch.isalnum() for ch in match.group()):
            continue
        while _is_punctuation(text[a]):
            a += 1
        while _is_punctuation(text[b - 1]):
            b -= 1
        words.append((a, b))
    return tuple(words)


def _is_punctuation(ch: str) -> bool:
    return unicodedata.category(ch).startswith("P")


def _check_span(span: Span, number: int) -> None:
    """Check the rules one span must meet on its own."""
    if span.kind not in _SPAN_KINDS:
        raise NarrationError(f"unknown span kind: {span.kind!r} in span {number}")
    spoken = span.spoken_end - span.spoken_start
    source = span.src_end - span.src_start
    if spoken < 0:
        raise NarrationError(f"a spoken range must not go backwards: span {number}")
    if source < 0:
        raise NarrationError(f"a source range must not go backwards: span {number}")
    if span.kind == INSERTED:
        if source:
            raise NarrationError(f"an inserted span has no source: span {number}")
    elif span.kind == ELIDED:
        if spoken:
            raise NarrationError(f"an elided span is not spoken: span {number}")
    elif not spoken or not source:
        raise NarrationError(
            f"a span that is {span.kind} must not be empty: span {number}"
        )
    elif span.kind == LITERAL and spoken != source:
        raise NarrationError(
            f"a literal span is as long in the source: span {number} has "
            f"{spoken} spoken and {source} in the source"
        )


def _split(mapped: Mapped) -> Iterator[Mapped]:
    """Yield *mapped* in parts that are short enough for one utterance."""
    text = mapped.text
    a, b = _strip(text, 0, len(text))
    if a == 0 and b == len(text) <= MAX_UTTERANCE_CHARS:
        if text:
            yield mapped
        return
    while b - a > MAX_UTTERANCE_CHARS:
        cut = _cut(mapped, a)
        yield _part(mapped, *_strip(text, a, cut))
        a, b = _strip(text, cut, b)
    if a < b:
        yield _part(mapped, a, b)


def _cut(mapped: Mapped, a: int) -> int:
    """Return where to end a part that starts at *a* and has more text after it.

    That is the last whitespace that fits and is not inside an expansion.
    Failing that it is the start of the expansion that does not fit, or the end
    of it when nothing stands before it, or as much of a literal run as fits.
    """
    limit = a + MAX_UTTERANCE_CHARS
    spans = [
        span for span in mapped.spans
        if span.spoken_end > a and span.spoken_start <= limit
    ]
    for span in reversed(spans):
        if span.kind == LITERAL:
            for cut in range(
                min(limit, span.spoken_end - 1), max(a, span.spoken_start - 1), -1
            ):
                if mapped.text[cut].isspace():
                    return cut
    last = next(span for span in reversed(spans) if span.spoken_start < limit)
    if last.kind == LITERAL or last.spoken_end <= limit:
        return min(limit, last.spoken_end)
    return last.spoken_start if last.spoken_start > a else last.spoken_end


def _part(mapped: Mapped, a: int, b: int) -> Mapped:
    """Return the part of *mapped* that is spoken from *a* to *b*."""
    spans = []
    for span in mapped.spans:
        low, high = max(a, span.spoken_start), min(b, span.spoken_end)
        if low > high or (low == high and span.kind != ELIDED):
            continue
        src_start, src_end = span.src_start, span.src_end
        if span.kind == LITERAL:
            src_start += low - span.spoken_start
            src_end -= span.spoken_end - high
        spans.append(Span(low - a, high - a, src_start, src_end, span.kind))
    return Mapped(mapped.text[a:b], tuple(spans))


def _strip(text: str, a: int, b: int) -> Tuple[int, int]:
    """Return the range *a* to *b* without the whitespace at its edges."""
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b
