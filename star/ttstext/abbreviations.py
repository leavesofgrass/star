"""Abbreviation expansion and user pronunciation-lexicon substitution."""
from .._runtime import *  # noqa: F401,F403

from functools import lru_cache

from .numbers import _sentence_ends_at
from .spans import Mapped, Rule


# -- Abbreviation table -------------------------------------------------------
# Ordered longest-first so multi-word entries match before their components.


_ABBREV_PAIRS: List[tuple] = [
    # Multi-word Latin phrases
    ("et al.", "and others"),
    ("op. cit.", "op cit"),
    # Single-token Latin / English abbreviations
    ("e.g.,", "for example,"),  # trailing-comma variant must come first
    ("e.g.", "for example"),
    ("i.e.,", "that is,"),
    ("i.e.", "that is"),
    ("etc.", "et cetera"),
    ("cf.", "compare"),
    ("ibid.", "ibid"),
    ("n.d.", "no date"),
    ("ca.", "circa"),
    ("vs.", "versus"),
    ("approx.", "approximately"),
    # Academic / publishing
    ("Fig.", "Figure"),
    ("Figs.", "Figures"),
    ("Eq.", "Equation"),
    ("Eqs.", "Equations"),
    ("Sec.", "Section"),
    ("Chap.", "Chapter"),
    ("Ref.", "Reference"),
    ("Refs.", "References"),
    ("Vol.", "Volume"),
    ("vol.", "volume"),
    ("No.", "Number"),
    ("no.", "number"),
    ("pp.", "pages"),
    ("p.", "page"),
    ("ed.", "edition"),
    ("eds.", "editors"),
    ("Dept.", "Department"),
    ("dept.", "department"),
    ("Assoc.", "Association"),
    ("Univ.", "University"),
    ("univ.", "university"),
    # Titles / honorifics
    ("Dr.", "Doctor"),
    ("Mr.", "Mister"),
    ("Mrs.", "Missus"),
    ("Prof.", "Professor"),
    ("Jr.", "Junior"),
    ("Sr.", "Senior"),
    ("Rev.", "Reverend"),
    ("Gen.", "General"),
    ("Gov.", "Governor"),
    # Units / measurement
    ("hr.", "hour"),
    ("min.", "minutes"),
    ("sec.", "seconds"),
    ("wt.", "weight"),
    ("avg.", "average"),
    ("temp.", "temperature"),
    ("conc.", "concentration"),
    ("est.", "estimated"),
    ("max.", "maximum"),
    # Business / organizations
    ("Inc.", "Incorporated"),
    ("Corp.", "Corporation"),
    ("Ltd.", "Limited"),
]

# Compiled once: word-boundary anchor before each abbreviation token.
# We do NOT add \b after the token because abbreviations end with '.', which is
# not a word-boundary character.
_ABBREV_RE: List[tuple] = [
    (re.compile(r"\b" + re.escape(abbr)), expansion)
    for abbr, expansion in _ABBREV_PAIRS
]


# Where a built-in entry is an abbreviation and not a word of its own.
#: Only before a number: "No. 5" and "p. 12", but not "I said no."
_BEFORE_NUMBER = frozenset(("No.", "no.", "p.", "pp."))
#: Not at the end of a sentence, unless a number comes before: "the max. value"
#: and "It took 5 min.", but not "Go to max."
_NOT_LAST = frozenset((
    "ed.", "eds.", "min.", "max.", "est.", "sec.", "temp.", "hr.", "wt.",
    "avg.", "conc.", "dept.", "univ.", "vol.",
))
_NUMBER_AFTER_RE = re.compile("[ \u00a0]*[0-9]")
_NUMBER_BEFORE_RE = re.compile("[0-9][ \u00a0]*\\Z")


def _in_context(abbr: str, text: str, start: int, end: int) -> bool:
    """Return whether the built-in *abbr* is an abbreviation where it stands."""
    if abbr in _BEFORE_NUMBER:
        return _NUMBER_AFTER_RE.match(text, end) is not None
    if abbr in _NOT_LAST:
        return not _sentence_ends_at(text, end) or (
            _NUMBER_BEFORE_RE.search(text, max(0, start - 8), start) is not None
        )
    return True


@lru_cache(maxsize=8)
def _abbreviation_rule(custom: Tuple[Tuple[str, str], ...] = ()) -> Rule:
    """Return the rule for the built-in list and the user's *custom* pairs.

    All of them are one pattern, so text that came from one expansion is never
    expanded again.  The user's entries come first and apply everywhere.
    """
    mine = dict(sorted(custom, key=lambda pair: -len(pair[0])))
    built_in = {abbr: said for abbr, said in _ABBREV_PAIRS if abbr not in mine}

    def expand(m: re.Match) -> Optional[Tuple[str]]:
        abbr, text, end = m.group(), m.string, m.end()
        said = mine.get(abbr)
        if said is None:
            if not _in_context(abbr, text, m.start(), end):
                return None
            said = built_in[abbr]
        at_line_end = end == len(text) or text[end] in "\r\n"
        if abbr.endswith(".") and at_line_end and not said.endswith("."):
            said += "."  # the period also ended the sentence
        return (said,)

    words = "|".join(re.escape(abbr) for abbr in (*mine, *built_in))
    return Rule(re.compile(rf"\b(?:{words})"), expand)


def _map_abbreviations(
    text: str, custom: Optional[Dict[str, str]] = None
) -> Optional[Mapped]:
    """Expand abbreviations with their map, or return None for no change."""
    pairs = tuple((abbr, str(said)) for abbr, said in (custom or {}).items() if abbr)
    return _abbreviation_rule(pairs).apply(text)


def _expand_abbreviations(text: str, custom: Optional[Dict[str, str]] = None) -> str:
    """Expand common and user-defined abbreviations for natural TTS output.

    Custom expansions (from settings["abbrev_expansions"]) take precedence over
    the built-in list.  They are inserted as they are written, so a backslash
    in one is only a backslash.
    """
    changed = _map_abbreviations(text, custom)
    return changed.text if changed else text


@lru_cache(maxsize=8)
def _pronunciation_rule(lexicon: Tuple[Tuple[str, str], ...]) -> Rule:
    """Return the rule for a lexicon: one pattern, the longest term first."""
    pairs = sorted(lexicon, key=lambda pair: -len(pair[0]))
    # Use word boundaries when the term starts/ends with a word char so "CHF"
    # matches the standalone token, not letters inside other words.
    terms = "|".join(
        "({}{}{})".format(
            r"\b" if term[0].isalnum() else "",
            re.escape(term),
            r"\b" if term[-1].isalnum() else "",
        )
        for term, _ in pairs
    )
    return Rule(
        re.compile(terms, re.IGNORECASE), lambda m: (pairs[m.lastindex - 1][1],)
    )


def _map_pronunciations(text: str, lexicon: Dict[str, str]) -> Optional[Mapped]:
    """Apply the lexicon with its map, or return None for no change."""
    pairs = tuple((term, str(said)) for term, said in lexicon.items() if term)
    return _pronunciation_rule(pairs).apply(text) if pairs else None


def _apply_pronunciations(text: str, lexicon: Dict[str, str]) -> str:
    """Replace each lexicon *term* with its user-defined spoken form.

    Matching is case-insensitive and whole-word; where two terms could match,
    the longer one does.  A replacement is inserted literally, and no other
    term changes it.  This lets domain vocabulary — drug names, anatomy,
    acronyms — be spoken correctly and consistently regardless of the TTS
    engine.
    """
    changed = _map_pronunciations(text, lexicon)
    return changed.text if changed else text
