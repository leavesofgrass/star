"""Speak-time TTS text preprocessing pipeline (the orchestrator).

There is one set of rules.  :func:`speech_steps` gives them in order, each with
its map back to the text it was given.  ``star.ttstext.narration.plan`` uses the
maps; :func:`_preprocess_tts_text` is for callers that want only the text.
"""
from .._runtime import *  # noqa: F401,F403

from .abbreviations import _map_abbreviations, _map_pronunciations
from .mathspeech import _map_math
from .numbers import _map_numbers
from .sentences import sentences
from .spans import Mapped, Rule, chain

#: A step takes one sentence, and returns None when it changes nothing.
Step = Callable[[str], Optional[Mapped]]

# "[^1]" points at a footnote, and "[^1]:" starts one.
_FOOTNOTE_RULE = Rule(
    re.compile(r"\[\^([^\]\[\s]+)\]"), lambda m: (f" footnote {m.group(1)} ",), True
)


def speech_steps(settings: "Settings") -> List[Step]:
    """Return the steps that turn one sentence into what is spoken, in order.

    Each step has its own setting, so a user can turn one off alone:

      1. Pronunciation lexicon    (use_pronunciations)
      2. Footnote markers         (always)
      3. Math                     (normalize_math)
      4. Abbreviation expansion   (expand_abbreviations)
      5. Number normalization     (normalize_numbers)

    The user's own terms come first, so no other step can change them.  Math
    comes before numbers, which would read the "$2" of "$2x$" as money.
    """
    steps: List[Step] = []
    lexicon = settings.get("pronunciations") or {}
    if settings.get("use_pronunciations", True) and lexicon:
        steps.append(lambda text: _map_pronunciations(text, lexicon))
    steps.append(_FOOTNOTE_RULE.apply)
    if settings.get("normalize_math", True):
        steps.append(_map_math)
    if settings.get("expand_abbreviations", True):
        custom = settings.get("abbrev_expansions") or {}
        steps.append(lambda text: _map_abbreviations(text, custom))
    if settings.get("normalize_numbers", True):
        steps.append(_map_numbers)
    return steps


def _preprocess_tts_text(text: str, settings: "Settings") -> str:
    """Return *text* as it is spoken, before SSML wrapping.

    The rules work on one sentence at a time, as they do in a reading, so none
    of them can reach across a sentence end.  The whitespace around a sentence
    is kept.
    """
    steps = speech_steps(settings)
    parts: List[str] = []
    done = 0
    for start, end in sentences(text):
        sentence = text[start:end].strip()
        changed = chain(sentence, steps)
        if changed is not None:
            at = text.index(sentence, start)
            parts += text[done:at], changed.text
            done = at + len(sentence)
    return "".join((*parts, text[done:]))
