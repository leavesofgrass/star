"""Markdown-to-plain-text stripping for TTS.

Produces clean text suitable for reading aloud — no asterisks, slashes,
pound signs, pipe characters, or code fences.

The same pass finds where the headings, list items, table rows, code lines and
front matter of the document stand in that text.  :func:`markdown_blocks` gives
them to ``star.ttstext.narration.plan``.
"""
from .._runtime import *  # noqa: F401,F403

from bisect import bisect_right

from .narration import (
    CODE, FRONT_MATTER, HEADING, LIST_ITEM, TABLE_CELL, TABLE_ROW, Block,
)
from .tables import _Line, _narrate_tables


def _strip_markdown_for_tts(
    md: str,
    skip_code: bool = True,
    table_mode: str = "structured",
) -> str:
    """Remove markdown syntax to produce clean text suitable for TTS.
    The result should sound natural when read aloud — no asterisks, slashes,
    pound signs, pipe characters, or code fences.

    table_mode is forwarded to the table narration and controls how tables
    are rendered for speech (structured / flat / skip).

    A line break inside a paragraph becomes a space.  At the edge of a heading,
    a list item, a table row or a code line it stays a line break.
    """
    return _strip(md, skip_code, table_mode)[0]


def markdown_blocks(
    plain_text: str,
    md: str,
    skip_code: bool = True,
    table_mode: str = "structured",
) -> Tuple[Block, ...]:
    """Return the blocks of *plain_text*, which was made from the Markdown *md*.

    The other arguments are the ones it was made with.  When *md* does not give
    that text there are no blocks.  A space and a line break count as the same
    character here, so a text that an older star made and cached has them too.
    """
    text, blocks = _strip(md, skip_code, table_mode)
    if len(text) != len(plain_text):
        return ()
    if text.replace("\n", " ") != plain_text.replace("\n", " "):
        return ()
    return blocks


# -- The pass ------------------------------------------------------------------

#: Where a region that holds several lines ends.
_REGION_END = "end"


class _Mark:
    """A place in the text where a block starts, or where a region ends."""

    __slots__ = ("pos", "kind", "level", "label", "line")

    def __init__(
        self,
        pos: int,
        kind: str,
        level: int = 0,
        label: str = "",
        line: Optional[_Line] = None,
    ) -> None:
        self.pos = pos
        self.line = line  # the line of a table
        self.kind = kind
        self.level = level
        self.label = label


class _MarkedText:
    """A text and its marks, which move with the text as it is changed."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.marks: List[_Mark] = []

    def add(self, marks: List[_Mark]) -> None:
        """Add *marks*, which stand in the present text."""
        if marks:
            self.marks = sorted(self.marks + marks, key=lambda mark: mark.pos)

    def sub(
        self,
        pattern: "re.Pattern[str]",
        keep: int = 0,
        mark: Optional[Callable[["re.Match[str]"], Optional[_Mark]]] = None,
        drop: bool = False,
    ) -> None:
        """Replace each match with its group *keep*, or with nothing for 0.

        *mark* can give a mark for what follows the match.  *drop* takes away
        the marks inside a match; otherwise they stay with the text around them.
        """
        text, marks = self.text, self.marks
        parts: List[str] = []
        kept: List[_Mark] = []
        made: List[_Mark] = []
        done = size = at = 0
        for m in pattern.finditer(text):
            start, end = m.span()
            while at < len(marks) and marks[at].pos <= start:
                marks[at].pos += size - done
                kept.append(marks[at])
                at += 1
            parts.append(text[done:start])
            size += start - done
            low, high = m.span(keep) if keep else (end, end)
            while at < len(marks) and marks[at].pos < end:
                if not drop:
                    marks[at].pos = size + min(max(marks[at].pos - low, 0), high - low)
                    kept.append(marks[at])
                at += 1
            parts.append(text[low:high])
            size += high - low
            done = end
            new = mark(m) if mark else None
            if new is not None:
                new.pos = size
                made.append(new)
        if not parts:
            return
        for rest in marks[at:]:
            rest.pos += size - done
            kept.append(rest)
        parts.append(text[done:])
        self.text = "".join(parts)
        self.marks = kept
        self.add(made)


# A front matter block: "---" on the first line, YAML lines, "---" or "...".
_FRONT_MATTER_RE = re.compile(
    r"---[ \t]*\n"
    r"(?=[^\n:]*[\w\"'][^\n:]*:)"
    r"(?:(?:[\w\"'][^\n:]*:(?:[ \t][^\n]*)?|[ \t]+[^\n]*|-[ \t][^\n]*|#[^\n]*|)\n)+?"
    r"(?:---|\.\.\.)[ \t]*(?:\n|\Z)"
)
_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+", re.MULTILINE)
_NUMBERED_RE = re.compile(r"^(\s*)(\d+[.)])\s+", re.MULTILINE)
_FENCE_RE = re.compile(r"```\w*\n?")
_INDENTED_RE = re.compile(r"(?:(?<=\n\n)|\A)(?: {4}.+(?:\n|\Z))+")
_HEADING_RE = re.compile(r"^(#{1,6})\s+", re.MULTILINE)
_BLANK_LINE_RE = re.compile(r"\n[ \t]*\n")
_BLANK_THEN_TEXT_RE = re.compile(r"\n[ \t]*\n(?=\S)")
_SOFT_BREAK_RE = re.compile(r"(?<!\n)\n(?!\n)")

_SKIPPED_CODE = (
    re.compile(r"```[\s\S]*?```"),
    re.compile(r"~~~[\s\S]*?~~~"),
    re.compile(r"^    .+$", re.MULTILINE),  # indented code
)
_RULE_RE = re.compile(r"^(\*{3,}|-{3,}|_{3,})\s*$", re.MULTILINE)
# Each of these keeps its first group.
_INLINE = (
    re.compile(r"!\[([^\]]*)\]\([^\)]*\)"),  # images
    re.compile(r"\[([^\]]*)\]\([^\)]*\)"),  # links
    re.compile(r"`+(.+?)`+"),
    # Bold / italic
    re.compile(r"\*{3}(.+?)\*{3}"),
    re.compile(r"_{3}(.+?)_{3}"),
    re.compile(r"\*{2}(.+?)\*{2}"),
    re.compile(r"_{2}(.+?)_{2}"),
    re.compile(r"\*([^*\n]+?)\*"),
    re.compile(r"_([^_\n]+?)_"),
)
# Collapse the whole marker run so nested/email-style quotes (">> quoted")
# don't leak ">" characters into narration.
_QUOTE_RE = re.compile(r"^(?:>\s?)+", re.MULTILINE)
_BLANK_LINES_RE = re.compile(r"(\n\n)\n+")


def _strip(md: str, skip_code: bool, table_mode: str) -> Tuple[str, Tuple[Block, ...]]:
    """Return the spoken text of *md* and the blocks in it."""
    marked = _MarkedText(md)
    front = _FRONT_MATTER_RE.match(md)
    if front:
        marked.add([_Mark(0, FRONT_MATTER), _Mark(front.end(), _REGION_END)])

    # List markers — stripped BEFORE the indented-code pass below, because a
    # CommonMark nested list item ("    - apples") is also 4-space-indented:
    # stripping "indented code" first silently deleted every nested list item
    # from narration (content loss in a reader whose job is reading).
    marked.sub(_BULLET_RE, mark=lambda m: _Mark(0, LIST_ITEM, _indent(m)))
    marked.sub(_NUMBERED_RE, mark=_numbered_marker(marked))
    _set_depths(marked)

    # Remove fenced code blocks entirely if requested
    if skip_code:
        for pattern in _SKIPPED_CODE:
            marked.sub(pattern, drop=True)
    else:
        marked.add(_indented_code(marked))
        marked.sub(_FENCE_RE, mark=_fence_marker())

    # Headings — keep text, drop pounds
    marked.sub(_HEADING_RE, mark=lambda m: _Mark(0, HEADING, len(m.group(1))))
    marked.sub(_RULE_RE)
    for pattern in _INLINE:
        marked.sub(pattern, keep=1)
    marked.sub(_QUOTE_RE)

    # Table narration — it works on the still-raw lines and replaces each table
    # with spoken prose.
    _speak_tables(marked, table_mode)

    # Collapse extra blank lines
    marked.sub(_BLANK_LINES_RE, keep=1)
    return _join_lines(marked.text, _find_blocks(marked))


def _indent(m: "re.Match[str]") -> int:
    """Return how many columns the list marker that *m* found is indented."""
    return len(m.group(1).rpartition("\n")[2].expandtabs(4))


def _numbered_marker(
    marked: _MarkedText,
) -> Callable[["re.Match[str]"], Optional[_Mark]]:
    """Return the function that marks numbered list items.

    A line of a paragraph can start with a number too ("in / 1984. Then").  As
    in CommonMark, an item that follows a line of text must be number 1, unless
    that text is an item of a list.
    """
    text = marked.text
    items = [mark.pos for mark in marked.marks if mark.kind == LIST_ITEM]
    last = -1

    def mark(m: "re.Match[str]") -> Optional[_Mark]:
        nonlocal last
        start, number = m.start(), m.group(2)
        if start and "\n" not in m.group(1) and number[:-1] != "1":
            paragraph = text.rfind("\n\n", 0, start)
            before = bisect_right(items, start) - 1
            if max(last, items[before] if before >= 0 else -1) <= paragraph:
                return None
        last = start
        return _Mark(0, LIST_ITEM, _indent(m), number)

    return mark


def _set_depths(marked: _MarkedText) -> None:
    """Turn the indent of each list item into its depth, from 1."""
    indents: List[int] = []
    before = 0
    for mark in marked.marks:
        if mark.kind != LIST_ITEM:
            continue
        if _BLANK_THEN_TEXT_RE.search(marked.text, before, mark.pos):
            indents.clear()  # text that is not in a list stands between them
        while len(indents) > 1 and mark.level < indents[-1]:
            indents.pop()
        if not indents or mark.level >= indents[-1] + 2:
            indents.append(mark.level)
        before, mark.level = mark.pos, len(indents)


def _indented_code(marked: _MarkedText) -> List[_Mark]:
    """Return marks for the code blocks that are indented by four spaces."""
    text, marks = marked.text, []
    items = [mark.pos for mark in marked.marks if mark.kind == LIST_ITEM]
    for m in _INDENTED_RE.finditer(text):
        last = m.start()
        while last and text[last - 1].isspace():
            last -= 1
        line = text.rfind("\n", 0, last) + 1
        item = bisect_right(items, m.start()) - 1
        if text[line:line + 1].isspace() or (item >= 0 and items[item] >= line):
            continue  # it goes on with a list item
        marks += _Mark(m.start(), CODE), _Mark(m.end(), _REGION_END)
    return marks


def _fence_marker() -> Callable[["re.Match[str]"], Optional[_Mark]]:
    """Return the function that marks where fenced code starts and ends."""
    inside = False

    def mark(m: "re.Match[str]") -> Optional[_Mark]:
        nonlocal inside
        line = m.string.rfind("\n", 0, m.start()) + 1
        if m.string[line:m.start()].strip():
            return None  # in the middle of a line
        inside = not inside
        return _Mark(0, CODE if inside else _REGION_END)

    return mark


def _speak_tables(marked: _MarkedText, mode: str) -> None:
    """Replace each table with prose and mark its rows."""
    tables = _narrate_tables(marked.text, mode)
    if not tables:
        return
    text, marks = marked.text, marked.marks
    parts: List[str] = []
    kept: List[_Mark] = []
    done = size = at = 0
    for start, end, lines in tables:
        while at < len(marks) and marks[at].pos <= start:
            marks[at].pos += size - done
            kept.append(marks[at])
            at += 1
        while at < len(marks) and marks[at].pos < end:
            at += 1
        parts.append(text[done:start])
        size += start - done
        for line in lines:
            if line.text:
                kept.append(_Mark(size, TABLE_ROW, line=line))
            size += len(line.text) + 1
        parts.append("\n".join(line.text for line in lines))
        size -= 1
        done = end
    for rest in marks[at:]:
        rest.pos += size - done
        kept.append(rest)
    parts.append(text[done:])
    marked.text, marked.marks = "".join(parts), kept


def _find_blocks(marked: _MarkedText) -> List[Block]:
    """Return the blocks that the marks stand for, in order."""
    text, marks = marked.text, marked.marks
    ends = [mark.pos for mark in marks if mark.kind == _REGION_END]
    blocks: List[Block] = []
    for mark in marks:
        start = mark.pos
        if mark.kind == _REGION_END:
            continue
        if blocks and blocks[-1].end > start:
            last = blocks[-1]
            if last.kind != LIST_ITEM:
                continue
            blocks.pop()  # an item goes on to the next block, or to a blank line
            if last.start < start:
                _add_block(blocks, text, last.start, start, last)
        if mark.kind in (CODE, FRONT_MATTER):
            after = bisect_right(ends, start)
            end = ends[after] if after < len(ends) else len(text)
            if mark.kind == FRONT_MATTER:
                _add_block(blocks, text, start, end, mark)
                continue
            for line in text[start:end].splitlines(keepends=True):
                _add_block(blocks, text, start, start + len(line), mark)
                start += len(line)
        elif mark.kind == LIST_ITEM:
            blank = _BLANK_LINE_RE.search(text, start)
            _add_block(blocks, text, start, blank.start() if blank else len(text), mark)
        else:
            end = text.find("\n", start)
            _add_block(blocks, text, start, len(text) if end < 0 else end, mark)
            for low, high, words in mark.line.fixes if mark.line else ():
                blocks.append(Block(start + low, start + high, TABLE_CELL, 0, words))
    return blocks


def _add_block(
    blocks: List[Block], text: str, start: int, end: int, like: "Union[_Mark, Block]"
) -> None:
    """Add a block without the whitespace at its edges, unless it is empty."""
    while start < end and text[start].isspace():
        if text[start] == "\n" and like.kind not in (CODE, FRONT_MATTER):
            return  # its own line is empty
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start < end:
        blocks.append(Block(start, end, like.kind, like.level, like.label))


def _join_lines(text: str, blocks: List[Block]) -> Tuple[str, Tuple[Block, ...]]:
    """Join the lines of each paragraph, and strip the whole text."""
    # In Markdown a single newline inside a paragraph is a soft break that
    # renders as a space — but SAPI5 (and most TTS engines) treats every \n as
    # a sentence boundary and inserts a pause.  Preserve double newlines
    # (paragraph breaks), and the ones at the edge of a block.
    edges = set()
    for block in blocks:
        before, after = block.start - 1, block.end
        while before >= 0 and text[before] in " \t":
            before -= 1
        while after < len(text) and text[after] in " \t":
            after += 1
        edges.update((before, after))
    joined = _SOFT_BREAK_RE.sub(
        lambda m: "\n" if m.start() in edges else " ", text
    )
    lead = len(joined) - len(joined.lstrip())
    return joined.strip(), tuple(
        Block(block.start - lead, block.end - lead, block.kind, block.level, block.label)
        for block in blocks
    )
