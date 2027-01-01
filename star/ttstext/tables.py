"""Markdown-table narration for TTS."""
from .._runtime import *  # noqa: F401,F403

from typing import NamedTuple


# -- Table narration ---------------------------------------------------------

# Lines that start with a pipe, one after the other.
_TABLE_RE = re.compile(r"^[^\S\n]*\|.*(?:\n[^\S\n]*\|.*)*", re.MULTILINE)


class _Line(NamedTuple):
    """A line that is spoken for a table.

    *fixes* are the places where the line does not say what the table does: a
    range of the line, which can be empty, and the words to speak for it.
    """

    text: str
    fixes: Tuple[Tuple[int, int, str], ...] = ()


def _tables_to_narration(text: str, mode: str = "structured") -> str:
    """Convert markdown table syntax in *text* to TTS-friendly prose.

    mode="structured"  (default)
        Table with 3 columns: Name, Age, City.
        Row 1: Name is Alice, Age is 30, City is New York.
        Row 2: Name is Bob, Age is 25, City is Boston.

    mode="flat"
        Cells joined with period-space (consistent legacy behavior).

    mode="skip"
        Replace entire table with a one-line announcement.

    Must be called on raw markdown BEFORE other stripping so that pipe
    characters and separator rows are still present.
    """
    parts: List[str] = []
    done = 0
    for start, end, lines in _narrate_tables(text, mode):
        parts += text[done:start], "\n".join(line.text for line in lines)
        done = end
    return "".join((*parts, text[done:]))


def _narrate_tables(text: str, mode: str) -> List[Tuple[int, int, List[_Line]]]:
    """Return each table in *text*: its range, and the lines to speak for it.

    The range ends before the line break of the last row.  The last line is
    empty, so what follows the table stands apart from it.
    """
    if mode not in ("structured", "flat", "skip"):
        mode = "structured"

    found: List[Tuple[int, int, List[_Line]]] = []
    for table in _TABLE_RE.finditer(text):
        block = table.group().split("\n")
        result: List[_Line] = []
        found.append((table.start(), table.end(), result))

        if mode == "skip":
            raw = [
                c.strip() for c in block[0].strip().strip("|").split("|") if c.strip()
            ]
            n = len(raw)
            result.append(
                _Line(f"Table with {n} column{'s' if n != 1 else ''} \u2014 skipped.")
            )
            result.append(_Line(""))
            continue

        # Parse cells.
        parsed: List[List[str]] = [
            [
                c.strip()
                for c in bl.strip().removeprefix("|").removesuffix("|").split("|")
            ]
            for bl in block
        ]

        # Separate header from data rows (skip separator lines).
        header: List[str] = []
        data_rows: List[List[str]] = []
        for cells in parsed:
            if bool(cells) and all(re.match(r"^[-:]+$", c) for c in cells if c):
                continue  # separator row
            if not header:
                header = cells
            else:
                data_rows.append(cells)

        if mode == "flat":
            for cells in [header] + data_rows:
                clean = [c for c in cells if c]
                if clean:
                    result.append(_Line(".  ".join(clean) + "."))
            result.append(_Line(""))
            continue

        # structured mode
        result.append(_speak_header(header))
        for ri, data in enumerate(data_rows, 1):
            result.append(_speak_row(ri, header, data))
        result.append(_Line(""))

    return found


def _speak_header(names: List[str]) -> _Line:
    """Return the line that introduces a table with these column names.

    It counts the columns that have a name.
    """
    heads = [name for name in names if name]
    count = _columns(len(heads))
    text = f"Table with {count}: {', '.join(heads)}."
    if len(heads) == len(names):
        return _Line(text)
    start = len("Table with ")
    return _Line(text, ((start, start + len(count), _columns(len(names))),))


def _columns(n: int) -> str:
    """Return "1 column", "2 columns" and so on."""
    return f"{n} column{'s' if n != 1 else ''}"


def _speak_row(number: int, names: List[str], cells: List[str]) -> _Line:
    """Return the line for one row: "Row 2: Name is Bob, Score is 98."

    The line gives the values that are there to the column names that are there,
    in order.  After an empty cell or name that is the wrong name, and a value
    can be left over.  Positions in a document rest on these words, so they
    stay, and the fixes say what the table does.  An empty cell is "blank", and
    a column with no name has its number.
    """
    heads = [name for name in names if name]
    text = f"Row {number}: "
    fixes: List[Tuple[int, int, str]] = []
    missing: List[str] = []  # what the line leaves out before the next value
    said = 0
    for column in range(max(len(names), len(cells))):
        name = names[column] if column < len(names) else ""
        name = name or f"column {column + 1}"
        value = cells[column] if column < len(cells) else ""
        if not value or said == len(heads):
            missing.append(f"{name} is {value or 'blank'}")
            continue
        if said:
            text += ", "
        start, head = len(text), heads[said]
        if missing:
            fixes.append((start, start, "".join(f"{words}, " for words in missing)))
            missing.clear()
        if name != head:
            fixes.append((start, start + len(head), name))
        text += f"{head} is {value}"
        said += 1
    if missing:
        fixes.append((len(text), len(text), "".join(f", {words}" for words in missing)))
    return _Line(text + ".", tuple(fixes))
