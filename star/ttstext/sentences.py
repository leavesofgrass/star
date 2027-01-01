"""Where sentences end, for reading aloud.

The rules follow textweaver's, which follow Unicode's sentence boundaries with
a few refinements:

* A line break always ends a sentence.  In the text star reads, a line break
  that only wrapped a paragraph is already a space.
* A mark (``. ! ?``) ends one when whitespace follows, after any closing quotes
  or brackets.  A period does not when the next word starts in lower case.
* An ellipsis character ends one only before a capital letter.
* A footnote marker after the mark stays with the sentence it ends.
* Some abbreviations never end a sentence ("Dr."), and some end one only
  before a capital ("p.m.").
* Initials do not end one ("J. Smith"), unless the next word is one that
  usually starts a sentence ("vitamin C. It helps").
"""
from __future__ import annotations

import re
from typing import Iterator, Optional, Tuple

__all__ = ["sentences", "ABBREVIATIONS", "AMBIGUOUS_ABBREVIATIONS"]

#: The period of these never ends a sentence.
ABBREVIATIONS = frozenset((
    "Mr.", "Mrs.", "Ms.", "Mx.", "Dr.", "Prof.", "St.", "Mt.", "Ft.", "Rev.",
    "Fr.", "Gen.", "Gov.", "Sen.", "Rep.", "Hon.", "Capt.", "Lt.", "Col.",
    "Sgt.", "Cmdr.", "Adm.", "Pres.", "e.g.", "i.e.", "E.g.", "I.e.", "cf.",
    "Cf.", "vs.", "viz.", "approx.", "ca.", "pp.", "p.", "Fig.", "Figs.",
    "fig.", "Eq.", "Eqs.", "eq.", "Nos.", "Vol.", "vol.", "Sec.", "sec.",
    "Ch.", "ch.", "Chap.", "Ref.", "Refs.", "Dept.", "Univ.", "Assoc.", "ed.",
    "eds.", "Ave.", "Blvd.", "Rd.",
))

#: These end a sentence only when the next word starts with a capital.
AMBIGUOUS_ABBREVIATIONS = frozenset((
    "a.m.", "p.m.", "A.M.", "P.M.", "etc.", "al.", "Jr.", "Sr.", "Inc.",
    "Ltd.", "Corp.", "Co.", "min.", "hr.", "hrs.", "est.",
))

#: These are abbreviations only before a number.  "No." is also an answer.
_BEFORE_NUMBER = frozenset(("No.", "no.", "Tel.", "tel."))

#: Words that usually start a sentence, and are seldom a family name.
_STARTERS = frozenset((
    "A", "After", "All", "Also", "Although", "An", "And", "Any", "As", "At",
    "Because", "Before", "Both", "But", "By", "Each", "Even", "For", "From",
    "He", "Her", "Here", "His", "How", "However", "I", "If", "In", "It",
    "Its", "My", "Next", "No", "Not", "Now", "On", "Once", "One", "Our",
    "She", "Since", "So", "Some", "Such", "That", "The", "Their", "Then",
    "There", "These", "They", "This", "Those", "Though", "Thus", "To", "Two",
    "Until", "We", "What", "When", "Where", "Which", "While", "Who", "Why",
    "With", "Yes", "Yet", "You", "Your",
))

_CLOSERS = "\"'\u2019\u201d\u00bb)\\]}"
_NOTES = r"(?:\[\^?[^\]\[\s]{1,24}\]|[\u00b9\u00b2\u00b3\u2070-\u2079]+)*"
_END_RE = re.compile(
    r"[\r\n]+"
    rf"|(?P<mark>[.!?\u2026]+)[{_CLOSERS}]*(?P<notes>{_NOTES})(?=\s)"
    rf"|[\u3002\uff01\uff1f\uff61]+[{_CLOSERS}\u300d\u300f]*"
)
_SPACE_RE = re.compile(r"\s*")
# The start of what follows: the whitespace, then up to its first letter.
_NEXT_RE = re.compile(r"\s*(?P<open>[^\w\s.!?]*)(?P<word>[^\W_]*)")
# What goes on with a sentence after its mark: a comma, a dash, another mark.
_GOES_ON_RE = re.compile(r"[ \t\u00a0]+[,;:.!?\u2013\u2014-](?!\w)")
_TOKEN_RE = re.compile(r"\S+\Z")
_OPENERS = "([\"'\u201c\u2018"
# "J." and "J.R.R.", and "U.S." with them.
_INITIALS_RE = re.compile(r"(?:[^\W\d_]\.)+\Z")
# A number or a letter on its own at the start of a line: "2. Methods".
_ENUMERATOR_RE = re.compile(r"\s*(?:\d{1,3}|[A-Za-z]|[ivxIVX]{1,5})\.\Z")
# Enough text before a mark to hold any abbreviation.
_LOOK_BACK = 64


def sentences(
    text: str, start: int = 0, end: Optional[int] = None
) -> Iterator[Tuple[int, int]]:
    """Yield the (start, end) range of each sentence in *text*.

    With *start* and *end* it is only that part of the text, read on its own.

    The ranges touch, so the whitespace between two sentences belongs to the
    first of them, and whitespace before the first belongs to it too.  Text that
    is only whitespace has no sentences.
    """
    stop = len(text) if end is None else min(end, len(text))
    begin = start
    for match in _END_RE.finditer(text, start, stop):
        if match.start() < begin or text[begin:match.end()].isspace():
            continue  # a line break in the whitespace around a sentence
        if match.group("mark") is None or _ends(text, begin, match):
            after = _SPACE_RE.match(text, match.end(), stop).end()
            yield begin, after
            begin = after
    if begin < stop and not text[begin:stop].isspace():
        yield begin, stop


def _ends(text: str, begin: int, match: "re.Match[str]") -> bool:
    """Return whether the mark that *match* found ends a sentence."""
    mark = match.group("mark")
    after = _NEXT_RE.match(text, match.end())
    word = after.group("word")
    if _GOES_ON_RE.match(text, match.end()):
        return False
    if mark.endswith("\u2026"):
        return word[:1].isupper()
    if not mark.endswith("."):
        return True
    if _next_letter(text, after.start("word")).islower():
        return False
    if mark != "." or match.end("mark") != match.start("notes") or match.group("notes"):
        return True  # an ellipsis, a closing quote or a footnote marker
    stop = match.end("mark")
    if word and _ENUMERATOR_RE.match(text, begin, stop):
        return False
    token = _TOKEN_RE.search(text, max(begin, stop - _LOOK_BACK), stop)
    return not token or _token_ends(text, begin, token, word)


def _token_ends(
    text: str, begin: int, found: "re.Match[str]", word: str
) -> bool:
    """Return whether a period after this token ends a sentence before *word*."""
    token = found.group().lstrip(_OPENERS)
    if token in ABBREVIATIONS:
        return False
    if token in AMBIGUOUS_ABBREVIATIONS:
        return word[:1].isupper()
    if token in _BEFORE_NUMBER:
        return not word[:1].isdigit()
    if _INITIALS_RE.match(token) and word[:1].isupper():
        if token == "I." and not _after_a_name(text, begin, found.start()):
            return True  # "So do I. Then", not "Ada I. Example"
        return word in _STARTERS
    return True


def _after_a_name(text: str, begin: int, end: int) -> bool:
    """Return whether the word before *end* could be a first name."""
    before = text[max(begin, end - _LOOK_BACK):end].split()
    return not before or before[-1].lstrip(_OPENERS)[:1].isupper()


def _next_letter(text: str, at: int) -> str:
    """Return the first letter from *at* on, past digits and marks.

    It stops at a mark that ends a sentence and at a line break.
    """
    for ch in text[at:at + _LOOK_BACK]:
        if ch.isalpha():
            return ch
        if ch in ".!?\r\n":
            break
    return ""
