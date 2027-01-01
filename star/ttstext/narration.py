"""Narration: the spoken text of a reading, and the map back to its source.

A reading is a :class:`Plan`, a tuple of utterances.  Each :class:`Utterance`
holds the text an engine speaks and the spans that tie every part of it to the
document, so a word event can be turned into a place to highlight, and a cursor
into a place to start from.

Every index here, in the spoken text and in the source, counts Python code
points.  The source is the document's TTS plain text, the string that
``WordPos.tts_offset`` indexes (``star/documents/model.py``).  An engine or a
toolkit that counts bytes or UTF-16 units converts at its own edge.

Nothing in star calls this module yet.  :func:`plan` has a simple body that is
right for plain text; its signature is the contract.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Iterator, Mapping, Optional, Tuple

if TYPE_CHECKING:
    from ..settings import Settings

__all__ = [
    "LITERAL", "EXPANDED", "INSERTED", "ELIDED",
    "TEXT", "CHARACTER", "ANNOUNCEMENT",
    "MAX_UTTERANCE_CHARS", "PAUSE_BASE_WPM",
    "NarrationError", "Span", "Utterance", "Plan",
    "plan", "announcement", "scale_pause", "spoken_words",
]

# Span kinds.
#: The same text in both, character for character.
LITERAL = "literal"
#: Spoken words that stand for a whole source token ("Doctor" for "Dr.").
EXPANDED = "expanded"
#: Spoken text with no source ("heading level 2, ").
INSERTED = "inserted"
#: Source text that is not spoken (Markdown stars).
ELIDED = "elided"

# Utterance kinds.
#: A part of the document.
TEXT = "text"
#: One character, read on its own.
CHARACTER = "character"
#: A message from star, not from the document.
ANNOUNCEMENT = "announcement"

#: The longest text handed to an engine at once.
MAX_UTTERANCE_CHARS = 400

#: The reading rate that pause lengths are written for.
PAUSE_BASE_WPM = 265

_SPAN_KINDS = frozenset((LITERAL, EXPANDED, INSERTED, ELIDED))
_UTTERANCE_KINDS = frozenset((TEXT, CHARACTER, ANNOUNCEMENT))

_NON_SPACE_RE = re.compile(r"\S+")
# A sentence ends after its mark when whitespace follows, or at a line break.
_SENTENCE_END_RE = re.compile(r"[.?!](?=\s)|[\r\n]")


class NarrationError(ValueError):
    """An utterance whose spans break a rule of the map."""


@dataclass(frozen=True, slots=True)
class Span:
    """Ties one run of spoken text to one run of source text."""

    spoken_start: int
    spoken_end: int
    src_start: int
    src_end: int
    kind: str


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
        Before the utterance is 0, and past it is the length of the text.  With
        no spans the answer is 0: with no map, say it all.
        """
        if not self.spans:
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


def plan(plain_text: str, start: int, settings: Settings) -> Plan:
    """Return the :class:`Plan` for *plain_text* from *start* on.

    One utterance per sentence, none longer than :data:`MAX_UTTERANCE_CHARS`; a
    longer sentence is split at whitespace, or inside a run that has none.
    Whitespace at either edge belongs to no utterance.  ``generation`` is 0 and
    ``chunk`` counts from 0, for the service to stamp.

    For now every utterance is literal, there are no pauses, and *settings* is
    not read.
    """
    return Plan(
        tuple(
            Utterance(
                0, chunk, plain_text[a:b], TEXT, (Span(0, b - a, a, b, LITERAL),)
            )
            for chunk, (a, b) in enumerate(_pieces(plain_text, max(0, start)))
        ),
        {},
    )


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


def _pieces(text: str, start: int) -> Iterator[Tuple[int, int]]:
    """Yield the (start, end) range of each utterance in *text*."""
    for a, b in _sentences(text, start):
        a, b = _strip(text, a, b)
        while b - a > MAX_UTTERANCE_CHARS:
            cut = a + MAX_UTTERANCE_CHARS
            while cut > a and not text[cut].isspace():
                cut -= 1
            if cut == a:  # one long run with no whitespace
                cut = a + MAX_UTTERANCE_CHARS
            yield _strip(text, a, cut)
            a, b = _strip(text, cut, b)
        if a < b:
            yield a, b


def _sentences(text: str, start: int) -> Iterator[Tuple[int, int]]:
    """Yield the (start, end) range of each sentence, whitespace included."""
    a = start
    for match in _SENTENCE_END_RE.finditer(text, start):
        yield a, match.end()
        a = match.end()
    yield a, len(text)


def _strip(text: str, a: int, b: int) -> Tuple[int, int]:
    """Return the range *a* to *b* without the whitespace at its edges."""
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b
