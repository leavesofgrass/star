"""LaTeX / math-notation to spoken-English normalization for TTS.

Math between delimiters (``$x^2$``, ``$$...$$``, ``\\(...\\)``, ``\\[...\\]``) is
read as LaTeX.  Outside them only what is plainly math changes: a command star
knows, a power, a one-letter name with a subscript, and a few operator symbols.
So ``snake_case``, ``{braces}`` and ``C:\\notes`` in prose stay as they are.
"""
from .._runtime import *  # noqa: F401,F403

from .spans import MapBuilder, Mapped, Rule, apply_rules, chain, identity

# -- Commands and symbols that are said as words -----------------------------

_GREEK = (
    "alpha beta gamma delta epsilon zeta eta theta lambda mu nu xi pi rho sigma "
    "tau phi chi psi omega Gamma Delta Theta Lambda Pi Sigma Phi Psi Omega"
).split()

_COMMANDS: Dict[str, str] = {
    **{name: name for name in _GREEK},
    # Trig and common functions
    "arcsin": "arcsine",
    "arccos": "arccosine",
    "arctan": "arctangent",
    "sin": "sine",
    "cos": "cosine",
    "tan": "tangent",
    "cot": "cotangent",
    "sec": "secant",
    "csc": "cosecant",
    "ln": "natural log",
    "log": "log",
    "exp": "e to the power",
    "lim": "limit",
    "sum": "sum",
    # Operators
    "times": "times",
    "div": "divided by",
    "pm": "plus or minus",
    "neq": "not equal to",
    "leq": "less than or equal to",
    "le": "less than or equal to",
    "geq": "greater than or equal to",
    "ge": "greater than or equal to",
    "approx": "approximately equal to",
    "infty": "infinity",
    "rightarrow": "approaches",
    "to": "approaches",
    "leftarrow": "from",
    "nabla": "gradient of",
    "partial": "partial",
    "prod": "product",
    "int": "integral",
}

_SYMBOLS: Dict[str, str] = {
    "\u00d7": "times",
    "\u00f7": "divided by",
    "\u2260": "not equal to",
    "\u2264": "less than or equal to",
    "\u2265": "greater than or equal to",
    "\u2248": "approximately equal to",
    "\u221e": "infinity",
    "\u2192": "approaches",
    "\u2190": "from",
}


def _command(m: re.Match) -> Optional[Tuple[str]]:
    said = _COMMANDS.get(m.group(1))
    return None if said is None else (f" {said} ",)


_SYMBOL_RULE = Rule(
    re.compile("[" + "".join(_SYMBOLS) + "]"),
    lambda m: (f" {_SYMBOLS[m.group()]} ",),
    padded=True,
)

# -- Commands with arguments --------------------------------------------------
# An argument holds no braces, so the innermost command matches first and the
# one around it on the next round.

_ARGUMENT = r"\{([^{}]*)\}"
_STRUCTURES = (
    Rule(re.compile(r"\\bar" + _ARGUMENT), (1, "-bar")),
    Rule(re.compile(r"\\hat" + _ARGUMENT), (1, "-hat")),
    Rule(re.compile(r"\\tilde" + _ARGUMENT), (1, "-tilde")),
    Rule(re.compile(r"\\overline" + _ARGUMENT), (1, " bar")),
    Rule(
        re.compile(r"\\[dt]?frac" + _ARGUMENT + r"\s*" + _ARGUMENT),
        (" ", 1, " over ", 2, " "), padded=True,
    ),
    Rule(
        re.compile(r"\\sqrt\[([^\]]+)\]" + _ARGUMENT),
        (" ", 1, "-th root of ", 2, " "), padded=True,
    ),
    Rule(
        re.compile(r"\\sqrt" + _ARGUMENT), (" square root of ", 1, " "), padded=True
    ),
)
# "\textbf{word}": a command star does not know gives its argument.
_ANY_STRUCTURE = Rule(
    re.compile(
        r"\\(?!(?:bar|hat|tilde|overline|[dt]?frac|sqrt)\b)[A-Za-z]+\*?" + _ARGUMENT
    ),
    (1,),
)


def _power_rules(base: str, end: str) -> Tuple[Rule, ...]:
    """Return the rules for a power; *base* and *end* say what stands beside it."""
    return (
        Rule(re.compile(base + rf"\^(?:\{{-1\}}|-1{end})"), (" inverse ",), True),
        Rule(re.compile(base + r"\^(?:\{2\}|2(?![0-9]))"), (" squared ",), True),
        Rule(re.compile(base + r"\^(?:\{3\}|3(?![0-9]))"), (" cubed ",), True),
        Rule(re.compile(base + r"\^\{-([0-9]+)\}"), (" to the negative ", 1, " "), True),
        Rule(re.compile(base + r"\^\{([^{}]+)\}"), (" to the ", 1, " "), True),
        Rule(
            re.compile(base + rf"\^-([0-9]+){end}"),
            (" to the negative ", 1, " "), True,
        ),
        Rule(
            re.compile(base + rf"\^([0-9]+|\w){end}"), (" to the ", 1, " "), True
        ),
    )


_SUBSCRIPTS = (
    Rule(re.compile(r"_\{([A-Za-z])([A-Za-z])\}"), (" sub ", 1, " ", 2, " "), True),
    Rule(re.compile(r"_\{([^{}]+)\}"), (" sub ", 1, " "), True),
    Rule(re.compile(r"_([0-9]+|\w)"), (" sub ", 1, " "), True),
)

# -- Between delimiters -------------------------------------------------------

_FIRST = (
    # Spacing and line breaks: "\,", "\\", "\quad", "~", and the "&" of a matrix.
    Rule(re.compile(r"\\\\|\\[,;:!> ]|\\q?quad(?![A-Za-z])|[~&]"), (" ",), True),
    Rule(re.compile(r"\\([A-Za-z]+)"), _command, True),
    _SYMBOL_RULE,
)
_BRACED = (*_STRUCTURES, *_power_rules("", ""), *_SUBSCRIPTS, _ANY_STRUCTURE)
_LAST = (
    Rule(re.compile(r"\\[A-Za-z]+\s*"), (" ",), True),
    Rule(re.compile(r"\\?[{}]|\\"), ("",)),
)
#: Deeper nesting than this is read with what is left of its braces removed.
_MAX_ROUNDS = 12

# -- In prose ------------------------------------------------------------------

# A backslash after a letter pair, a colon or a slash is part of a path.
_NOT_PATH = r"(?<![A-Za-z]{2})(?<![:\\/])"
# A one-letter name, or a command, that can have a subscript.
_NAME = r"(\\[A-Za-z]+|(?<![\w\\])[A-Za-z])"
_PROSE = (
    Rule(re.compile(r"(?<![A-Za-z:\\/])\\([$%&#_])"), (1,)),  # an escaped mark
    *_power_rules(r"(?<=[A-Za-z0-9)\]}])", r"(?!\w)"),
    Rule(
        re.compile(_NAME + r"_\{([A-Za-z])([A-Za-z])\}"),
        (1, " sub ", 2, " ", 3, " "), True,
    ),
    Rule(re.compile(_NAME + r"_\{([^{}]+)\}"), (1, " sub ", 2, " "), True),
    Rule(re.compile(_NAME + r"_([0-9]+|[A-Za-z])(?!\w)"), (1, " sub ", 2, " "), True),
    *_STRUCTURES,
    Rule(re.compile(_NOT_PATH + r"\\([A-Za-z]+)"), _command, True),
    _ANY_STRUCTURE,
    _SYMBOL_RULE,
)

_HINT_RE = re.compile(r"[\\^_$" + "".join(_SYMBOLS) + "]")
# Inline "$" follows Pandoc: a non-space after the first, a non-space before the
# second and no digit after it.  So "$5 and $10" is money.
_REGION_RE = re.compile(
    r"(?<!\\)(?:\\\\)*(?:"
    r"(?P<display>\$\$(?=[^$])(.+?)\$\$)"
    r"|(?P<inline>\$(?=[^\s$])((?:\\.|[^$\\])*)(?<!\s)\$(?![0-9]))"
    r"|(?P<square>\\\[(.+?)\\\])"
    r"|(?P<round>\\\((.+?)\\\)))",
    re.DOTALL,
)


def _map_region(text: str) -> Mapped:
    """Return the LaTeX *text* as it is spoken."""
    steps = [lambda changed: apply_rules(changed, _FIRST)]
    steps += [lambda changed: apply_rules(changed, _BRACED)] * _MAX_ROUNDS
    steps += [lambda changed: apply_rules(changed, _LAST)]
    return chain(text, steps) or identity(text)


def _map_math(text: str) -> Optional[Mapped]:
    """Speak the math in *text* with its map, or return None for no change."""
    if not _HINT_RE.search(text):
        return None
    built = MapBuilder()
    done = 0
    changed = False

    def prose(end: int) -> None:
        nonlocal changed
        mapped = apply_rules(text[done:end], _PROSE)
        if mapped is None:
            built.literal(text[done:end], done)
        else:
            changed = True
            _join(built, mapped, done)

    for match in _REGION_RE.finditer(text):
        group = match.lastgroup
        outer, whole_end = match.span(group)
        start, end = match.span(match.re.groupindex[group] + 1)
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start == end:
            continue
        prose(outer)
        built.replace("", outer, start)
        _join(built, _map_region(text[start:end]), start)
        built.replace("", end, whole_end)
        done, changed = whole_end, True
    if not changed:
        return apply_rules(text, _PROSE)
    prose(len(text))
    return built.finish()


def _join(built: MapBuilder, mapped: Mapped, offset: int) -> None:
    """Add *mapped*, with a space first where two words would run together."""
    if built.last.isalnum() and mapped.text[:1].isalnum():
        built.replace(" ", offset, offset)
    built.extend(mapped, offset)


def _normalize_math_inline(text: str) -> str:
    """Convert LaTeX math notation to spoken English for TTS.

    Applied to plain text before it reaches the speech engine.
    Handles the most common patterns in academic/STEM writing.
    """
    changed = _map_math(text)
    return changed.text if changed else text
