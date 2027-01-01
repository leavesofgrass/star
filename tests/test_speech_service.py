"""The speech service: what it gives the engine, and what it tells the interface.

A scripted engine and a fake clock stand in for speech and time.  The tests
check the order of things, never how long they really take.  No engine runs
and nothing is played.
"""
import contextlib
import threading
import wave
from types import SimpleNamespace

import pytest

from star.plugins import override_plugins
from star.settings import Settings
from star.tts import TTSManager
from star.tts.base import TTSBackend
from star.tts.manager import SpeechService, _planner
from star.tts.manager._core import SpeechCore
from star.tts.manager._planner import Planner
from star.tts.manager._rates import PASSAGE, RateMeter
from star.tts.status import (
    FINISHED, PAUSED, RESTARTED, RESUMED, STARTED, STOPPED, Position, Status,
)
from star.ttstext import _strip_markdown_for_tts, markdown_blocks, narration
from star.ttstext.narration import (
    EXPANDED, INSERTED, LITERAL, TEXT, Plan, Span, Utterance, spoken_words,
)

DOC = "One two three four. Five six seven eight."


class FakeEngine(TTSBackend):
    """An engine that does what a test tells it to.

    ``manual``: it speaks when the test calls :meth:`word` and :meth:`done`.
    ``instant``: it is done, every word reported, before ``speak`` returns.
    ``timed``: it reports a word each half second of the fake clock.
    ``broken``: it fails before ``speak`` returns.
    """

    name = "fake"
    priority = 10
    emits_word_events = True
    word_events_paced = True
    mode = "manual"
    voices = ()
    clock = None

    def __init__(self, rate=265, volume=1.0, voice=""):
        self.voice = voice
        self.texts = []
        self.stops = 0
        self.last_error = ""
        self.script = []

    def available(self):
        return True

    def list_voices(self):
        return [{"id": v, "name": v, "lang": "en"} for v in self.voices]

    def speak(self, text, on_word=None, on_done=None):
        self.texts.append(text)
        self.on_word, self.on_done = on_word, on_done
        words = spoken_words(text)
        if self.mode == "instant":
            for a, b in words:
                on_word(a, b - a)
            on_done()
        elif self.mode == "broken":
            self.fail("no sound")
        elif self.mode == "timed":
            now = self.clock.now
            self.script = [
                (now + n / 2, lambda a=a, b=b: on_word(a, b - a))
                for n, (a, b) in enumerate(words)
            ]
            self.script.append((now + len(words) / 2, on_done))

    def stop(self):
        self.stops += 1
        self.script = []

    def word(self, word):
        self.on_word(self.texts[-1].index(word), len(word))

    def done(self):
        self.on_done()

    def fail(self, error):
        self.last_error = error
        self.on_done()


class SecondEngine(FakeEngine):
    name = "second"
    priority = 20


class WordlessEngine(FakeEngine):
    """An engine that only says when it is done."""

    name = "wordless"
    emits_word_events = False
    word_events_paced = False


class FakeClock:
    now = 100.0

    def __call__(self):
        return self.now


class Rig:
    """A core, its manager and a clock, run the way the thread runs them."""

    def __init__(self, settings):
        self.settings = Settings()
        for key, value in {"tts_backend": "auto", "tts_rate": 240, **settings}.items():
            self.settings[key] = value
        self.manager = TTSManager(self.settings)
        self.clock = FakeEngine.clock = FakeClock()
        self.news = []
        self.core = SpeechCore(
            self.manager,
            self.news.append,
            clock=self.clock,
            meter=RateMeter(start=lambda work: work()),
        )
        self.text = ""

    @property
    def engine(self):
        return self.manager.backend

    def read(self, text=DOC, start=0, reading=1, blocks=()):
        self.text = text
        self.core.read(reading, text, start, blocks, self.manager.fit_voice())
        self.advance(0)

    def say(self, *words):
        for word in words:
            self.engine.word(word)
            self.advance(0)

    def advance(self, seconds):
        end = self.clock.now + seconds
        for _ in range(100_000):
            script = getattr(self.engine, "script", ())
            due = [self.core.step()] + [at for at, _ in script[:1]]
            due = [at for at in due if at is not None and at <= end]
            if not due:
                self.clock.now = end
                return
            self.clock.now = max(self.clock.now, min(due))
            while script and script[0][0] <= self.clock.now:
                script.pop(0)[1]()
        raise AssertionError("the core asks to be called again for ever")

    def kinds(self):
        return [n.kind for n in self.news if isinstance(n, Status)]

    def messages(self):
        return [n.message for n in self.news if isinstance(n, Status) and n.message]

    def words(self):
        """The source text of each position sent, or None for inserted words."""
        return [
            n.src_range and self.text[slice(*n.src_range)]
            for n in self.news if isinstance(n, Position)
        ]


@pytest.fixture
def rig():
    """Make a rig with the engines given, in place of star's own."""
    with contextlib.ExitStack() as stack:

        def make(*engines, **settings):
            stack.enter_context(override_plugins(backends=list(engines or (FakeEngine,))))
            return Rig(settings)

        yield make


def _plan_as(monkeypatch, *utterances, pauses=None):
    """Have every reading planned as *utterances*."""
    plan = Plan(tuple(utterances), pauses or {})
    monkeypatch.setattr(_planner.narration, "plan", lambda *args: plan)


# Reading ---------------------------------------------------------------------


def test_an_instant_engine_reads_every_utterance_in_order(rig):
    r = rig(mode_engine("instant"))
    r.read()
    assert r.engine.texts == ["One two three four.", "Five six seven eight."]
    assert r.words() == "One two three four Five six seven eight".split()
    assert r.kinds() == [STARTED, FINISHED]


def test_a_timed_engine_moves_the_highlight_word_by_word(rig):
    r = rig(mode_engine("timed"))
    r.read()
    r.advance(1.2)
    assert r.words() == ["One", "two", "three"]
    r.advance(10)
    assert r.words() == "One two three four Five six seven eight".split()
    assert r.kinds() == [STARTED, FINISHED]


def mode_engine(mode):
    return type("ModeEngine", (FakeEngine,), {"mode": mode})


def test_a_reading_starts_at_its_source_position(rig):
    r = rig()
    r.read(start=DOC.index("three"))
    assert r.engine.texts == ["three four."]
    r.say("three")
    assert r.words() == ["three"]


def test_a_repeated_event_sends_one_position(rig):
    r = rig()
    r.read()
    r.say("One", "One", "two", "two")
    assert r.words() == ["One", "two"]


def test_old_events_are_stale_after_a_new_read(rig):
    r = rig()
    r.read()
    old_word, old_done = r.engine.on_word, r.engine.on_done
    r.read("Alpha beta.", reading=2)
    r.news.clear()
    old_word(0, 3)
    old_done()
    r.advance(0)
    assert r.news == []
    r.say("Alpha")
    assert [n.reading_generation for n in r.news] == [2, 2]
    assert r.words() == ["Alpha"]


def test_a_silent_engine_still_moves_the_highlight(rig):
    r = rig(tts_backend="silent", tts_rate=60)  # one word a second
    r.read("One two. Three.")
    assert r.words() == ["One"]
    r.advance(1.5)
    assert r.words() == ["One", "two"]
    r.advance(2)
    assert r.words() == ["One", "two", "Three"]
    assert r.kinds() == [STARTED, FINISHED]


# Stop, pause, resume -----------------------------------------------------------


def test_stop_while_the_engine_starts_and_it_never_started(rig):
    r = rig()
    r.read()
    r.core.stop()
    r.advance(5)
    assert r.kinds() == [STOPPED]
    assert r.engine.stops == 1


def test_a_reading_cancelled_at_once_never_reaches_the_engine(rig):
    r = rig()
    r.core.read(1, DOC, 0)
    r.core.stop()
    r.advance(5)
    assert r.engine.texts == []
    assert r.kinds() == [STOPPED]


def test_resume_repeats_the_word_being_heard(rig):
    r = rig()
    r.read()
    r.say("One", "two")
    r.core.pause()
    r.advance(60)
    assert r.kinds() == [STARTED, PAUSED]
    r.core.resume()
    r.advance(0)
    assert r.engine.texts == ["One two three four.", "two three four."]
    assert r.kinds() == [STARTED, PAUSED, RESUMED]
    r.say("two", "three")
    assert r.words() == ["One", "two", "two", "three"]


def test_a_pause_before_the_first_word_resumes_at_the_start(rig):
    r = rig()
    r.read()
    r.core.pause()
    r.core.resume()
    r.advance(0)
    assert r.engine.texts == ["One two three four."] * 2


def test_a_timer_alone_steps_back_one_word(rig):
    """Nothing confirms its word, so the one before it may be the one heard."""
    r = rig(WordlessEngine)  # a word each quarter second
    r.read()
    r.advance(0.6)
    assert r.words() == ["One", "two", "three"]
    r.core.pause()
    r.core.resume()
    r.advance(0)
    assert r.engine.texts[-1] == "two three four."


def test_resume_at_a_moved_cursor(rig):
    r = rig()
    r.read()
    r.say("One", "two", "three")
    r.core.pause()
    r.core.resume_at(DOC.index("two"))  # back, in the same sentence
    r.advance(0)
    assert r.engine.texts[-1] == "two three four."
    r.core.pause()
    r.core.resume_at(DOC.index("seven"))  # on, in the next one
    r.advance(0)
    assert r.engine.texts[-1] == "seven eight."
    assert r.kinds() == [STARTED, PAUSED, RESUMED, PAUSED, RESUMED]


def test_resume_at_a_cursor_outside_goes_on_from_the_pause(rig):
    r = rig()
    r.read(start=DOC.index("Five"))
    r.say("Five", "six")
    for outside in (0, len(DOC) + 5):
        r.core.pause()
        r.core.resume_at(outside)
        r.advance(0)
        assert r.engine.texts[-1] == "six seven eight."
        r.say("six")


HEADING = Utterance(0, 0, "heading level 2, Intro here.", TEXT, (
    Span(0, 17, 3, 3, INSERTED), Span(17, 28, 3, 14, LITERAL),
))
DOCTOR = Utterance(0, 0, "Doctor No left.", TEXT, (
    Span(0, 6, 0, 3, EXPANDED), Span(6, 15, 3, 12, LITERAL),
))


def test_a_pause_inside_inserted_words_repeats_all_of_them(rig, monkeypatch):
    _plan_as(monkeypatch, HEADING)
    r = rig()
    r.read("## Intro here.")
    r.say("heading", "level")
    assert r.words() == [None]  # one position says there is no place to show
    r.core.pause()
    r.core.resume()
    r.advance(0)
    assert r.engine.texts[-1] == HEADING.text


def test_a_cursor_on_a_heading_speaks_its_inserted_words(rig, monkeypatch):
    _plan_as(monkeypatch, HEADING)
    r = rig()
    r.read("## Intro here.")
    r.say("heading", "Intro")
    r.core.pause()
    r.core.resume_at(3)
    r.advance(0)
    assert r.engine.texts[-1] == HEADING.text


def test_a_cursor_inside_an_expansion_speaks_all_of_it(rig, monkeypatch):
    _plan_as(monkeypatch, DOCTOR)
    r = rig()
    r.read("Dr. No left.")
    r.say("Doctor", "No")
    assert r.words() == ["Dr.", "No"]
    r.core.pause()
    r.core.resume_at(1)
    r.advance(0)
    assert r.engine.texts[-1] == DOCTOR.text


# Pauses between utterances ---------------------------------------------------


def _with_a_gap(rig, monkeypatch):
    """A reading in the 400 ms pause after its first utterance."""
    first, second = narration.plan(DOC, 0, Settings()).utterances
    _plan_as(monkeypatch, first, second, pauses={first.src_range()[1]: 400})
    r = rig()
    r.read()
    r.say("One", "two", "three", "four")
    r.engine.done()
    r.advance(0.3)
    assert len(r.engine.texts) == 1
    return r


def test_the_next_utterance_waits_for_the_pause(rig, monkeypatch):
    r = _with_a_gap(rig, monkeypatch)
    r.advance(0.2)
    assert r.engine.texts[1:] == ["Five six seven eight."]


def test_pause_holds_a_pause_and_stop_ends_it(rig, monkeypatch):
    r = _with_a_gap(rig, monkeypatch)
    r.core.pause()
    r.advance(60)
    r.core.resume()
    r.advance(0.05)
    assert len(r.engine.texts) == 1  # the rest of the pause is still to come
    r.core.stop()
    r.advance(60)
    assert len(r.engine.texts) == 1
    assert r.kinds() == [STARTED, PAUSED, RESUMED, STOPPED]


def test_a_new_read_cuts_a_pause(rig, monkeypatch):
    r = _with_a_gap(rig, monkeypatch)
    r.read(reading=2)
    assert len(r.engine.texts) == 2


# Rate -------------------------------------------------------------------------


def _new_rate(r, wpm):
    r.manager.set_rate(wpm)
    r.core.set_rate(wpm)
    r.advance(0)


def test_a_new_rate_restarts_an_engine_that_reports_words(rig):
    r = rig()
    r.read()
    r.say("One", "two")
    _new_rate(r, 480)
    assert r.engine.texts[-1] == "two three four."
    assert r.kinds() == [STARTED, RESTARTED]
    assert r.messages() == []


def test_a_new_rate_waits_for_the_next_sentence_of_any_other(rig):
    r = rig(WordlessEngine)
    r.read()
    _new_rate(r, 480)
    r.advance(0.3)
    assert r.engine.texts == ["One two three four."]
    assert r.words() == ["One", "two"]  # still a quarter second a word
    r.engine.done()
    r.advance(0.3)
    assert r.words()[2:] == ["Five", "six", "seven"]  # now an eighth


class RenderingEngine(WordlessEngine):
    """Set to any rate, it reads 120 words per minute, and can prove it."""

    renders = 0
    fails = False

    def export_to_wav(self, text, wav_path):
        type(self).renders += 1
        if self.fails:
            raise RuntimeError("no file")
        frames = int(8000 * len(spoken_words(text)) * 60 / 120)
        with wave.open(wav_path, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(bytes(8000) + bytes((0, 64)) * frames + bytes(8000))


def test_the_timer_follows_the_measured_rate(rig, monkeypatch):
    monkeypatch.setattr(RenderingEngine, "renders", 0)
    r = rig(RenderingEngine)  # set to 240, so a quarter second a word
    r.read()
    r.advance(1.1)
    assert r.words() == ["One", "two", "three"]
    r.engine.done()
    r.advance(1.1)
    assert r.words()[3:] == ["Five", "six", "seven"]
    assert RenderingEngine.renders == 1
    assert r.engine.texts == ["One two three four.", "Five six seven eight."]
    assert PASSAGE not in r.engine.texts


def test_a_failed_measurement_leaves_the_set_rate(rig, monkeypatch):
    monkeypatch.setattr(RenderingEngine, "renders", 0)
    monkeypatch.setattr(RenderingEngine, "fails", True)
    r = rig(RenderingEngine)
    r.read()
    r.advance(0.6)
    assert r.words() == ["One", "two", "three"]
    r.engine.done()
    r.advance(0)
    assert RenderingEngine.renders == 1  # it is not tried again


# Failures -----------------------------------------------------------------------


def test_a_crash_goes_on_from_the_last_word(rig):
    r = rig()
    r.read()
    r.say("One", "two")
    r.engine.fail("it broke")
    r.advance(0)
    assert r.engine.texts == ["One two three four.", "two three four."]
    assert r.kinds() == [STARTED, RESTARTED]
    assert r.messages() == ["Speech restarted, fake failed"]


def test_the_watchdog_waits_twelve_seconds(rig):
    r = rig()
    r.read()
    r.say("One", "two")
    r.advance(11.9)
    assert len(r.engine.texts) == 1
    r.advance(0.2)
    assert r.engine.texts == ["One two three four.", "two three four."]
    assert r.kinds() == [STARTED, RESTARTED]
    assert r.messages() == ["Speech restarted, fake went quiet"]


def test_an_engine_without_word_events_may_be_long_at_a_sentence(rig):
    r = rig(WordlessEngine, tts_rate=60)
    r.read("A sentence of plain words that takes a slow voice a good while to read.")
    r.advance(15)
    assert len(r.engine.texts) == 1
    assert r.kinds() == [STARTED]


def test_a_second_stall_on_a_word_moves_to_the_next_engine(rig):
    r = rig(FakeEngine, SecondEngine)
    r.read()
    r.say("One", "two")
    first = r.engine
    r.advance(12.1)
    r.say("two")  # only the repeated word: no progress
    r.advance(12.1)
    assert first.texts == ["One two three four.", "two three four."]
    assert r.manager.backend_name == "second"
    message = "fake failed, using second"
    assert r.engine.texts == [message]  # the new engine says so first
    r.engine.done()
    r.advance(0)
    assert r.engine.texts == [message, "two three four."]
    assert r.messages()[-1] == message


def test_three_restarts_of_a_sentence_then_the_next_engine(rig):
    r = rig(mode_engine("broken"), SecondEngine)
    broken = r.engine
    r.read()
    assert broken.texts == ["One two three four."] * 4
    assert r.engine.texts == ["fake failed, using second"]
    # Three restarts at once, and one message about them.
    assert r.messages() == ["Speech restarted, fake failed", "fake failed, using second"]
    r.engine.done()
    r.advance(0)
    assert r.kinds() == [RESTARTED] * 4 + [STARTED]


def test_restarts_are_counted_for_each_sentence(rig):
    r = rig(FakeEngine, SecondEngine)
    r.read("One two three. " * 5)
    for _ in range(5):
        r.say("One", "two")
        r.engine.fail("it broke")
        r.advance(0)
        r.say("two", "three")
        r.engine.done()
        r.advance(0)
    assert r.manager.backend_name == "fake"
    assert r.kinds() == [STARTED] + [RESTARTED] * 5 + [FINISHED]


def test_with_no_engine_left_the_reading_stops_and_says_so(rig):
    r = rig(mode_engine("broken"))
    r.read()
    assert r.kinds()[-1] == STOPPED
    assert r.messages()[-1] == "Speech stopped, fake failed"
    assert all(len(message) <= 40 for message in r.messages())


def test_a_saved_voice_the_engine_lacks_gives_its_default(rig, monkeypatch):
    monkeypatch.setattr(FakeEngine, "voices", ("anna",))
    r = rig(tts_voice="bob")
    r.read()
    r.say("One")
    assert r.engine.voice == ""
    assert r.messages() == ["Saved voice missing, using the default"]
    assert r.settings["tts_voice"] == "bob"
    r.read(reading=2)
    r.say("One")
    assert len(r.messages()) == 1  # said once

    monkeypatch.setattr(FakeEngine, "voices", ("Bob",))
    r = rig(tts_voice="bob")
    r.read()
    assert r.engine.voice == "bob"


def test_the_next_engine_gets_no_voice_it_lacks(rig, monkeypatch):
    monkeypatch.setattr(FakeEngine, "voices", ("bob",))
    monkeypatch.setattr(SecondEngine, "voices", ("anna",))
    r = rig(mode_engine("broken"), SecondEngine, tts_voice="bob")
    assert r.engine.voice == "bob"
    r.read()
    assert r.manager.backend_name == "second"
    assert r.engine.voice == ""
    said = len(r.messages())
    r.read(reading=2)
    r.say("One")
    assert len(r.messages()) == said  # the change of engine said enough


# Short texts ---------------------------------------------------------------------


def test_say_ends_the_reading_and_the_last_text_is_heard(rig):
    r = rig()
    r.read()
    r.say("One")
    r.news.clear()
    r.core.say(2, "a text that is replaced")
    r.core.say(3, "Line 7. Hello.")
    r.advance(0)
    r.say("Hello")
    assert r.engine.texts == ["One two three four.", "Line 7. Hello."]
    assert r.words() == []  # no highlight
    r.engine.done()
    r.advance(0)
    assert [(n.kind, n.reading_generation) for n in r.news] == [
        (STOPPED, 1), (STOPPED, 2), (STARTED, 3), (FINISHED, 3),
    ]
    r.core.say(4, "Goodbye")
    r.read(reading=5)
    assert r.engine.texts[2:] == ["One two three four."]


def test_a_short_text_outlives_a_change_of_engine(rig):
    r = rig(mode_engine("broken"), SecondEngine)
    r.core.say(1, "Hello")
    r.advance(0)
    r.engine.done()
    r.advance(0)
    assert r.engine.texts == ["fake failed, using second", "Hello"]


# Planning ------------------------------------------------------------------------


def test_a_long_text_is_planned_in_parts_that_join(monkeypatch):
    text = "".join(f"Sentence {n} has a few words. " + "\n" * (n % 9 == 0) for n in range(600))
    planner = Planner(text, 0, Settings())
    parts = []
    while found := planner.more():
        parts.append([utterance.src_range() for utterance, _plan in found])
    whole = [u.src_range() for u in narration.plan(text, 0, Settings()).utterances]
    assert len(parts) > 2
    assert sum(parts, []) == whole


def test_each_part_is_planned_with_the_blocks_that_end_in_it(monkeypatch):
    calls = []
    real = narration.plan

    def plan(text, start, settings, *rest):
        calls.append((text, *rest))
        return real(text, start, settings)

    monkeypatch.setattr(_planner.narration, "plan", plan)
    text = "A heading\n\n" + "A few words here. " * 300 + "\n\nAnother heading\n\nThe end."
    second = text.index("Another")
    blocks = (
        SimpleNamespace(start=0, end=9),
        SimpleNamespace(start=second, end=second + 15),
    )
    planner = Planner(text, 0, Settings(), blocks)
    while planner.more():
        pass
    first_part, *_, last_part = calls
    assert len(first_part[0]) <= second and list(first_part[1]) == [blocks[0]]
    assert last_part[0] == text and list(last_part[1]) == list(blocks)


def test_plan_gets_three_arguments_when_there_are_no_blocks(monkeypatch):
    plans = []
    real = narration.plan
    monkeypatch.setattr(
        _planner.narration, "plan", lambda *args: plans.append(args) or real(*args)
    )
    Planner(DOC, 0, Settings()).more()
    Planner(DOC, 0, Settings(), [SimpleNamespace(start=0, end=len(DOC) + 1)]).more()
    assert [len(args) for args in plans] == [3, 3]


def test_the_headings_of_every_part_are_announced(rig):
    md = "# First\n\n" + "A few words here. " * 300 + "\n\n## Second\n\nThe end."
    text = _strip_markdown_for_tts(md)
    assert text.index("Second") > _planner.PART_CHARS
    r = rig(mode_engine("instant"))
    r.read(text, blocks=markdown_blocks(text, md))
    r.advance(10)  # past the pauses
    assert [t for t in r.engine.texts if "heading" in t] == [
        "heading level 1, First", "heading level 2, Second",
    ]
    assert r.kinds() == [STARTED, FINISHED]


# The thread --------------------------------------------------------------------


def test_the_thread_reads_reports_and_ends(rig):
    r = rig(mode_engine("instant"))
    news, finished = [], threading.Event()

    def on_news():
        news.extend(service.news())
        if any(isinstance(n, Status) and n.kind == FINISHED for n in news):
            finished.set()

    service = SpeechService(r.manager, on_news=on_news)
    for reading in (1, 2):
        finished.clear()
        news.clear()
        assert service.read(DOC) == reading
        assert finished.wait(30)
        assert {n.reading_generation for n in news} == {reading}
        assert [n.kind for n in news if isinstance(n, Status)] == [STARTED, FINISHED]
        assert sum(isinstance(n, Position) for n in news) == 8
    service.close()
    assert not service._thread.is_alive()
