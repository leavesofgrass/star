"""One program's settings in one TOML file, read and written with care.

This module uses only the standard library and imports nothing from star, so
another program can carry a copy of it.  :class:`SettingsFile` is told which
settings to expect (:class:`Setting`) and offers seven operations: ``load``,
``get``, ``set``, ``reset``, ``save``, ``describe`` and ``convert``.

What it promises about the file:

* only what was changed is written, one setting at a time, and every other byte
  stays as it was: comments, order, line endings and settings it does not know;
* each edit is read back before it is saved.  If anything but the intended
  settings changed, nothing is written;
* the file is read again before each save, so two open programs do not undo
  each other, and a damaged file is never written over;
* a save writes a new file beside the old one and swaps it in.

Python reads TOML (``tomllib``) but has no writer; the one here writes TOML 1.0.
"""
from __future__ import annotations

import copy
import logging
import math
import os
import re
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

_log = logging.getLogger(__name__)

#: The waits between five tries at a file another program is holding, in
#: seconds: half a second in all.
RETRY_WAITS = (0.05, 0.1, 0.15, 0.2)

Path_ = Tuple[str, ...]  # where a setting is: (section, name), or (name,)


class Problem(str):
    """One plain sentence or two for the user, with its kind and its reason.

    ``kind`` is one of ``damaged``, ``locked``, ``wrong value``, ``unknown``,
    ``newer``, ``not saved`` and ``not converted``.  ``reason`` is for the log.
    """

    kind: str
    reason: str

    def __new__(cls, text: str, kind: str = "", reason: str = "") -> "Problem":
        problem = super().__new__(cls, text)
        problem.kind = kind
        problem.reason = reason
        return problem


@dataclass(frozen=True)
class Setting:
    """One setting to expect in the file.

    ``key`` is the program's own name for it, ``section`` and ``name`` are its
    place in the file.  Its kind is the kind of ``default``.  A table whose
    default has entries is merged with that default when read.  A ``retired``
    setting is read from files older than the program, so an upgrade step can
    use it, and is unknown in any other file.
    """

    key: str
    section: str
    name: str
    default: Any
    retired: bool = False


@dataclass(frozen=True)
class Description:
    """What ``describe`` says about a setting."""

    file: str  # the file it is kept in
    section: str
    name: str  # its name in the file
    old_name: str  # the program's own name for it, and its name before TOML
    kind: str
    default: Any
    allowed: Tuple[Any, ...] = ()
    help: str = ""


# =============================================================================
# Values
# =============================================================================


def kind_of(value: Any) -> str:
    """Return the kind of a value, in words; "" for one TOML cannot hold."""
    if isinstance(value, bool):  # before int: Python counts True as 1
        return "true or false"
    if isinstance(value, int):
        return "whole number"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, (list, tuple)):
        return "list"
    if isinstance(value, dict):
        return "table"
    return ""


def right_kind(value: Any, default: Any) -> bool:
    """Return True if *value* is of the kind of *default*."""
    have, want = kind_of(value), kind_of(default)
    return have == want or (have, want) == ("whole number", "number")


def same(a: Any, b: Any) -> bool:
    """Return True if two values are equal, with true and 1 kept apart."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a):
        return math.isnan(b)
    return bool(a == b)


def plain(value: Any) -> Any:
    """Return a copy of *value* as the file would give it back.

    TOML has no empty value, so a table's entry with none is left out.
    """
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return copy.deepcopy(value)


# =============================================================================
# The writer
# =============================================================================

_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_ESCAPES = {
    "\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n",
    "\f": "\\f", "\r": "\\r",
}


def toml_string(text: str) -> str:
    """Return *text* as a TOML string in double quotes."""
    out = []
    for ch in text:
        code = ord(ch)
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04X}")
        elif 0xD800 <= code <= 0xDFFF:
            raise ValueError("the text holds a character no file can hold")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def toml_key(name: str) -> str:
    """Return *name* as a TOML key, in quotes where it needs them."""
    return name if _BARE_KEY.fullmatch(name) else toml_string(name)


def toml_value(value: Any) -> str:
    """Return a value as TOML on one line."""
    kind = kind_of(value)
    if kind == "true or false":
        return "true" if value else "false"
    if kind == "whole number":
        return str(int(value))
    if kind == "number":
        return repr(float(value))
    if kind == "text":
        return toml_string(value)
    if kind == "list":
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if kind == "table":
        pairs = [f"{toml_key(k)} = {toml_value(v)}" for k, v in value.items()]
        return "{ " + ", ".join(pairs) + " }" if pairs else "{}"
    raise ValueError(f"TOML cannot hold {type(value).__name__}")


def toml_table(path: Path_, value: Dict[str, Any]) -> List[str]:
    """Return a table, and the tables inside it, as lines without endings."""
    tables = {k: v for k, v in value.items() if isinstance(v, dict)}
    lines: List[str] = []
    if len(tables) < len(value) or not value:
        lines.append("[" + ".".join(map(toml_key, path)) + "]")
        lines += [
            f"{toml_key(k)} = {toml_value(v)}"
            for k, v in value.items()
            if k not in tables
        ]
    for name, table in tables.items():
        if lines:
            lines.append("")
        lines += toml_table((*path, name), table)
    return lines


# =============================================================================
# The line editor
# =============================================================================


class EditRefused(ValueError):
    """An edit that cannot be made without changing something else."""


@dataclass
class _Piece:
    """One statement of the file, a blank line, or a comment line."""

    text: str
    kind: str  # "key", "header", "array" (a [[header]]), "blank" or "comment"
    path: Path_ = ()  # the whole path of a key or a header
    table: Path_ = ()  # the table a key is written in
    in_array: bool = False


def _path_of(parsed: Any) -> Path_:
    """Return the one path in what ``tomllib`` read from a header or a key."""
    path = []
    while isinstance(parsed, dict) and parsed:
        ((name, parsed),) = parsed.items()
        path.append(name)
        if isinstance(parsed, list):  # [[a header of an array]]
            parsed = parsed[0]
    return tuple(path)


def _split_key(statement: str) -> Tuple[int, Path_]:
    """Return where the value of a ``key = value`` begins, and the key's path."""
    for at, ch in enumerate(statement):
        if ch == "=":
            try:
                parsed = tomllib.loads(statement[: at + 1] + "0")
            except ValueError:
                continue  # this one is inside a quoted key
            return at + 1, _path_of(parsed)
    raise EditRefused("a line is not a setting")


def _pieces(text: str) -> List[_Piece]:
    """Cut the text of a readable file into its statements.

    From a statement's first line, lines are added until ``tomllib`` can read
    the piece alone; so a value may span any number of lines.
    """
    lines = [line + "\n" for line in text.split("\n")]
    lines[-1] = lines[-1][:-1]
    if not lines[-1]:
        lines.pop()
    found: List[_Piece] = []
    table: Path_ = ()
    in_array = False
    at = 0
    while at < len(lines):
        start = lines[at].strip()
        if not start or start.startswith("#"):
            found.append(_Piece(lines[at], "comment" if start else "blank"))
            at += 1
            continue
        end = at + 1
        while True:
            piece = "".join(lines[at:end])
            try:
                parsed = tomllib.loads(piece)
                break
            except ValueError:
                if end >= len(lines):
                    raise EditRefused("a line cannot be read alone") from None
                end += 1
        if start.startswith("["):
            table = _path_of(parsed)
            in_array = start.startswith("[[")
            kind = "array" if in_array else "header"
            found.append(_Piece(piece, kind, table, table, in_array))
        else:
            path = (*table, *_split_key(piece)[1])
            found.append(_Piece(piece, "key", path, table, in_array))
        at = end
    return found


def _with_new_value(statement: str, value: Any) -> str:
    """Return a ``key = value`` with another value, its comment kept."""
    start = _split_key(statement)[0]
    body = statement.rstrip("\r\n")
    while start < len(body) and body[start] in " \t":
        start += 1
    end = len(body)
    for at in range(start, len(body)):
        if body[at] == "#":
            try:
                tomllib.loads(body[:at])
            except ValueError:
                continue  # inside the value
            end = at
            break
    while body[end - 1] in " \t":
        end -= 1
    return body[:start] + toml_value(value) + body[end:] + statement[len(body):]


def _put(pieces: List[_Piece], at: int, lines: Sequence[str], eol: str) -> None:
    """Put whole lines in front of piece number *at*."""
    if at and not pieces[at - 1].text.endswith("\n"):
        pieces[at - 1].text += eol
    pieces[at:at] = [_Piece(line + eol, "new" if line else "blank") for line in lines]


def _take_out(pieces: List[_Piece], path: Path_) -> Optional[int]:
    """Take a setting's own statements out.

    Comments stay.  Blank lines between two of its statements go.  Returns
    where a table that had a header of its own began, else None.
    """
    def own(piece: _Piece) -> bool:
        return bool(piece.path) and piece.path[: len(path)] == path

    began: Optional[int] = None
    kept: List[_Piece] = []
    at = 0
    first = True
    while at < len(pieces):
        if not own(pieces[at]):
            kept.append(pieces[at])
            at += 1
            continue
        last = at
        for after in range(at, len(pieces)):
            if own(pieces[after]):
                last = after
            elif pieces[after].path:
                break
        if first and pieces[at].kind != "key":
            comments = [p for p in pieces[at:last] if p.kind == "comment"]
            began = len(kept) + len(comments)
        first = False
        kept += [p for p in pieces[at:last] if p.kind == "comment"]
        at = last + 1
    pieces[:] = kept
    return began


def edit(text: str, path: Path_, value: Any) -> str:
    """Return *text* with the setting at *path* changed, and nothing else.

    None takes the setting out.  The result is not checked here; see
    :func:`checked_edits`.
    """
    pieces = _pieces(text)
    eol = "\r\n" if pieces and pieces[0].text.endswith("\r\n") else "\n"
    if kind_of(value) != "table" and value is not None:
        own = [p for p in pieces if p.path and p.path[: len(path)] == path]
        if len(own) == 1 and own[0].kind == "key" and own[0].path == path:
            own[0].text = _with_new_value(own[0].text, value)
            return "".join(p.text for p in pieces)
    began = _take_out(pieces, path)
    if value is not None:
        if kind_of(value) == "table":
            _put_table(pieces, began, path, value, eol)
        else:
            _put_line(pieces, path, value, eol)
    return "".join(p.text for p in pieces)


def _put_line(pieces: List[_Piece], path: Path_, value: Any, eol: str) -> None:
    """Add a setting that is one line, in its section."""
    line = f"{toml_key(path[-1])} = {toml_value(value)}"
    section = path[:-1]
    if not section:
        _put(pieces, 0, [line], eol)  # above every section
        return
    inside = [
        i for i, p in enumerate(pieces)
        if p.path and p.table == section and not p.in_array
    ]
    if inside:
        _put(pieces, inside[-1] + 1, [line], eol)
        return
    dotted = [
        i for i, p in enumerate(pieces)
        if p.kind == "key" and not p.table and p.path[:1] == section
    ]
    if dotted:  # the section is written as "section.name = value"
        _put(pieces, dotted[-1] + 1, [f"{toml_key(section[0])}.{line}"], eol)
        return
    lines = ["[" + ".".join(map(toml_key, section)) + "]", line]
    if pieces and pieces[-1].kind != "blank":
        lines.insert(0, "")
    _put(pieces, len(pieces), lines, eol)


def _put_table(
    pieces: List[_Piece], at: Optional[int], path: Path_, value: Dict[str, Any], eol: str
) -> None:
    """Add a setting that is a table: where it was, or after its section."""
    if at is None:
        at = len(pieces)
        for i, piece in enumerate(pieces):
            if piece.path[:1] == path[:1]:
                at = i + 1
        # Never between a table's header and a key of that table.
        for i in range(at, len(pieces)):
            if pieces[i].kind in ("header", "array"):
                break
            if pieces[i].kind == "key":
                at = i + 1
    lines = toml_table(path, value)
    if at and pieces[at - 1].kind not in ("blank", "comment"):
        lines.insert(0, "")
    _put(pieces, at, lines, eol)


def checked_edits(text: str, edits: Iterable[Tuple[Path_, Any]]) -> str:
    """Return *text* with *edits* made, or raise :class:`EditRefused`.

    The result is read back and compared with the values before, so an edit
    that would change anything else is refused.
    """
    wanted = tomllib.loads(text)
    for path, value in edits:
        text = edit(text, path, value)
        node = wanted
        for name in path[:-1]:
            node = node.setdefault(name, {})
            if not isinstance(node, dict):
                raise EditRefused(f"{name} is not a section")
        if value is None:
            node.pop(path[-1], None)
        else:
            node[path[-1]] = value
    try:
        got = tomllib.loads(text)
    except ValueError as exc:
        raise EditRefused(f"the edited file could not be read: {exc}") from exc

    def filled(doc: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in doc.items() if v != {}}

    if not same(filled(got), filled(wanted)):
        raise EditRefused("the edit would have changed something else")
    return text


# =============================================================================
# Files
# =============================================================================


def patiently(action: Callable[[], Any]) -> Any:
    """Do *action*, trying again while another program holds the file."""
    for wait in RETRY_WAITS:
        try:
            return action()
        except PermissionError:
            time.sleep(wait)
    return action()


def write_beside(path: Path, data: bytes) -> Path:
    """Write *data* to a new file beside *path*, and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass  # not supported on some filesystems; the write still lands
    except OSError:
        take_away(Path(name))
        raise
    return Path(name)


def take_away(temporary: Path) -> None:
    """Take away a temporary file this module wrote."""
    try:
        os.unlink(temporary)
    except OSError:
        pass


def write_safely(path: Path, data: bytes) -> None:
    """Replace *path* with *data*: it is always the old file or the new one."""
    temporary = write_beside(path, data)
    try:
        patiently(lambda: os.replace(temporary, path))
    except OSError:
        take_away(temporary)
        raise


def keep_copy(path: Path) -> str:
    """Copy a damaged file beside itself, dated.  Returns the copy's name.

    "" means no copy could be made.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}.bak")
    try:
        backup.write_bytes(path.read_bytes())
    except OSError as exc:
        _log.warning("Could not copy %s: %s", path, exc)
        return ""
    return backup.name


def wrong_values(file: str, names: Sequence[str], instead: str = "") -> Problem:
    """Return the sentence that names settings with a value of the wrong kind."""
    if not instead:
        instead = "Its default is used." if len(names) == 1 else "Their defaults are used."
    return Problem(
        f"Wrong value in {file}: {', '.join(names)}. {instead}", "wrong value"
    )


def _error_line(data: bytes, exc: BaseException) -> int:
    """Return the line an error is on, or 0 when it does not say."""
    if isinstance(exc, UnicodeDecodeError):
        return data.count(b"\n", 0, exc.start) + 1
    told = re.search(r"at line (\d+)", str(exc))
    if told:
        return int(told.group(1))
    if "end of document" in str(exc):
        return max(1, len(data.splitlines()))
    return 0


# =============================================================================
# The file
# =============================================================================

_OUT = object()  # a pending change that takes the setting's line out


class SettingsFile:
    """One program's settings file.  See the module's own text.

    *settings* lists every setting to expect.  *version_name* is the key of the
    file's version number, above every section ("" for a file with none), and
    *version* the number this program writes.  *app* is the program's name in
    the sentence about a file from a newer one.
    """

    def __init__(
        self,
        path: Path,
        settings: Iterable[Setting],
        *,
        version_name: str = "settings_version",
        version: int = 0,
        app: str = "program",
    ) -> None:
        self.path = Path(path)
        self.settings: Dict[str, Setting] = {s.key: s for s in settings}
        self.version_name = version_name
        self.newest = version
        self.app = app
        #: The version of the file as last read or written.
        self.version = version
        #: "missing", "good", "damaged" or "locked", as load() found the file.
        self.state = "missing"
        self._last: Dict[str, Any] = self._defaults()
        self._is_set: set = set()
        self._pending: Dict[str, Any] = {}
        self._raise_to: Optional[int] = None

    def _defaults(self) -> Dict[str, Any]:
        return {
            key: copy.deepcopy(s.default)
            for key, s in self.settings.items()
            if not s.retired
        }

    # ── load ──────────────────────────────────────────────────────────────

    def load(self) -> Tuple[Dict[str, Any], List[Problem]]:
        """Read the file.  Never raises.

        Returns the value of every setting, by its key, and the problems, each
        in plain sentences.
        """
        self._last = self._defaults()
        self._is_set = set()
        self._pending = {}
        self._raise_to = None
        self.version = self.newest
        name = self.path.name
        try:
            data = patiently(self.path.read_bytes)
        except (FileNotFoundError, NotADirectoryError):
            self.state = "missing"
            return self._values(), []
        except OSError as exc:
            self.state = "locked"
            return self._values(), [Problem(
                f"Cannot open {name}. Defaults are in use, and changes are not saved.",
                "locked", str(exc),
            )]
        try:
            doc = tomllib.loads(self._text(data))
        except (ValueError, RecursionError) as exc:
            self.state = "damaged"
            line = _error_line(data, exc)
            backup = keep_copy(self.path)
            return self._values(), [Problem(
                f"Damaged {name}" + (f", line {line}. " if line else ". ")
                + "Defaults are in use. "
                + (f"A copy is {backup}. " if backup else "")
                + "Changes are not saved until the file is fixed or moved away.",
                "damaged", str(exc),
            )]
        self.state = "good"
        self.version = self._version_in(doc)
        self._last, self._is_set, wrong, unknown = self._read(doc, self.version)
        problems = []
        if wrong:
            problems.append(wrong_values(name, wrong))
        if self.version_name and self.version > self.newest:
            problems.append(Problem(
                f"{name} is from a newer {self.app}. "
                "What this version knows is used. The rest is kept.", "newer",
            ))
        elif unknown:
            problems.append(Problem(
                f"Unknown settings kept in {name}: {', '.join(unknown)}.", "unknown"
            ))
        return self._values(), problems

    @staticmethod
    def _text(data: bytes) -> str:
        """Return a file's text; a byte order mark at its start is accepted."""
        text = data.decode("utf-8")
        return text[1:] if text.startswith("\ufeff") else text

    def _version_in(self, doc: Dict[str, Any]) -> int:
        """Return the version a file names; 0 when it names no whole number."""
        version = doc.get(self.version_name) if self.version_name else self.newest
        return version if kind_of(version) == "whole number" else 0

    def _read(
        self, doc: Dict[str, Any], version: int
    ) -> Tuple[Dict[str, Any], set, List[str], List[str]]:
        """Return (values, keys the file sets, wrong names, unknown names)."""
        values = self._defaults()
        found: set = set()
        wrong: List[str] = []
        unknown: List[str] = []
        places = {
            (s.section, s.name): s
            for s in self.settings.values()
            if not s.retired or version < self.newest
        }
        sections = {section for section, _name in places}
        for section, table in doc.items():
            if section == self.version_name:
                continue
            if not isinstance(table, dict):
                (wrong if section in sections else unknown).append(section)
                continue
            for name, value in table.items():
                setting = places.get((section, name))
                if setting is None:
                    unknown.append(f"[{section}] {name}")
                elif setting.retired:
                    values[setting.key] = value
                    found.add(setting.key)
                elif right_kind(value, setting.default):
                    if isinstance(value, dict):
                        value = {**copy.deepcopy(setting.default), **value}
                    values[setting.key] = value
                    found.add(setting.key)
                else:
                    wrong.append(f"[{section}] {name}")
        return values, found, wrong, unknown

    def _values(self) -> Dict[str, Any]:
        return copy.deepcopy(self._last)

    # ── get, set, reset ───────────────────────────────────────────────────

    def get(self, key: str) -> Tuple[Any, bool]:
        """Return a setting's value, and whether it is set or the default."""
        setting = self.settings[key]
        change = self._pending.get(key)
        if change is _OUT:
            return copy.deepcopy(setting.default), False
        if change is not None:
            return copy.deepcopy(change), True
        return copy.deepcopy(self._last.get(key, setting.default)), key in self._is_set

    def fitted(self, key: str, value: Any) -> Any:
        """Return *value* as the file will hold it, or raise ``ValueError``.

        No value is the default.  A decimal with nothing after the point is
        taken as a whole number where one is wanted.
        """
        default = self.settings[key].default
        if value is None:
            return copy.deepcopy(default)
        if (
            kind_of(default) == "whole number"
            and isinstance(value, float)
            and value.is_integer()
        ):
            value = int(value)
        if not right_kind(value, default):
            raise ValueError(f"{key} is a {kind_of(default)}, not {value!r}")
        value = plain(value)
        toml_value(value)  # raises for what TOML cannot hold
        if isinstance(value, dict):
            value = {**copy.deepcopy(default), **value}
        return value

    def set(self, key: str, value: Any, *, force: bool = False) -> None:
        """Change a setting; ``save`` writes it.

        A value of the wrong kind raises ``ValueError``.  A value the setting
        already has is not written, unless *force* is true.
        """
        setting = self.settings[key]
        taken_out = self._pending.pop(key, None) is _OUT
        if value is None:
            self.reset(key)
            return
        value = self.fitted(key, value)
        if taken_out and not force and same(value, setting.default):
            self._pending[key] = _OUT
        elif force or not same(value, self._last.get(key)):
            self._pending[key] = value

    def reset(self, key: str) -> None:
        """Take a setting's line out, so its default applies; ``save`` does it."""
        self._pending.pop(key, None)
        if key in self._is_set:
            self._pending[key] = _OUT

    def change_to(self, key: str) -> Any:
        """Return the value the next save writes for *key*, or None."""
        change = self._pending.get(key)
        return None if change is _OUT else change

    def raise_version(self) -> None:
        """Have the next save write this program's own version number."""
        self._raise_to = self.newest

    # ── save ──────────────────────────────────────────────────────────────

    def _written(self, key: str, value: Any) -> Any:
        """Return what the file holds for *value*: of a merged table, only the
        entries that differ from the default."""
        default = self.settings[key].default
        if isinstance(value, dict) and default:
            return {
                k: v for k, v in value.items()
                if k not in default or not same(v, default[k])
            }
        return value

    def save(self) -> List[Problem]:
        """Write the changes, and nothing else.  Never raises.

        Returns no problem when they are on disk.  Otherwise they stay pending.
        """
        if not self._pending and self._raise_to is None:
            return []
        try:
            if self.state == "locked":
                raise OSError("the file could not be opened at the start")
            try:
                before = patiently(self.path.read_bytes)
            except (FileNotFoundError, NotADirectoryError):
                before = b""
            text = self._text(before)
            mark = before[: len(before) - len(text.encode("utf-8"))]
            doc = tomllib.loads(text)
            edits: List[Tuple[Path_, Any]] = []
            version = self._version_in(doc)
            if self.version_name:
                if self.version_name not in doc:
                    version = self.newest
                elif self._raise_to is not None:
                    version = max(version, self._raise_to)
                if not same(doc.get(self.version_name), version):
                    if self.version_name not in doc or self._raise_to is not None:
                        edits.append(((self.version_name,), version))
            for key, change in self._pending.items():
                s = self.settings[key]
                value = None if change is _OUT else self._written(key, change)
                edits.append(((s.section, s.name), value))
            after = mark + checked_edits(text, edits).encode("utf-8")
            if after != before:
                write_safely(self.path, after)
        except (OSError, ValueError, RecursionError) as exc:
            return [Problem(f"Could not save {self.path.name}.", "not saved", str(exc))]
        self.state = "good"
        self.version = version
        for key, change in self._pending.items():
            setting = self.settings[key]
            if change is _OUT:
                self._is_set.discard(key)
                self._last.pop(key, None)
                if not setting.retired:
                    self._last[key] = copy.deepcopy(setting.default)
            else:
                self._is_set.add(key)
                self._last[key] = change
        self._pending = {}
        self._raise_to = None
        return []

    # ── describe ──────────────────────────────────────────────────────────

    def describe(self, key: str) -> Description:
        """Return a setting's names, its kind and its default."""
        s = self.settings[key]
        return Description(
            self.path.name, s.section, s.name, s.key, kind_of(s.default),
            copy.deepcopy(s.default),
        )

    # ── convert ───────────────────────────────────────────────────────────

    def convert(
        self,
        values: Dict[str, Any],
        *,
        version: Optional[int] = None,
        always: Iterable[str] = (),
        beside: Sequence[Tuple[Path, bytes, Callable[[bytes], bool]]] = (),
    ) -> List[Problem]:
        """Make this file from an old one's *values*, once.  Never raises.

        Only settings that differ from their defaults are written, and those
        named in *always*.  *beside* lists other files that belong to the same
        conversion: each one's path, its bytes, and a check that is given what
        was read back.  Every file is written under a temporary name and read
        back; only when all are right are they swapped in.  A problem means
        that no file was changed.
        """
        self.version = self.newest if version is None else version
        waiting: List[Tuple[Path, Path]] = []  # (temporary, where it goes)
        done: List[Tuple[Path, Path]] = []
        try:
            values = {
                key: self.fitted(key, values.get(key))
                for key, s in self.settings.items()
                if not s.retired
            }
            always = set(always)
            chosen = {
                key: value for key, value in values.items()
                if key in always or not same(value, self.settings[key].default)
            }
            for path, data, _check in beside:
                waiting.append((write_beside(path, data), path))
            waiting.append(
                (write_beside(self.path, self._new_text(chosen).encode("utf-8")), self.path)
            )
            for (temporary, path), (_path, _data, check) in zip(waiting, beside):
                if not check(temporary.read_bytes()):
                    raise ValueError(f"{path.name} did not read back the same")
            doc = tomllib.loads(self._text(waiting[-1][0].read_bytes()))
            back, found, wrong, unknown = self._read(doc, self.newest)
            if (
                wrong or unknown or found != set(chosen)
                or not same(back, values)
                or (self.version_name and self._version_in(doc) != self.version)
            ):
                raise ValueError(f"{self.path.name} did not read back the same")
            while waiting:
                temporary, path = waiting[0]
                patiently(lambda t=temporary, p=path: os.replace(t, p))
                done.append(waiting.pop(0))
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            for temporary, path in done:  # the files belong together
                try:
                    os.replace(path, temporary)
                    waiting.append((temporary, path))
                except OSError:
                    _log.exception("Could not take back %s", path)
            for temporary, _path in waiting:
                take_away(temporary)
            return [Problem(
                f"Could not make {self.path.name}.", "not converted", str(exc)
            )]
        self.state = "good"
        self._last = values
        self._is_set = set(chosen)
        self._pending = {}
        self._raise_to = None
        return []

    def _new_text(self, chosen: Dict[str, Any]) -> str:
        """Return a whole new file that holds the *chosen* settings."""
        lines: List[str] = []
        if self.version_name:
            lines.append(f"{toml_key(self.version_name)} = {self.version}")
        for section in dict.fromkeys(s.section for s in self.settings.values()):
            here = {
                self.settings[key].name: self._written(key, value)
                for key, value in chosen.items()
                if self.settings[key].section == section
            }
            if here:
                if lines:
                    lines.append("")
                lines += toml_table((section,), here)
        return "".join(line + "\n" for line in lines)
