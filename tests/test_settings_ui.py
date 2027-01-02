"""What the window and the terminal app say about the settings files.

Both are built over the scripted engine of tests/test_speech_frontends.py, so
nothing is played and nothing is shown.
"""
import pytest
import test_speech_frontends as frontends

from star import settingsfile

ui = frontends.ui  # the fixture: the window or the terminal app


def _hear_of_it(ui):
    """Let what another thread left for the interface arrive."""
    if hasattr(ui.app, "_poll_bg_queue"):
        ui.app._poll_bg_queue()
    else:
        ui.take_news()


@frontends.both
@pytest.mark.parametrize(
    "key, value, file",
    [("tts_rate", 300, "settings.toml"), ("last_path", "/a.md", "reading_data.json")],
)
def test_a_save_that_fails_is_said_once(ui, monkeypatch, key, value, file):
    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    settings = ui.app.settings
    with monkeypatch.context() as patch:
        patch.setattr(settingsfile.os, "replace", refuse)
        settings.set(key, value)
        _hear_of_it(ui)
        assert ui.status() == f"Could not save {file}."
        said = []
        settings.on_save_failed = said.append
        settings.set(key, value * 2)
        assert said == []
    settings.save()


@frontends.both
def test_the_settings_path_names_the_new_file(ui):
    assert ui.app.settings.path.name == "settings.toml"
    if hasattr(ui.app, "_poll_bg_queue"):
        ui.app.execute_command("settings")
        assert ui.status().startswith("Settings: ")
        assert ui.status().endswith("settings.toml")
