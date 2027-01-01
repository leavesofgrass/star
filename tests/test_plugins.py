"""
Enforce plugin registry invariants for built-in star plugins.

Tests
-----
test_all_builtin_entry_points_registered
    Every name in PLUGIN_ENTRY_POINTS appears in the installed entry-points.

test_all_builtin_plugins_load
    Every registered built-in entry-point loads to a valid subclass.

test_singleton_identity
    PluginRegistry.get() returns the same object on repeated calls.

test_reset_creates_new_instance
    PluginRegistry.reset() causes get() to return a new object.

test_override_plugins_context_manager
    override_plugins() replaces and restores the singleton correctly.
"""
from __future__ import annotations

import pytest
from importlib.metadata import entry_points
from pathlib import Path

from star.diagnostics import PLUGIN_ENTRY_POINTS
from star.formats import Exporter, FormatHandler
from star.plugins import PluginRegistry, override_plugins
from star.tts import TTSBackend, SilentBackend


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def fresh_registry():
    """Reset the singleton before and after every test."""
    PluginRegistry.reset()
    yield
    PluginRegistry.reset()


# ── entry-point completeness ──────────────────────────────────────────────────

@pytest.mark.parametrize("group", PLUGIN_ENTRY_POINTS.keys())
def test_all_builtin_entry_points_registered(group):
    expected = set(PLUGIN_ENTRY_POINTS[group])
    installed = {ep.name for ep in entry_points(group=group)}
    missing = expected - installed
    assert not missing, (
        f"[{group}] Missing entry-points: {sorted(missing)}\n"
        "Run `pip install -e .` from the repo root to register them."
    )


# ── plugin loading ────────────────────────────────────────────────────────────

GROUP_BASE = {
    "star.backends": TTSBackend,
    "star.formats": FormatHandler,
    "star.exporters": Exporter,
}

@pytest.mark.parametrize("group,base", GROUP_BASE.items())
def test_all_builtin_plugins_load(group, base):
    for ep in entry_points(group=group):
        cls = ep.load()
        assert isinstance(cls, type), f"{ep.name}: entry-point did not return a class"
        assert issubclass(cls, base), f"{ep.name}: not a subclass of {base.__name__}"
        assert cls.name, f"{ep.name}: empty .name attribute"


# ── singleton behaviour ───────────────────────────────────────────────────────

def test_singleton_identity():
    r1 = PluginRegistry.get()
    r2 = PluginRegistry.get()
    assert r1 is r2


def test_reset_creates_new_instance():
    r1 = PluginRegistry.get()
    PluginRegistry.reset()
    r2 = PluginRegistry.get()
    assert r1 is not r2


# ── override_plugins ──────────────────────────────────────────────────────────

def test_override_backends():
    with override_plugins(backends=[SilentBackend]) as reg:
        assert reg.backends == [SilentBackend]
        assert PluginRegistry.get() is reg


def test_override_restores_on_exit():
    outer = PluginRegistry.get()
    with override_plugins(backends=[SilentBackend]):
        pass
    assert PluginRegistry.get() is outer


def test_override_restores_on_exception():
    outer = PluginRegistry.get()
    try:
        with override_plugins(backends=[SilentBackend]):
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    assert PluginRegistry.get() is outer


# ── handler_for ───────────────────────────────────────────────────────────────

class _FakeTxtHandler(FormatHandler):
    name = "fake_txt"
    @classmethod
    def extensions(cls): return frozenset({".faketxt"})
    @classmethod
    def available(cls): return True
    def load(self, path, **kwargs): return None


def test_handler_for_returns_instance():
    with override_plugins(formats=[_FakeTxtHandler]):
        reg = PluginRegistry.get()
        h = reg.handler_for(Path("example.faketxt"))
        assert isinstance(h, _FakeTxtHandler)


def test_handler_for_returns_none_for_unknown_ext():
    with override_plugins(formats=[]):
        reg = PluginRegistry.get()
        assert reg.handler_for(Path("example.zzz")) is None


# ── engines star no longer has; engines that declare nothing ─────────────────

def test_removed_engines_are_not_registered():
    """Festival, Coqui and ElevenLabs left in 0.1.34, in the project file and
    in the registry (a stale install would still name them)."""
    import tomllib

    removed = {"festival", "coqui", "elevenlabs"}
    project = tomllib.loads(
        (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]
    assert not removed & set(project["entry-points"]["star.backends"])
    assert not removed & {cls.name for cls in PluginRegistry.get().backends}


def test_engine_with_no_capability_attributes_is_timer_paced(monkeypatch):
    """A third-party engine written before emits_word_events and
    word_events_paced existed still loads, speaks, and has its highlight
    paced by the timer."""
    from types import SimpleNamespace

    from star import plugins
    from star.settings import Settings
    from star.tts import TTSManager

    spoken = []

    class PlainEngine(TTSBackend):
        name = "plain"
        priority = 100

        def available(self):
            return True

        def speak(self, text, on_word=None, on_done=None):
            spoken.append((text, on_word))

        def stop(self):
            pass

    assert not {"emits_word_events", "word_events_paced"} & set(vars(PlainEngine))
    entry = SimpleNamespace(name="plain", load=lambda: PlainEngine)
    monkeypatch.setattr(
        plugins, "entry_points",
        lambda group: [entry] if group == plugins.BACKEND_GROUP else [],
    )
    assert PluginRegistry.get().backends == [PlainEngine]

    settings = Settings()
    settings._data["tts_backend"] = "plain"
    manager = TTSManager(settings)
    assert manager.backend_name == "plain"
    timers = []
    monkeypatch.setattr(manager, "_start_timer_highlight", timers.append)
    manager.speak("One two three.", start_word_idx=0)
    assert spoken == [("One two three.", None)]  # asked for no word events
    assert timers == [0]  # the timer moves the highlight
    assert manager._expect_callbacks is False
    assert manager._paced_playback is False


def test_plugin_guide_example_gets_word_events(monkeypatch):
    """The guide names every capability attribute with its real default, and
    its word-events example does what the guide says when star runs it."""
    import re
    import threading

    from star.documents.model import _build_word_map
    from star.settings import Settings
    from star.tts import TTSManager

    guide = (
        Path(__file__).parent.parent / "docs" / "plugins-developing.md"
    ).read_text(encoding="utf-8")
    flags = [k for k, v in vars(TTSBackend).items() if isinstance(v, bool)]
    assert sorted(flags) == [
        "audio_clock", "can_pause", "emits_word_events",
        "live_rate", "silence", "word_events_paced",
    ]
    for flag in flags:
        assert f"**`{flag}`** (default `{getattr(TTSBackend, flag)}`)" in guide

    class InlineThread:
        def __init__(self, target, daemon):
            self.start = target

    section = guide.split("## TTS backends")[1].split("## Exporters")[0]
    scope = {}
    for block in re.findall(r"```python\n(.*?)```", section, re.S):
        exec(block, scope)  # the guide's own code, from this checkout
    engine = scope["MyTimedBackend"]
    engine.play_words = lambda self, text: [(0, 3), (4, 3)]

    settings = Settings()
    settings._data["tts_backend"] = "mytimed"
    with override_plugins(backends=[engine]):
        manager = TTSManager(settings)
    assert manager.backend_name == "mytimed"
    manager.set_word_map(_build_word_map("One two three.", ["One two three."]))
    monkeypatch.setattr(manager, "_start_timer_highlight", lambda idx: None)
    monkeypatch.setattr(threading, "Thread", InlineThread)
    manager.speak("One two three.")
    assert manager._last_cb_word_idx == 1  # the second word was reported
    assert manager._paced_playback is True
