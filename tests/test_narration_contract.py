"""The narration contract: spoken text, its map, and the plan of a reading.

Pure Python: no engine, no Qt, no sound.
"""
import pytest

from star.ttstext.narration import (
    ANNOUNCEMENT,
    EXPANDED,
    INSERTED,
    LITERAL,
    MAX_UTTERANCE_CHARS,
    TEXT,
    NarrationError,
    Plan,
    Span,
    Utterance,
    announcement,
    plan,
    scale_pause,
    spoken_words,
)

SENTENCES = "The crow sat. Did it speak? It did!\nA new line, with no mark"
# The last letter of the word is e acute; the emoji is above U+FFFF.
ACCENT_AND_EMOJI = "Caf\u00e9 \U0001F600"
LONG_SENTENCE = ("crow " * 180)[:899] + "."
NO_SPACE = "x" * 900

DOCTOR = Utterance(
    0, 0, "Doctor Smith", TEXT,
    (Span(0, 6, 0, 3, EXPANDED), Span(6, 12, 3, 9, LITERAL)),
)
HEADING_TEXT = "heading level 2, "
HEADING = Utterance(
    0, 0, HEADING_TEXT + "Crows", TEXT,
    (Span(0, 17, 40, 40, INSERTED), Span(17, 22, 40, 45, LITERAL)),
)


def _texts(text, start=0):
    return [u.text for u in plan(text, start, {}).utterances]


@pytest.mark.parametrize(
    "text",
    [SENTENCES, LONG_SENTENCE, NO_SPACE, ACCENT_AND_EMOJI],
    ids=["sentences", "900-character sentence", "no whitespace", "accent and emoji"],
)
def test_plan_gives_sound_utterances(text):
    """Every utterance passes check(), is its own source slice, and is at most
    400 characters; together they hold every character but the whitespace."""
    utterances = plan(text, 0, {}).utterances
    assert [u.chunk for u in utterances] == list(range(len(utterances)))
    for u in utterances:
        u.check()
        a, b = u.src_range()
        assert u.text == text[a:b] == u.text.strip()
        assert len(u.text) <= MAX_UTTERANCE_CHARS
    assert "".join("".join(u.text.split()) for u in utterances) == "".join(text.split())


def test_plan_ends_a_sentence_at_a_mark_or_a_line_break():
    assert _texts(SENTENCES) == [
        "The crow sat.", "Did it speak?", "It did!", "A new line, with no mark",
    ]
    assert _texts("Version 1.2 is out.") == ["Version 1.2 is out."]


def test_plan_splits_a_long_sentence_between_words():
    assert len(LONG_SENTENCE) == 900
    for text in _texts(LONG_SENTENCE):
        assert set(text.rstrip(".").split()) == {"crow"}


def test_plan_starts_where_it_is_told():
    text = "One two. Three."
    first = plan(text, 4, {}).utterances[0]
    assert first.text == "two."
    assert first.src_range() == (4, 8)
    assert _texts(text, len(text)) == []


@pytest.mark.parametrize("text", ["", "   ", " \n\t\n "])
def test_plan_of_whitespace_is_empty(text):
    assert plan(text, 0, {}) == Plan((), {})


def test_expanded_and_literal_map():
    DOCTOR.check()
    assert DOCTOR.src_range() == (0, 9)
    assert DOCTOR.to_source(2, 3) == (0, 3)
    assert DOCTOR.to_source(7, 9) == (4, 6)
    assert DOCTOR.to_source(0, 12) == (0, 9)
    assert DOCTOR.to_source(7, 7) == (4, 5)  # at least one character
    assert DOCTOR.snap(3) == 0
    assert DOCTOR.snap(8) == 8
    assert DOCTOR.resume_source(3) == 0
    assert DOCTOR.resume_source(8) == 5
    assert DOCTOR.resume_source(12) == 9


def test_to_spoken():
    assert DOCTOR.to_spoken(2) == 0  # inside the expansion: its start
    assert DOCTOR.to_spoken(5) == 8
    assert DOCTOR.to_spoken(9) == 12
    assert HEADING.to_spoken(0) == 0
    assert HEADING.to_spoken(42) == 19


def test_trim():
    rest = DOCTOR.trim(8)
    assert rest.text == "mith"
    assert rest.spans == (Span(0, 4, 5, 9, LITERAL),)
    assert DOCTOR.trim(3) == DOCTOR  # the whole expansion repeats
    assert HEADING.trim(5) == HEADING
    assert DOCTOR.trim(12).text == ""


def test_trim_of_a_broken_map_has_no_spans():
    broken = Utterance(0, 0, "Smith", TEXT, (Span(0, 4, 0, 4, LITERAL),))
    assert broken.trim(1) == Utterance(0, 0, "mith", TEXT, ())


def test_inserted_text_has_no_source():
    HEADING.check()
    assert HEADING.to_source(0, 7) is None
    assert HEADING.resume_source(5) == 40
    assert HEADING.to_source(0, 22) == (40, 45)


@pytest.mark.parametrize(
    "kind, text, spans, rule",
    [
        (TEXT, "abcd", (Span(0, 1, 0, 1, LITERAL), Span(2, 4, 2, 4, LITERAL)),
         "tile the text"),
        (TEXT, "abcd", (Span(0, 2, 5, 7, LITERAL), Span(2, 4, 0, 2, LITERAL)),
         "backwards or overlap"),
        (TEXT, "abcd", (Span(0, 4, 0, 3, LITERAL),), "as long in the source"),
        (ANNOUNCEMENT, "abcd", (Span(0, 4, 0, 4, LITERAL),), "has no spans"),
    ],
    ids=["gap", "backwards source", "unequal literal", "announcement with spans"],
)
def test_check_names_the_broken_rule(kind, text, spans, rule):
    with pytest.raises(NarrationError, match=rule):
        Utterance(0, 0, text, kind, spans).check()


def test_announcement_and_stamp():
    said = announcement("Speech restarted")
    said.check()
    assert said.src_range() is None
    assert said.to_source(0, 6) is None
    assert said.stamped(3, 7) == Utterance(3, 7, "Speech restarted", ANNOUNCEMENT, ())


def test_spoken_words():
    text = '"Hello," she said - at 3:45.'
    words = [text[a:b] for a, b in spoken_words(text)]
    assert words == ["Hello", "she", "said", "at", "3:45"]
    assert DOCTOR.words() == ((0, 6), (7, 12))


def test_scale_pause():
    assert scale_pause(400, 265) == 400
    assert scale_pause(400, 100) == 400
    assert scale_pause(400, 530) == 200
    assert scale_pause(400, 2000) == 100


def test_pause_after_an_utterance():
    reading = Plan((DOCTOR,), {9: 400})
    assert reading.pause_after(DOCTOR, 530) == 200
    assert reading.pause_after(HEADING, 530) == 0
    assert reading.pause_after(announcement("Paused"), 530) == 0
