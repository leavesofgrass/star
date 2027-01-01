"""Number, date, time, currency, and ordinal normalization for TTS."""
from .._runtime import *  # noqa: F401,F403

from .spans import MapBuilder, Mapped, Rule, apply_rules, chain


# -- Number normalization helpers --------------------------------------------

_ONES = [
    "",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = [
    "",
    "",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
]

_MONTHS_NUM: Dict[str, str] = {
    "01": "January",
    "02": "February",
    "03": "March",
    "04": "April",
    "05": "May",
    "06": "June",
    "07": "July",
    "08": "August",
    "09": "September",
    "10": "October",
    "11": "November",
    "12": "December",
}


def _int_to_words(n: int) -> str:
    """Convert a non-negative integer to English words."""
    if n == 0:
        return "zero"
    if n < 0:
        return "negative " + _int_to_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return _TENS[t] + ("-" + _ONES[o] if o else "")
    if n < 1000:
        h, r = divmod(n, 100)
        return _ONES[h] + " hundred" + (" " + _int_to_words(r) if r else "")
    for exp, label in [
        (12, "trillion"),
        (9, "billion"),
        (6, "million"),
        (3, "thousand"),
    ]:
        base = 10**exp
        if n >= base:
            q, r = divmod(n, base)
            return (
                _int_to_words(q) + " " + label + (" " + _int_to_words(r) if r else "")
            )
    return str(n)


def _year_to_words(year: int) -> str:
    """Read a 4-digit year naturally.

    1984 -> nineteen eighty-four   2024 -> twenty twenty-four
    1900 -> nineteen hundred       2000 -> two thousand
    """
    if not (100 <= year <= 2999):
        return _int_to_words(year)
    century, decade = divmod(year, 100)
    if decade == 0:
        # Round millennia read as "<n> thousand" (2000 → two thousand, 1000 →
        # one thousand); other round centuries stay "<century> hundred"
        # (1900 → nineteen hundred).
        if year % 1000 == 0:
            return _int_to_words(year)
        return _int_to_words(century) + " hundred"
    if decade < 10:
        return _int_to_words(century) + " oh " + _int_to_words(decade)
    return _int_to_words(century) + " " + _int_to_words(decade)


def _ordinal_to_words(n: int) -> str:
    """Convert a positive integer to its ordinal word form.

    1 -> first   21 -> twenty-first   100 -> one hundredth
    Compound ordinals are built by recurring on the last component so that
    21 -> twenty-first (not twenty-onth), 23 -> twenty-third, etc.
    """
    specials = {
        1: "first",
        2: "second",
        3: "third",
        4: "fourth",
        5: "fifth",
        6: "sixth",
        7: "seventh",
        8: "eighth",
        9: "ninth",
        10: "tenth",
        11: "eleventh",
        12: "twelfth",
    }
    if n in specials:
        return specials[n]
    if n < 0:
        return "negative " + _ordinal_to_words(-n)
    # Teens 13-19: thirteenth, fourteenth, …, nineteenth
    if 13 <= n <= 19:
        return _int_to_words(n) + "th"
    # Compound: 21-99 with a non-zero ones digit -> apply ordinal only to ones
    if 20 <= n < 100:
        tens, ones = divmod(n, 10)
        if ones != 0:
            return _int_to_words(tens * 10) + "-" + _ordinal_to_words(ones)
        # Round tens (20, 30, …): twenty -> twentieth
        w = _int_to_words(n)
        return w[:-1] + "ieth"
    # Hundreds: apply ordinal to the remainder if non-zero
    if n < 1_000:
        hundreds, rest = divmod(n, 100)
        if rest != 0:
            return _int_to_words(hundreds * 100) + " " + _ordinal_to_words(rest)
        return _int_to_words(n) + "th"  # e.g. 'one hundredth'
    # Larger numbers: apply ordinal to the remainder, or just append 'th'
    for exp, label in [
        (12, "trillion"),
        (9, "billion"),
        (6, "million"),
        (3, "thousand"),
    ]:
        base = 10**exp
        if n >= base:
            q, r = divmod(n, base)
            if r != 0:
                return _int_to_words(q) + " " + label + " " + _ordinal_to_words(r)
            return _int_to_words(q) + " " + label + "th"
    return _int_to_words(n) + "th"


def _decimal_digits_to_words(digits: str) -> str:
    """Read decimal digits one at a time: "14" -> "one four"."""
    return " ".join(_ONES[int(d)] if d != "0" else "zero" for d in digits)


def _plural(words: str) -> str:
    """Return the plural of a spoken number: "twenty twenty", "twenty twenties"."""
    if words.endswith("y"):
        return words[:-1] + "ies"
    return words + ("es" if words.endswith(("x", "s")) else "s")


# -- Reading the numbers a rule matched --------------------------------------

#: The most digits star reads as one amount.  A longer run is a code, not an
#: amount, and is left for the engine.
_MAX_DIGITS = 15


def _number(digits: Optional[str]) -> Optional[int]:
    """Return *digits*, which may hold commas, as a number, or None."""
    digits = (digits or "").replace(",", "")
    if not digits or len(digits) > _MAX_DIGITS:
        return None
    return int(digits)


def _before(m: re.Match) -> str:
    """Return the character before the match, or an empty string."""
    return m.string[m.start() - 1:m.start()] if m.start() else ""


def _after(m: re.Match) -> str:
    """Return the character after the match, or an empty string."""
    return m.string[m.end():m.end() + 1]


_DOT_DIGIT_RE = re.compile(r"\.\d")


def _sentence_ends_at(text: str, end: int) -> bool:
    """Return whether *text* ends, or a sentence starts, after index *end*."""
    if end >= len(text) or text[end] in "\r\n":
        return True
    if not text[end].isspace():
        return False
    rest = text[end:end + 64].lstrip()
    return not rest or rest[0].isupper()


# -- Dates and times ---------------------------------------------------------


def _date_words(year: str, month: str, day: str) -> Tuple[str]:
    name = _MONTHS_NUM[month.zfill(2)]
    return (f"{name} {_ordinal_to_words(int(day))}, {_year_to_words(int(year))}",)


#: Books of the Bible and their short forms, for "John 3:16".
_BOOKS = frozenset(
    """
    Genesis Gen Exodus Exod Ex Leviticus Lev Numbers Num Deuteronomy Deut
    Joshua Josh Judges Judg Ruth Samuel Sam Kings Kgs Chronicles Chr Ezra
    Nehemiah Neh Esther Esth Job Psalm Psalms Ps Proverbs Prov Ecclesiastes
    Eccl Song Songs Isaiah Isa Jeremiah Jer Lamentations Lam Ezekiel Ezek
    Daniel Dan Hosea Hos Joel Amos Obadiah Obad Jonah Micah Mic Nahum Nah
    Habakkuk Hab Zephaniah Zeph Haggai Hag Zechariah Zech Malachi Mal Matthew
    Matt Mt Mark Mk Luke Lk John Jn Acts Romans Rom Corinthians Cor Galatians
    Gal Ephesians Eph Philippians Phil Colossians Col Thessalonians Thess
    Timothy Tim Titus Philemon Phlm Hebrews Heb James Jas Peter Pet Jude
    Revelation Rev
    """.split()
)
_LAST_WORD_RE = re.compile(r"([^\W\d_]+)\.? \Z")


def _minutes(minute: int) -> str:
    """Return " oh five" for 5, " thirty" for 30 and nothing for 0."""
    if not minute:
        return ""
    return (" oh " if minute < 10 else " ") + _int_to_words(minute)


def _time(m: re.Match) -> Tuple[str]:
    hour, minute = int(m.group(1)), int(m.group(2))
    second = int(m.group(3) or 0)
    half = (m.group(4) or m.group(5) or "").upper()
    if not half and m.group(3) is None:
        before = _LAST_WORD_RE.search(m.string, max(0, m.start() - 20), m.start())
        if before and before.group(1) in _BOOKS:
            return (f"{_int_to_words(hour)} {_int_to_words(minute)}",)
    tail = ""
    if second:
        tail = f" and {_int_to_words(second)} second{'s' if second != 1 else ''}"
    elif not minute and not half and hour in (0, 12):
        return ("noon" if hour else "midnight",)
    zero = len(m.group(1)) == 2 and hour < 10
    if not half and (zero or hour > 12):
        # A 24-hour time is read as it is written, with no AM or PM added.
        words = ("oh " if zero and hour and not minute else "") + _int_to_words(hour)
        return (words + (_minutes(minute) or " hundred") + tail,)
    if half == "P" or (not half and hour >= 12):
        half = "PM"
    else:
        half = "AM"
    words = f"{_int_to_words(hour % 12 or 12)}{_minutes(minute)} {half}{tail}"
    if m.group(5) and _sentence_ends_at(m.string, m.end()):
        words += "."  # the period of "a.m." also ended the sentence
    return (words,)


# -- Amounts -----------------------------------------------------------------

_CURRENCY = {
    "$": ("dollar", "dollars", "cent", "cents"),
    "\u00a3": ("pound", "pounds", "penny", "pence"),
    "\u20ac": ("euro", "euros", "cent", "cents"),
}


def _point(whole: int, decimals: str) -> str:
    return f"{_int_to_words(whole)} point {_decimal_digits_to_words(decimals)}"


def _currency(m: re.Match) -> Optional[Tuple[str]]:
    major, majors, minor, minors = _CURRENCY[m.group(1)]
    whole = _number(m.group(2))
    decimals = m.group(3) or ""
    if whole is None:
        return None
    if len(decimals) > 2:
        return (f"{_point(whole, decimals)} {majors}",)
    small = int(decimals.ljust(2, "0"))
    parts = []
    if whole or not small:
        parts.append(f"{_int_to_words(whole)} {major if whole == 1 else majors}")
    if small:
        parts.append(f"{_int_to_words(small)} {minor if small == 1 else minors}")
    return (" and ".join(parts),)


def _percent(m: re.Match) -> Optional[Tuple[str]]:
    whole, mark, decimals = _number(m.group(1)), m.group(2), m.group(3)
    if whole is None:
        return None
    if mark == "," and ("," in m.group(1) or len(decimals) == 3):
        return None  # neither a decimal comma nor a thousands separator
    amount = _point(whole, decimals) if decimals else _int_to_words(whole)
    return (f"{amount} percent",)


def _ordinal(m: re.Match) -> Optional[Tuple[str]]:
    n = _number(m.group(1))
    return None if n is None else (_ordinal_to_words(n),)


def _comma_number(m: re.Match) -> Optional[Tuple[str]]:
    whole, decimals = _number(m.group(1)), m.group(2)
    if whole is None:
        return None
    return (_point(whole, decimals) if decimals else _int_to_words(whole),)


def _dotted(m: re.Match) -> Optional[Tuple[str]]:
    """Read a version or an address part by part: "1 dot 2 dot 3"."""
    before = _before(m)
    if before.isdigit() or before == "." or _DOT_DIGIT_RE.match(m.string, m.end()):
        return None
    words = " dot ".join(m.group().split("."))
    return ((" " if before.isalpha() else "") + words,)


def _decimal(m: re.Match) -> Optional[Tuple[str]]:
    before, after = _before(m), _after(m)
    if before.isdigit() or before in ("/", "-", ".") or after in ("/", "-"):
        return None
    if _DOT_DIGIT_RE.match(m.string, m.end()):
        return None
    whole = _number(m.group(1))
    return None if whole is None else (_point(whole, m.group(2)),)


def _leading_dot(m: re.Match) -> Optional[Tuple[str]]:
    before = _before(m)
    if before and not before.isspace() and before != "(":
        return None
    return (f"point {_decimal_digits_to_words(m.group(1))}",)


def _decade(m: re.Match) -> Optional[Tuple[str]]:
    year = int(m.group(1))
    return (_plural(_year_to_words(year)),) if 1000 <= year <= 2099 else None


def _plain_integer(m: re.Match) -> Optional[Tuple[str]]:
    digits = m.group(1)
    n = _number(digits)
    if n is None or digits[0] == "0":
        return None  # a code such as 00123, not an amount
    if _before(m) == "." or _DOT_DIGIT_RE.match(m.string, m.end()):
        return None
    return (_year_to_words(n) if 1000 <= n <= 2099 else _int_to_words(n),)


_COMMAS = r"[0-9]{1,3}(?:,[0-9]{3})+"

# The most specific form first, so a date is not read as a number.
_NUMBER_RULES = (
    Rule(  # ISO date, YYYY-MM-DD
        re.compile(r"\b([0-9]{4})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])\b"),
        lambda m: _date_words(m.group(1), m.group(2), m.group(3)),
    ),
    Rule(  # US date, MM/DD/YYYY
        re.compile(r"\b(0?[1-9]|1[0-2])/(0?[1-9]|[12][0-9]|3[01])/([0-9]{4})\b"),
        lambda m: _date_words(m.group(3), m.group(1), m.group(2)),
    ),
    Rule(  # time, with the space before AM or PM only when one follows
        re.compile(
            r"(?<![:.])\b([01]?[0-9]|2[0-3]):([0-5][0-9])(?::([0-5][0-9]))?(?!:?[0-9])"
            r"(?:[ \t\u00a0]*(?:([AaPp])[Mm]\b|([AaPp])\.[Mm]\.)|\b)"
        ),
        _time,
    ),
    Rule(
        re.compile(rf"([$\u00a3\u20ac])({_COMMAS}|[0-9]+)(?:\.([0-9]+))?"), _currency
    ),
    Rule(re.compile(rf"\b({_COMMAS}|[0-9]+)(?:([.,])([0-9]+))?%"), _percent),
    Rule(re.compile(r"\b([0-9]+)(?:st|nd|rd|th)\b", re.IGNORECASE), _ordinal),
    Rule(re.compile(rf"\b({_COMMAS})(?:\.([0-9]+))?\b"), _comma_number),
    Rule(re.compile(r"[0-9]+(?:\.[0-9]+){2,}"), _dotted),
    Rule(re.compile(r"\b([0-9]+)\.([0-9]+)\b"), _decimal),
    Rule(re.compile(r"\.([0-9]+)\b"), _leading_dot),
    Rule(re.compile(r"\b([0-9]{4})s\b"), _decade),
    Rule(re.compile(r"\b([0-9]{4,})\b"), _plain_integer),
)


# -- Identifiers, read digit by digit ----------------------------------------

_GAP = r"[ \t\u00a0]*"
_PHONE = r"(?:\+?1[ .-]?)?(?:\([0-9]{3}\)[ ]?|[0-9]{3}[ .-])?[0-9]{3}[ .-][0-9]{4}"
# With no label the area code is needed, and no spaces between the parts.
_BARE_PHONE = r"(?:\+1[ .-]?|1[.-])?(?:\([0-9]{3}\)[ ]?|[0-9]{3}[.-])[0-9]{3}[.-][0-9]{4}"

# A label that says the number after it is an identifier, and the number.
_IDENTIFIER_RE = re.compile(
    rf"\b(?:CPT|HCPCS)(?:[ ]code)?[:\x23]?{_GAP}(?P<cpt>[0-9]{{4}}[0-9A-Za-z])\b"
    rf"|\bPMID:?{_GAP}(?P<pmid>[0-9]{{1,9}})\b"
    rf"|\bNCT{_GAP}(?P<nct>[0-9]{{8}})\b"
    rf"|\bZIP(?:[ ]code)?:?{_GAP}(?P<zip>[0-9]{{5}}(?:-[0-9]{{4}})?)\b"
    rf"|(?:\bdoi:?{_GAP}|\bdoi\.org/)(?P<doi>10\.[0-9]{{4,9}}/\S+)"
    rf"|\bISBN(?:-1[03])?:?{_GAP}(?P<isbn>[0-9][0-9 -]{{8,15}}[0-9X])\b"
    rf"|\b(?:phone|telephone|tel\.?|fax)(?:[ ](?:number|no\.))?:?{_GAP}"
    rf"(?P<phone>{_PHONE})\b"
    rf"|(?P<bare>{_BARE_PHONE})",
    re.IGNORECASE,
)


def _identifier(m: re.Match) -> Optional[Tuple[int, int]]:
    """Return the range of the identifier *m* found, or None if it is not one."""
    kind = m.lastgroup or ""
    start, end = m.span(kind)
    text = m.string
    if kind == "doi":
        # Punctuation after a DOI is not part of it.  A bracket is, when it
        # closes one inside the DOI.
        while end > start:
            found = text[start:end]
            loose = found.endswith(")") and found.count(")") > found.count("(")
            if not loose and found[-1] not in ".,;:!?'\"]>":
                break
            end -= 1
    elif kind == "isbn":
        digits = [ch for ch in m.group(kind).upper() if ch not in " -"]
        if len(digits) not in (10, 13):
            return None
    elif kind == "bare":
        before, after = _before(m), _after(m)
        if before.isalnum() or before in ("-", ".", "/", "+") or after.isalnum():
            return None
        if after in ("-", ".", "/") and text[end + 1:end + 2].isdigit():
            return None
    return (start, end) if start < end else None


def _spell(built: MapBuilder, text: str, start: int, end: int) -> None:
    """Add the identifier at *start* to *end*, each digit as its own word."""
    previous = ""
    for at in range(start, end):
        ch = text[at]
        after_word = built.last.isalnum()
        if ch.isalnum() and (after_word or (not previous and built.last == ":")):
            if not (ch.isalpha() and previous.isalpha()):
                built.replace(" ", at, at)
        if ch in "0123456789":
            built.replace(_decimal_digits_to_words(ch), at, at + 1)
        elif ch == ".":
            if after_word:
                built.replace(" ", at, at)
            built.replace("dot", at, at + 1)
        else:
            built.literal(ch, at)
        previous = ch


def _spell_identifiers(text: str) -> Optional[Mapped]:
    """Read identifiers digit by digit: "PMID 123" is "PMID one two three"."""
    built: Optional[MapBuilder] = None
    done = 0
    match = _IDENTIFIER_RE.search(text)
    while match is not None:
        found = _identifier(match)
        if found is None:
            match = _IDENTIFIER_RE.search(text, match.start() + 1)
            continue
        built = built or MapBuilder()
        built.literal(text[done:found[0]], done)
        _spell(built, text, *found)
        done = found[1]
        match = _IDENTIFIER_RE.search(text, done)
    if built is None:
        return None
    built.literal(text[done:], done)
    return built.finish()


_HAS_DIGIT_RE = re.compile(r"[0-9]")


def _map_numbers(text: str) -> Optional[Mapped]:
    """Apply the number rules with their map, or return None for no change."""
    if not _HAS_DIGIT_RE.search(text):
        return None
    return chain(
        text, (_spell_identifiers, lambda changed: apply_rules(changed, _NUMBER_RULES))
    )


def _normalize_numbers(text: str) -> str:
    """Expand common numeric patterns to spoken English.

    Processed in specificity order:
      Identifiers   PMID 123, ZIP 97239, a DOI, a phone number: digit by digit
      ISO dates     YYYY-MM-DD
      US dates      MM/DD/YYYY
      Times         HH:MM or HH:MM:SS, with AM or PM; a 24-hour time as written
      Currency      dollar sign, pound sign, euro sign
      Percentages   N% or N.N%
      Ordinals      1st 2nd 3rd 4th ...
      Comma numbers   1,234,567 and 1,234.5
      Dotted runs   v1.2.3 and 192.168.1.1: part by part
      Decimals      N.N and .N
      Decades       the 1990s
      Plain integers >= 1000 (4-digit treated as years 1000-2099)
    """
    changed = _map_numbers(text)
    return changed.text if changed else text
