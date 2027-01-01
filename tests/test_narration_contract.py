"""The narration contract: spoken text, its map, and the plan of a reading.

Pure Python: no engine, no Qt, no sound.
"""
import json
from pathlib import Path

import pytest
from hypothesis import given, settings as hypothesis_settings, strategies as st

from star.ttstext import _strip_markdown_for_tts, markdown_blocks
from star.ttstext.narration import (
    ANNOUNCEMENT,
    EXPANDED,
    HEADING as HEADING_BLOCK,
    INSERTED,
    LITERAL,
    MAX_UTTERANCE_CHARS,
    TABLE_CELL,
    TABLE_ROW,
    TEXT,
    Block,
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

VECTORS = Path(__file__).parent / "fixtures" / "narration"


def _load(name):
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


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
    assert _texts("Version 1.2 is out.") == ["Version one point two is out."]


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
    assert HEADING.to_spoken(40) == 0  # what is inserted before it is said too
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


@pytest.mark.parametrize("case", _load("highlights.json"), ids=lambda case: case["text"])
def test_words_highlight_their_source(case):
    text = case["text"]
    utterances = plan(text, 0, {}).utterances
    assert " ".join(u.text for u in utterances) == case["spoken"]
    for word, source in case["words"]:
        u = next(u for u in utterances if word in u.text)
        u.check()
        at = u.text.index(word)
        low, high = u.to_source(at, at + len(word))
        assert (word, text[low:high]) == (word, source)


@pytest.mark.parametrize(
    "case", _load("structure.json"), ids=lambda case: case["markdown"].split("\n")[0]
)
def test_structure_is_announced_and_gives_pauses(case):
    md, skip = case["markdown"], not case.get("code", False)
    text = _strip_markdown_for_tts(md, skip)
    reading = plan(text, 0, {}, markdown_blocks(text, md, skip))
    for u in reading.utterances:
        u.check()
    said = [[u.text, reading.pause_after(u, 265)] for u in reading.utterances]
    assert said == case["spoken"]


@pytest.mark.parametrize("case", _load("plain_text_471d61f.json"), ids=lambda case: case[0].split("\n")[0])
def test_plain_text_keeps_its_words_and_positions(case):
    """Saved positions rest on the plain text of star 0.1.33: only a space may
    have become a line break since, and that text still gets its blocks."""
    md = case[0]
    for old, skip in zip(case[1:], (True, False)):
        new = _strip_markdown_for_tts(md, skip)
        assert len(new) == len(old)
        assert {(a, b) for a, b in zip(old, new) if a != b} <= {(" ", "\n")}
        assert markdown_blocks(old, md, skip) == markdown_blocks(new, md, skip)
    assert markdown_blocks("Other words", md) == ()


def test_a_table_cell_speaks_for_its_own_part_of_the_row():
    md = "| a | b | c |\n|---|---|---|\n| 1 |  | 3 |"
    text = _strip_markdown_for_tts(md)
    u = plan(text, 0, {}, markdown_blocks(text, md)).utterances[1]
    assert text[slice(*u.src_range())] == "Row 1: a is 1, b is 3."
    assert u.text == "Row 1: a is 1, b is blank, c is 3."
    assert u.to_source(*_range(u.text, "b is blank")) is None
    low, high = u.to_source(*_range(u.text, "c is 3"))
    assert text[low:high] == "b is 3"


def _range(text, part):
    return text.index(part), text.index(part) + len(part)


@pytest.mark.parametrize(
    "blocks",
    [
        (Block(0, 99, HEADING_BLOCK, 1),),
        (Block(6, 10, HEADING_BLOCK, 1), Block(0, 5, HEADING_BLOCK, 1)),
        (Block(0, 6, HEADING_BLOCK, 1), Block(5, 10, HEADING_BLOCK, 1)),
        (Block(0, 5, HEADING_BLOCK, 1), Block(2, 2, TABLE_CELL, 0, "no")),
        (Block(0, 5, TABLE_ROW), Block(4, 7, TABLE_CELL, 0, "no")),
    ],
    ids=["outside", "out of order", "overlap", "cell in a heading", "cell past its row"],
)
def test_blocks_that_do_not_fit_are_all_dropped(blocks):
    text = "Title\nMore. Text"
    assert plan(text, 0, {}, blocks) == plan(text, 0, {})


def test_pause_settings():
    def pauses(**settings):
        return plan("One.\n\nTwo.", 0, settings).pauses

    assert pauses() == {4: 300}
    assert pauses(pause_paragraph_ms=500) == {4: 500}
    assert pauses(pause_paragraph_ms=9999) == {4: 3000}
    assert pauses(pause_paragraph_ms=0) == {}


# The tricky tokens of textweaver's property test.
TOKENS = [
    "Dr.", "$1,234.56", "2024-03-15", "3:45", "PM", "75%", "22nd", "3.14", "v1.2.3",
    "e.g.,", "x^2", "x_{ij}", "$\\frac{a}{b}$", "\\alpha", "**bold**", "[link](u)",
    "camelCase", "C++", "na\u00efve", "\u65e5\u672c\u8a9e", "\u2014", "PMID 31769816",
    "doi:10.1016/S0140-6736(20)30183-5", "(503) 555-0123", "ISBN 0-8044-2957-X",
    "q.o.d.", "MgSO4", "25\u00b5g", "TNF-\u03b1", "\u00d7 10^9", "10\u207b\u00b3",
    "[^1]", "\n", "\n\n",
]


@hypothesis_settings(deadline=None)
@given(
    st.lists(
        st.sampled_from(TOKENS)
        | st.from_regex("[a-zA-Z]{1,7}", fullmatch=True)
        | st.from_regex("[0-9]{1,6}", fullmatch=True),
        min_size=1, max_size=11,
    ),
    st.integers(0, 40),
)
def test_every_plan_is_sound(tokens, start):
    """Each map passes check(), its literal text is its own source, and the
    utterances follow each other inside the text."""
    text = " ".join(tokens) + "."
    done = min(start, len(text))
    for u in plan(text, start, {}).utterances:
        u.check()
        low, high = u.src_range()
        assert done <= low <= high <= len(text)
        done = high
        for span in u.spans:
            if span.kind == LITERAL:
                source = text[span.src_start:span.src_end]
                assert u.text[span.spoken_start:span.spoken_end] == source
