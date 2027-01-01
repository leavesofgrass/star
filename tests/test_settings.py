"""Tests for the persistent settings store (star/settings.py).

Focus: atomicity of ``Settings.save()`` (temp-file + os.replace, no scratch file
left behind, never a corrupt/partial settings.json, never raising) and loading a
pre-existing settings file (including nested-dict merge with defaults).
"""
from __future__ import annotations

import json

import pytest

import star.settings as settings_mod
from star.settings import DEFAULTS, SETTINGS_VERSION, Settings


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    """Redirect SETTINGS_FILE to a throwaway path so save()/load() are sandboxed.

    (conftest.py already does this autouse for the whole suite, but binding the
    path here lets each test assert directly against the file it controls.)"""
    path = tmp_path / "cfg" / "settings.json"
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", path)
    return path


def test_save_writes_valid_json(settings_file):
    s = Settings()
    s.set("theme", "contrast")
    assert settings_file.is_file()
    data = json.loads(settings_file.read_text(encoding="utf-8"))
    assert data["theme"] == "contrast"


def test_save_leaves_no_temp_file_behind(settings_file):
    s = Settings()
    s.save()
    # Only settings.json should exist in the config dir — no *.tmp scratch file.
    leftovers = [p.name for p in settings_file.parent.iterdir() if p.name != "settings.json"]
    assert leftovers == []


def test_save_is_atomic_never_truncates_existing(settings_file):
    """A second save fully replaces the file: it is always complete, parseable
    JSON — never a half-written middle from a torn write."""
    s = Settings()
    s.set("gui_width", 111)
    first = settings_file.read_text(encoding="utf-8")
    json.loads(first)  # parseable

    s.set("gui_width", 222)
    second = settings_file.read_text(encoding="utf-8")
    data = json.loads(second)  # still parseable after the replace
    assert data["gui_width"] == 222
    # No temp artifact from the second (or first) write.
    leftovers = [p.name for p in settings_file.parent.iterdir() if p.name != "settings.json"]
    assert leftovers == []


def test_save_never_raises_on_unwritable_target(tmp_path, monkeypatch, caplog):
    """If the destination cannot be written, save() logs and degrades to a no-op
    rather than raising — and leaves no temp file behind."""
    # Make the parent path a *file*, so mkdir(parents=True) fails inside save().
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    target = blocker / "sub" / "settings.json"
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", target)

    s = Settings.__new__(Settings)  # avoid _load touching the bad path
    s._data = dict(DEFAULTS)
    # Must not raise.
    s.save()
    assert not target.exists()


def test_load_reads_preexisting_file(settings_file):
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(
        json.dumps({"theme": "solarized", "tts_rate": 300, "gui_width": 1234}),
        encoding="utf-8",
    )
    s = Settings()
    assert s.get("theme") == "solarized"
    assert s.get("tts_rate") == 300
    assert s.get("gui_width") == 1234
    # Unspecified keys fall back to defaults.
    assert s.get("tts_volume") == DEFAULTS["tts_volume"]


def test_load_merges_nested_dict_with_defaults(settings_file):
    """A pre-existing file that only overrides one nested-dict key keeps the
    other default nested keys (the merge behaviour save/load relies on)."""
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(
        json.dumps({"speed_presets": {"skim": 999}}),
        encoding="utf-8",
    )
    s = Settings()
    presets = s.get("speed_presets")
    assert presets["skim"] == 999            # override applied
    assert presets["normal"] == DEFAULTS["speed_presets"]["normal"]  # default kept


def test_load_missing_file_uses_defaults(settings_file):
    assert not settings_file.exists()
    s = Settings()
    assert s.get("theme") == DEFAULTS["theme"]


def test_load_corrupt_file_falls_back_to_defaults(settings_file, caplog):
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text("{ this is not valid json ", encoding="utf-8")
    s = Settings()  # must not raise
    assert s.get("theme") == DEFAULTS["theme"]


def test_save_load_round_trip(settings_file):
    s = Settings()
    s.set("tts_rate", 275)
    s.set("recent_files", ["/a.md", "/b.pdf"])
    # A fresh Settings re-reads what the first one persisted.
    s2 = Settings()
    assert s2.get("tts_rate") == 275
    assert s2.get("recent_files") == ["/a.md", "/b.pdf"]


def test_corrupt_settings_backed_up_and_reported(monkeypatch, tmp_path):
    """A corrupt settings.json resets to defaults but preserves the evidence:
    a timestamped .bak copy is written and load_error tells the UIs to say so
    (previously the next save() silently overwrote the corrupt file)."""
    import star.settings as settings_mod
    from star.settings import DEFAULTS, Settings

    corrupt = tmp_path / "settings.json"
    corrupt.write_text("{ this is not json", encoding="utf-8")
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", corrupt)

    s = Settings()
    assert s.get("tts_rate") == DEFAULTS["tts_rate"]  # defaults loaded
    assert s.load_error, "load_error must be set for a corrupt file"
    assert "reset" in s.load_error.lower()
    baks = list(tmp_path.glob("settings.json.corrupt-*.bak"))
    assert baks, "corrupt file must be backed up before any overwrite"
    assert baks[0].read_text(encoding="utf-8") == "{ this is not json"


def test_clean_settings_have_no_load_error(monkeypatch, tmp_path):
    import star.settings as settings_mod
    from star.settings import Settings

    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", tmp_path / "settings.json")
    assert Settings().load_error == ""  # first launch: no file, no error


def test_every_default_key_documented():
    """Every top-level DEFAULTS key must have a `key` row in
    docs/configuration.md — the 0.1.21 completeness sweep established the
    invariant; this makes it self-enforcing instead of re-audited by hand."""
    import re
    from pathlib import Path

    from star.settings import DEFAULTS

    doc = Path(__file__).resolve().parent.parent / "docs" / "configuration.md"
    text = doc.read_text(encoding="utf-8")
    documented = set(re.findall(r"`([A-Za-z0-9_]+)`", text))
    missing = sorted(k for k in DEFAULTS if k not in documented)
    assert not missing, f"settings keys missing from docs/configuration.md: {missing}"


def test_eloquence_license_ack_survives_a_restart(settings_file):
    """The OpenEVV consent is recorded once; a new Settings (the next launch)
    must still see it, or the consent dialog returns every session.  _load()
    keeps only DEFAULTS keys, so the key has to be seeded there."""
    from star.tts.eloquence import license_acknowledged

    assert DEFAULTS["eloquence_license_ack"] is False
    first = Settings()
    assert license_acknowledged(first) is False
    first.set("eloquence_license_ack", True)

    restarted = Settings()
    assert restarted.get("eloquence_license_ack") is True
    assert license_acknowledged(restarted) is True


# ── The settings version and its migration steps (0.1.34) ────────────────────


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _on_disk(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def step_runs(monkeypatch):
    """Record every migration step that runs, in order; the steps still work."""
    runs = []

    def recording(number, step):
        def run(data):
            runs.append(number)
            return step(data)

        return number, run

    monkeypatch.setattr(
        settings_mod,
        "_MIGRATIONS",
        tuple(recording(n, step) for n, step in settings_mod._MIGRATIONS),
    )
    return runs


@pytest.fixture
def saves(monkeypatch):
    """Count the saves; each one still writes the file."""
    calls = []
    real_save = Settings.save

    def save(self):
        calls.append(1)
        real_save(self)

    monkeypatch.setattr(Settings, "save", save)
    return calls


def _all_steps():
    return [number for number, _step in settings_mod._MIGRATIONS]


def test_migration_steps_are_numbered_from_one_and_end_at_the_newest_version():
    assert _all_steps() == list(range(1, SETTINGS_VERSION + 1))
    assert DEFAULTS["settings_version"] == SETTINGS_VERSION


def test_fresh_profile_runs_no_step_and_saves_the_newest_version(
    settings_file, step_runs, saves
):
    s = Settings()
    assert step_runs == []
    assert saves == [] and not settings_file.exists()  # loading writes nothing
    assert s.get("settings_version") == SETTINGS_VERSION
    s.save()
    assert _on_disk(settings_file)["settings_version"] == SETTINGS_VERSION


def test_file_without_a_version_runs_every_step_once(settings_file, step_runs, saves):
    _write(settings_file, {"qt_font_family": "Georgia", "tts_rate": 300})
    s = Settings()
    assert step_runs == _all_steps()
    assert s.get("qt_font_family") == DEFAULTS["qt_font_family"]
    # Saved once, at load: the upgraded file is on disk before anything is set.
    assert saves == [1]
    disk = _on_disk(settings_file)
    assert disk["settings_version"] == SETTINGS_VERSION
    assert disk["qt_font_family"] == DEFAULTS["qt_font_family"]
    assert disk["tts_rate"] == 300  # a value no step names is untouched

    Settings()  # the next start
    assert step_runs == _all_steps()
    assert saves == [1]


def test_file_at_the_newest_version_keeps_a_value_a_step_would_change(
    settings_file, step_runs, saves
):
    """Georgia chosen on purpose, after the upgrade, stays chosen."""
    _write(
        settings_file,
        {"settings_version": SETTINGS_VERSION, "qt_font_family": "Georgia"},
    )
    before = settings_file.read_bytes()
    s = Settings()
    assert s.get("qt_font_family") == "Georgia"
    assert step_runs == [] and saves == []
    assert settings_file.read_bytes() == before


def test_file_from_a_newer_star_runs_nothing_and_keeps_its_number(
    settings_file, step_runs, saves
):
    newer = SETTINGS_VERSION + 5
    _write(settings_file, {"settings_version": newer, "qt_font_family": "Georgia"})
    s = Settings()
    assert step_runs == [] and saves == []
    assert s.get("settings_version") == newer
    assert s.get("qt_font_family") == "Georgia"
    s.set("tts_rate", 300)
    assert _on_disk(settings_file)["settings_version"] == newer


@pytest.mark.parametrize("version", ["1", 99.0, None, [99], True, False])
def test_a_version_that_is_not_an_integer_counts_as_zero(
    settings_file, step_runs, version
):
    _write(settings_file, {"settings_version": version, "qt_font_family": "Georgia"})
    s = Settings()
    assert step_runs == _all_steps()
    assert s.get("qt_font_family") == DEFAULTS["qt_font_family"]
    assert type(_on_disk(settings_file)["settings_version"]) is int


@pytest.mark.parametrize(
    "damaged",
    [
        b'{"qt_font_family": "Georgia", ',  # cut short
        b'{"tts_voice": "Ren\xe9"}',  # not UTF-8
        b'["Georgia"]',  # JSON, but not an object
        b"",
    ],
    ids=["cut-short", "not-utf8", "not-an-object", "empty"],
)
def test_a_damaged_file_runs_no_step_and_is_not_overwritten(
    settings_file, step_runs, saves, damaged
):
    settings_file.parent.mkdir(parents=True)
    settings_file.write_bytes(damaged)
    s = Settings()
    assert step_runs == [] and saves == []
    assert settings_file.read_bytes() == damaged
    assert s.load_error
    assert s.get("qt_font_family") == DEFAULTS["qt_font_family"]


def test_a_failed_save_after_a_migration_does_not_stop_star(settings_file, monkeypatch):
    _write(settings_file, {"qt_font_family": "Georgia"})
    before = settings_file.read_bytes()

    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(settings_mod.os, "replace", refuse)
    s = Settings()  # must not raise
    assert s.get("qt_font_family") == DEFAULTS["qt_font_family"]
    assert settings_file.read_bytes() == before


def test_migration_notes_are_joined_given_once_and_never_saved(
    settings_file, monkeypatch
):
    monkeypatch.setattr(
        settings_mod,
        "_MIGRATIONS",
        (
            (1, lambda data: ["The first thing changed."]),
            (2, lambda data: []),
            (3, lambda data: ["So did another."]),
        ),
    )
    _write(settings_file, {"tts_rate": 300})
    s = Settings()
    assert "changed" not in settings_file.read_text(encoding="utf-8")
    assert s.take_migration_notes() == "The first thing changed. So did another."
    assert s.take_migration_notes() == ""


# ── Step 2: the highlight paints the word being heard ────────────────────────


def test_highlight_lead_defaults_to_the_word_being_heard(settings_file):
    assert DEFAULTS["highlight_lead_words"] == 0
    assert Settings().get("highlight_lead_words") == 0


@pytest.mark.parametrize("version", [None, 1])
def test_step_2_turns_the_old_default_lead_into_0_in_settings_and_profiles(
    settings_file, version
):
    data = {
        "highlight_lead_words": 1,
        "profiles": {
            "old default": {"highlight_lead_words": 1, "tts_rate": 200},
            "chosen": {"highlight_lead_words": 3},
            "none": {"tts_rate": 250},
        },
    }
    if version is not None:
        data["settings_version"] = version
    _write(settings_file, data)
    s = Settings()
    assert s.get("highlight_lead_words") == 0
    expected = {
        "old default": {"highlight_lead_words": 0, "tts_rate": 200},
        "chosen": {"highlight_lead_words": 3},
        "none": {"tts_rate": 250},
    }
    assert s.get("profiles") == expected
    disk = _on_disk(settings_file)
    assert disk["highlight_lead_words"] == 0
    assert disk["profiles"] == expected
    assert s.migration_notes == []  # the changelog tells this one


@pytest.mark.parametrize("lead", [3, -1, 2, 0])
def test_step_2_keeps_every_other_saved_lead(settings_file, lead):
    _write(settings_file, {"highlight_lead_words": lead})
    assert Settings().get("highlight_lead_words") == lead


def test_a_lead_of_1_chosen_after_step_2_is_kept(settings_file):
    _write(
        settings_file,
        {
            "settings_version": SETTINGS_VERSION,
            "highlight_lead_words": 1,
            "profiles": {"ahead": {"highlight_lead_words": 1}},
        },
    )
    s = Settings()
    assert s.get("highlight_lead_words") == 1
    assert s.get("profiles") == {"ahead": {"highlight_lead_words": 1}}


@pytest.mark.parametrize("profiles", [None, [], ["x"], {"x": "not a profile"}])
def test_step_2_survives_profiles_that_are_not_profiles(profiles):
    data = {"highlight_lead_words": 1, "profiles": profiles}
    assert settings_mod._migrate_highlight_lead(data) == []
    assert data == {"highlight_lead_words": 0, "profiles": profiles}


# ── Step 3: Festival, Coqui and the cloud voices are gone ────────────────────

_REMOVED = [
    ("festival", "Festival"),
    ("coqui", "Coqui"),
    ("elevenlabs", "ElevenLabs"),
]


@pytest.mark.parametrize("version", [None, 2])
@pytest.mark.parametrize("engine, name", _REMOVED)
def test_step_3_turns_a_removed_engine_into_auto_and_says_so(
    settings_file, engine, name, version
):
    data = {"tts_backend": engine, "tts_voice": "a voice of its own"}
    if version is not None:
        data["settings_version"] = version
    _write(settings_file, data)
    s = Settings()
    assert s.get("tts_backend") == "auto"
    assert s.get("tts_voice") == ""
    disk = _on_disk(settings_file)
    assert (disk["tts_backend"], disk["tts_voice"]) == ("auto", "")
    assert s.migration_notes == [f"Engine now automatic, {name} is gone."]
    assert name in s.migration_notes[0][:40]  # one Braille line says it all
    assert Settings().migration_notes == []  # said once, not at every start


@pytest.mark.parametrize("engine", ["auto", "espeak", "piper", "silent", "someplugin"])
def test_step_3_keeps_every_other_engine_and_its_voice(settings_file, engine):
    _write(settings_file, {"tts_backend": engine, "tts_voice": "kal_diphone"})
    s = Settings()
    assert s.get("tts_backend") == engine
    assert s.get("tts_voice") == "kal_diphone"
    assert s.migration_notes == []


def test_step_3_runs_over_every_stored_profile(settings_file):
    _write(
        settings_file,
        {
            "tts_backend": "espeak",
            "tts_voice": "en-gb",
            "profiles": {
                "gone": {"tts_backend": "festival", "tts_voice": "kal_diphone"},
                "gone, no voice": {"tts_backend": "coqui", "tts_rate": 200},
                "kept": {"tts_backend": "piper", "tts_voice": "voice.onnx"},
                "voice only": {"tts_voice": "kal_diphone"},
            },
        },
    )
    s = Settings()
    expected = {
        "gone": {"tts_backend": "auto", "tts_voice": ""},
        "gone, no voice": {"tts_backend": "auto", "tts_rate": 200},
        "kept": {"tts_backend": "piper", "tts_voice": "voice.onnx"},
        "voice only": {"tts_voice": "kal_diphone"},
    }
    assert s.get("profiles") == expected
    assert _on_disk(settings_file)["profiles"] == expected
    # Each holder is judged by its own engine.
    assert (s.get("tts_backend"), s.get("tts_voice")) == ("espeak", "en-gb")


def test_the_elevenlabs_key_leaves_the_file_at_the_first_start(settings_file):
    _write(
        settings_file,
        {"elevenlabs_api_key": "placeholder-secret-value", "tts_rate": 300},
    )
    s = Settings()
    assert "elevenlabs_api_key" not in DEFAULTS
    assert s.get("elevenlabs_api_key") is None
    raw = settings_file.read_bytes()
    assert b"elevenlabs" not in raw
    assert b"placeholder-secret-value" not in raw
    assert b'"tts_rate": 300' in raw


def test_step_3_survives_an_engine_that_is_not_a_name(settings_file):
    _write(settings_file, {"tts_backend": ["festival"], "tts_voice": "x"})
    s = Settings()
    assert s.get("tts_backend") == ["festival"]
    assert s.migration_notes == []
