"""The window and the terminal app over the speech service.

A scripted engine stands in for speech, and nothing is played.  The service runs
without its thread: each command is done before the call returns.
"""
import importlib.util
import os

import pytest
from test_speech_service import FakeEngine

from star.documents import Document, _build_word_map
from star.plugins import override_plugins
from star.settings import Settings
from star.tts.manager import SpeechService

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("STAR_NO_AUTOINSTALL", "1")

DOC = "One two three four. Five six seven eight."


class SteppedService(SpeechService):
    def _send(self, command):
        command()
        self.step()

    def step(self):
        self._core.step()
        self._pass_on()


class Window:
    """The Qt window, reading DOC."""

    def __init__(self, qapp, monkeypatch):
        from test_pagination import _load_doc_sync

        from star.gui import main_window

        monkeypatch.setattr(main_window, "SpeechService", SteppedService)
        self._qapp = qapp
        self.app = main_window.StarWindow(Settings())
        self.engine = self.app.tts_manager.backend
        doc = Document(path="", title="t", markdown=DOC, plain_text=DOC)
        _load_doc_sync(self.app, qapp, doc)
        self.play = self.app._tts_play
        self.skip = self.app._qt_skip_next_sentence

    def take_news(self):
        self._qapp.processEvents()

    def highlight(self):
        """Return what is bold, and what is underlined and not bold."""
        bold = underlined = ""
        for selection in self.app.editor.extraSelections():
            text, look = selection.cursor.selectedText(), selection.format
            if look.fontWeight() >= 700 and look.textOutline().widthF() > 0:
                bold = text
            elif look.fontUnderline():
                underlined = text
        return bold, underlined

    def status(self):
        return self.app.statusBar().currentMessage()

    def close(self):
        self.app.close()


class Screen:
    """A curses window that keeps what is drawn, as (text, attributes)."""

    def __init__(self):
        self.drawn = []

    def getmaxyx(self):
        return (24, 80)

    def addstr(self, y, x, text, attr=0):
        self.drawn.append((text, attr))

    def __getattr__(self, name):
        return lambda *args: None


class Terminal:
    """The terminal app, reading DOC."""

    def __init__(self, monkeypatch):
        import curses

        from star.render import render_markdown
        from star.tui import app

        monkeypatch.setattr(app, "SpeechService", SteppedService)
        monkeypatch.setattr(app, "_setup_colors", lambda theme: {})
        monkeypatch.setattr(app.StarApp, "_welcome_path", None)
        monkeypatch.setattr(curses, "curs_set", lambda visibility: None)
        self._bold, self._underline = curses.A_BOLD, curses.A_UNDERLINE
        self._screen = Screen()
        self.app = app.StarApp(self._screen, Settings())
        self.engine = self.app.tts.backend
        self.app.rendered = render_markdown(DOC, 78)
        flat = ["".join(text for text, _ in line) for line in self.app.rendered]
        self.app.doc = Document(path="", title="t", markdown=DOC, plain_text=DOC)
        self.app.doc.word_map = _build_word_map(DOC, flat)
        self.app._build_sentence_map()
        self.play = self.app._tts_play
        self.skip = self.app._skip_next_sentence

    def take_news(self):
        self.app._take_speech_news()

    def highlight(self):
        self._screen.drawn.clear()
        self.app._draw_document(24, 80)
        bold = [text for text, attr in self._screen.drawn if attr & self._bold]
        underlined = [text for text, attr in self._screen.drawn if attr & self._underline]
        return "".join(bold), "".join(underlined)

    def status(self):
        return self.app.message

    def close(self):
        self.app.speech.close()


@pytest.fixture
def ui(request, monkeypatch):
    with override_plugins(backends=[FakeEngine]):
        made = request.param(request, monkeypatch)
        yield made
        made.close()


def _window(request, monkeypatch):
    return Window(request.getfixturevalue("qapp"), monkeypatch)


def _terminal(request, monkeypatch):
    return Terminal(monkeypatch)


both = pytest.mark.parametrize("ui", [
    pytest.param(
        _window, id="window",
        marks=[
            pytest.mark.skipif(
                not importlib.util.find_spec("PyQt6"), reason="PyQt not installed"
            ),
            pytest.mark.qt,
            pytest.mark.xdist_group("qt"),
        ],
    ),
    pytest.param(
        _terminal, id="terminal",
        marks=pytest.mark.skipif(
            not importlib.util.find_spec("_curses"), reason="curses not available"
        ),
    ),
], indirect=True)


def hear(ui, word):
    ui.engine.word(word)
    ui.app.speech.step()


@both
def test_a_reading_moves_the_highlight(ui):
    ui.play()
    for word in ("One", "two", "three"):
        hear(ui, word)
        ui.take_news()
        assert ui.highlight() == (word, "One two three four")


@both
def test_a_position_of_an_older_reading_is_ignored(ui):
    ui.play()
    hear(ui, "two")
    ui.play()  # before the interface has taken the news
    ui.take_news()
    assert ui.highlight() == ("", "")


@both
def test_paused_and_resumed_reach_the_status_line(ui):
    ui.play()
    hear(ui, "two")
    ui.app._tts_toggle()
    ui.take_news()
    assert ui.status() == "Paused"
    ui.app._tts_toggle()
    ui.take_news()
    assert ui.status() == "Resumed"


@both
def test_a_skip_starts_a_new_reading(ui):
    ui.play()
    hear(ui, "two")
    ui.take_news()
    first = ui.app._hl_session
    ui.skip()
    assert ui.app._hl_session > first
    assert ui.engine.texts[-1] == "Five six seven eight."
    hear(ui, "Five")
    ui.take_news()
    assert ui.highlight()[0] == "Five"
