"""Tests for the persistent settings store (star/settings.py).

star's settings are in settings.toml and its reading data in reading_data.json.
Covered here: what each file holds and under which names, reading and saving
both, the first start after the update (which makes them from settings.json),
and the migration steps.  The TOML piece itself is in tests/test_settingsfile.py.
"""
from __future__ import annotations

import copy
import json
import threading
import tomllib
from pathlib import Path

import pytest

import star.settings as settings_mod
from star import settingsfile
from star.settings import (
    DEFAULTS,
    READING_DATA_KEYS,
    SETTINGS_VERSION,
    SHARED_NAMES,
    Settings,
)

CASES = Path(__file__).resolve().parent / "settings_cases"
MOVED = "Settings are now in settings.toml."


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    """Redirect SETTINGS_FILE to a throwaway path so save()/load() are sandboxed.

    (conftest.py already does this autouse for the whole suite, but binding the
    path here lets each test assert directly against the files it controls.)"""
    path = tmp_path / "cfg" / "settings.toml"
    path.parent.mkdir()
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", path)
    return path


@pytest.fixture
def data_file(settings_file):
    return settings_file.with_name("reading_data.json")


@pytest.fixture
def old_file(settings_file):
    """The settings.json of an earlier star."""
    return settings_file.with_name("settings.json")


@pytest.fixture
def waits(monkeypatch):
    """Record the waits between tries instead of sleeping."""
    slept = []
    monkeypatch.setattr(settingsfile.time, "sleep", slept.append)
    return slept


def _write(path, data):
    """Write a settings.json the way star 0.1.34 did."""
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _toml(path):
    return tomllib.loads(path.read_bytes().decode("utf-8"))


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _home(key):
    return SHARED_NAMES.get(key, ("star", key))


def _on_disk(path):
    """Return what settings.toml holds, under star's own names."""
    names = {_home(key): key for key in DEFAULTS}
    found = {}
    for section, table in _toml(path).items():
        if section == "settings_version":
            found[section] = table
            continue
        for name, value in table.items():
            found[names[section, name]] = value
    return found


def _names(path):
    return sorted(p.name for p in path.parent.iterdir())


def _plain_defaults():
    return copy.deepcopy(DEFAULTS)


# ── The names in the files ───────────────────────────────────────────────────


def test_the_shared_names_are_the_ones_agreed_on():
    """TextWeaver reads these names, so they change only with its agreement."""
    agreed = {
        "speech": "tts_rate=rate tts_prefer_voice=prefer_voice "
        "tts_auto_play=auto_play tts_skip_code=skip_code "
        "espeak_highlight_offset_ms=latency_offset_ms speed_presets=speed_presets",
        "normalization": "normalize_math=math expand_abbreviations=abbreviations "
        "normalize_numbers=numbers table_reading_mode=table_mode "
        "pronunciations=pronunciations use_pronunciations=use_pronunciations "
        "abbrev_expansions=abbrev_expansions footnote_mode=footnote_mode",
        "highlight": "highlight_current_word=enabled highlight_color=color "
        "sentence_highlight_color=sentence_color highlight_lead_words=lead_words "
        "highlight_granularity=granularity highlight_speed=speed",
        "reading": "tts_auto_resume=auto_resume "
        "tui_caret_follow_speech=cursor_follows_speech "
        "nav_history_size=nav_history_size",
        "display": "theme=theme wrap_width=wrap_width tab_width=tab_width "
        "show_line_numbers=show_line_numbers scroll_margin=scroll_margin",
        "editing": "autosave_recovery=autosave_recovery",
        "library": "recent_files_limit=recent_limit",
    }
    expected = {
        old: (section, new)
        for section, pairs in agreed.items()
        for old, new in (pair.split("=") for pair in pairs.split())
    }
    assert len(expected) == 30
    assert SHARED_NAMES == expected


def test_every_default_has_exactly_one_home(settings_file):
    assert READING_DATA_KEYS == (
        "reading_positions", "bookmarks", "annotations", "user_highlights",
        "reading_stats", "library", "recent_files", "last_path", "citations",
    )
    settings = [s for s in settings_mod._expected_settings() if not s.retired]
    homes = ["settings_version", *READING_DATA_KEYS, *(s.key for s in settings)]
    assert sorted(homes) == sorted(DEFAULTS)  # every key, and each one once
    places = [(s.section, s.name) for s in settings]
    assert len(set(places)) == len(places)
    for s in settings:
        assert (s.section, s.name) == _home(s.key)
        assert settingsfile.same(s.default, DEFAULTS[s.key])
    for key in ("tts_volume", "tts_backend", "sync_conflict_policy", "qt_theme_explicit"):
        assert _home(key) == ("star", key)


def test_every_default_written_and_read_back_is_unchanged(settings_file):
    """Each default forced into the file comes back the same."""
    s = Settings()
    for key, setting in s._file.settings.items():
        if not setting.retired:
            s._file.set(key, DEFAULTS[key], force=True)
    assert s._file.save() == []
    again = Settings()
    assert settingsfile.same(again._data, DEFAULTS)
    assert again.load_error == ""
    for key, setting in again._file.settings.items():
        if not setting.retired:
            assert again._file.get(key)[1], f"{key} is not in the file"


def test_describe_says_where_a_setting_is(settings_file):
    s = Settings()
    rate = s.describe("tts_rate")
    assert (rate.file, rate.section, rate.name) == ("settings.toml", "speech", "rate")
    assert (rate.old_name, rate.kind, rate.default) == ("tts_rate", "whole number", 265)
    assert s.describe("annotations").file == "reading_data.json"
    assert s.describe("settings_version").file == "settings.toml"
    with pytest.raises(KeyError):
        s.describe("no such setting")


def test_every_default_key_documented():
    """Every top-level DEFAULTS key must have a `key` row in
    docs/configuration.md — the 0.1.21 completeness sweep established the
    invariant; this makes it self-enforcing instead of re-audited by hand."""
    import re

    doc = Path(__file__).resolve().parent.parent / "docs" / "configuration.md"
    text = doc.read_text(encoding="utf-8")
    documented = set(re.findall(r"`([A-Za-z0-9_]+)`", text))
    missing = sorted(k for k in DEFAULTS if k not in documented)
    assert not missing, f"settings keys missing from docs/configuration.md: {missing}"


# ── Reading settings.toml ────────────────────────────────────────────────────


@pytest.mark.parametrize("case", sorted(p.stem for p in CASES.glob("*.toml")))
def test_settings_cases(settings_file, case):
    """Every file in tests/settings_cases gives its values and its problems."""
    expected = _json(CASES / f"{case}.json")
    settings_file.write_bytes((CASES / f"{case}.toml").read_bytes())
    before = settings_file.read_bytes()

    values, problems = settingsfile.SettingsFile(
        settings_file, settings_mod._expected_settings(),
        version=SETTINGS_VERSION, app="star",
    ).load()
    assert [p.kind for p in problems] == [p["kind"] for p in expected["problems"]]
    for problem, wanted in zip(problems, expected["problems"]):
        for words in wanted["says"]:
            assert words in problem
        assert problem.endswith(".")

    s = Settings()
    wanted = _plain_defaults()
    names = {_home(key): key for key in DEFAULTS}
    for section, table in expected["values"].items():
        for name, value in table.items():
            wanted[names[section, name]] = value
    wanted["settings_version"] = s.get("settings_version")
    assert settingsfile.same(s._data, wanted)
    for key in s._file.settings:
        if key in values:
            assert settingsfile.same(values[key], wanted[key])
    for problem in expected["problems"]:
        for words in problem["says"]:
            assert words in s.load_error
    assert bool(s.load_error) == bool(expected["problems"])
    if case == "empty":  # no number is version 0, so it has one now
        assert _toml(settings_file) == {"settings_version": SETTINGS_VERSION}
    else:
        assert settings_file.read_bytes() == before


def test_the_cases_folder_covers_what_the_format_names():
    assert {p.stem for p in CASES.glob("*.toml")} == {
        p.stem for p in CASES.glob("*.json")
    } >= {
        "good", "empty", "damaged", "wrong-values", "unknown-settings",
        "newer-version", "byte-order-mark", "odd-characters",
    }
    assert (CASES / "byte-order-mark.toml").read_bytes().startswith(b"\xef\xbb\xbf")


def test_no_file_gives_the_defaults_and_says_nothing(settings_file):
    s = Settings()
    assert settingsfile.same(s._data, DEFAULTS)
    assert s.load_error == "" and s.migration_notes == []
    assert _names(settings_file) == []  # loading writes nothing


def test_a_damaged_file_is_copied_said_and_never_written_over(settings_file, caplog):
    damaged = b'settings_version = 3\n[speech]\nrate = 300\n"cut short'
    settings_file.write_bytes(damaged)
    s = Settings()
    (copied,) = settings_file.parent.glob("settings.toml.corrupt-*.bak")
    assert copied.read_bytes() == damaged
    assert s.load_error == (
        "Damaged settings.toml, line 4. Defaults are in use. "
        f"A copy is {copied.name}. "
        "Changes are not saved until the file is fixed or moved away."
    )
    assert s.get("tts_rate") == DEFAULTS["tts_rate"]
    said = []
    s.on_save_failed = said.append
    s.set("tts_rate", 310)
    assert settings_file.read_bytes() == damaged
    assert said == []  # the message at the start said so already
    s.set("last_path", "/a.md")  # the other file is good
    assert _json(settings_file.with_name("reading_data.json"))["last_path"] == "/a.md"

    settings_file.write_bytes(b"settings_version = 3\n[speech]\nskip_code = false\n")
    s.save()  # fixed by hand: saving works again, and keeps what is there
    assert _toml(settings_file)["speech"] == {"skip_code": False, "rate": 310}


def test_text_that_is_not_utf8_is_damaged_on_its_line(settings_file):
    settings_file.write_bytes(b'settings_version = 3\n[speech]\nprefer_voice = "Ren\xe9"\n')
    assert Settings().load_error.startswith("Damaged settings.toml, line 3. ")


def test_a_file_that_cannot_be_opened_is_left_alone(settings_file, waits):
    settings_file.mkdir()  # a folder in its place cannot be opened, on any system
    s = Settings()
    assert s.load_error == (
        "Cannot open settings.toml. Defaults are in use, and changes are not saved."
    )
    said = []
    s.on_save_failed = said.append
    settings_file.rmdir()  # let go again: this run still must not write
    s.set("tts_rate", 300)
    assert not settings_file.exists() and said == []


def test_problem_sentences(settings_file):
    settings_file.write_text(
        'settings_version = 3\n[speech]\nrate = "fast"\n[star]\nname = 1\n',
        encoding="utf-8",
    )
    assert Settings().load_error == (
        "Wrong value in settings.toml: [speech] rate. Its default is used. "
        "Unknown settings kept in settings.toml: [star] name."
    )
    settings_file.write_text(
        'settings_version = 99\n[speech]\nrate = "fast"\nauto_play = 1\npitch = 1\n',
        encoding="utf-8",
    )
    assert Settings().load_error == (
        "Wrong value in settings.toml: [speech] rate, [speech] auto_play. "
        "Their defaults are used. settings.toml is from a newer star. "
        "What this version knows is used. The rest is kept."
    )


def test_a_newer_file_keeps_its_number_and_its_settings(settings_file, step_runs):
    settings_file.write_text(
        "settings_version = 99\n[speech]\nrate = 300\npitch = 5\n", encoding="utf-8"
    )
    s = Settings()
    assert step_runs == [] and s.get("settings_version") == 99
    s.set("tts_rate", 310)
    assert _toml(settings_file) == {
        "settings_version": 99, "speech": {"rate": 310, "pitch": 5},
    }


# ── Saving ───────────────────────────────────────────────────────────────────


def test_a_fresh_profile_saves_the_version_and_what_changed(settings_file):
    s = Settings()
    s.save()
    assert _names(settings_file) == []  # nothing changed, nothing written
    s.set("theme", "contrast")
    assert settings_file.read_text(encoding="utf-8") == (
        f'settings_version = {SETTINGS_VERSION}\n\n[display]\ntheme = "contrast"\n'
    )
    assert _names(settings_file) == ["settings.toml"]  # and no scratch file


def test_save_load_round_trip(settings_file):
    s = Settings()
    s.set("tts_rate", 275)
    s.set("recent_files", ["/a.md", "/b.pdf"])
    s2 = Settings()
    assert s2.get("tts_rate") == 275
    assert s2.get("recent_files") == ["/a.md", "/b.pdf"]


def test_a_change_made_in_place_is_saved(settings_file, data_file):
    """star's code often changes a table it was handed, and then saves."""
    s = Settings()
    s.get("graph")["node_color_by"] = "tag"
    s.get("speed_presets")["skim"] = 400
    s.get("user_highlights")["/a.md"] = [{"start": 1, "end": 2, "color": "cyan"}]
    s.save()
    assert _toml(settings_file) == {
        "settings_version": SETTINGS_VERSION,
        "speech": {"speed_presets": {"skim": 400}},
        "star": {"graph": {"node_color_by": "tag"}},
    }
    assert list(_json(data_file)["user_highlights"]) == ["/a.md"]
    assert DEFAULTS["graph"]["node_color_by"] == "doc"  # the defaults stay
    assert DEFAULTS["user_highlights"] == {}
    again = Settings()
    assert again.get("graph") == {**DEFAULTS["graph"], "node_color_by": "tag"}
    assert again.get("speed_presets") == {**DEFAULTS["speed_presets"], "skim": 400}


def test_nothing_is_written_when_nothing_changed(settings_file, data_file, monkeypatch):
    s = Settings()
    s.set("tts_rate", 300)
    s.set("last_path", "/a.md")
    written = []
    monkeypatch.setattr(
        settingsfile, "write_safely", lambda path, data: written.append(path.name)
    )
    s.save()
    s.set("tts_rate", 300)
    s.set("last_path", "/a.md")
    assert written == []
    s.set("last_path", "/b.md")
    s.set("tts_rate", 310)
    assert written == ["reading_data.json", "settings.toml"]


def test_two_open_windows_do_not_undo_each_other(settings_file):
    first, second = Settings(), Settings()
    first.set("tts_rate", 300)
    second.set("theme", "dark")
    first.set("show_line_numbers", True)
    assert _on_disk(settings_file) == {
        "settings_version": SETTINGS_VERSION,
        "tts_rate": 300, "theme": "dark", "show_line_numbers": True,
    }


def test_comments_and_unknown_settings_survive_a_save(settings_file):
    text = (
        "# mine\nsettings_version = 3\n\n[star]\nsomeday = 1  # not yet\n"
        "\n[speech]\nrate = 300  # for email\n"
    )
    settings_file.write_bytes(text.encode("utf-8"))
    Settings().set("tts_rate", 310)
    assert settings_file.read_bytes() == text.replace("300", "310").encode("utf-8")


def test_a_value_set_to_the_default_is_written_and_reset_takes_it_out(settings_file):
    s = Settings()
    s.set("tts_rate", 300)
    s.set("tts_rate", DEFAULTS["tts_rate"])
    assert _on_disk(settings_file)["tts_rate"] == DEFAULTS["tts_rate"]
    s.reset("tts_rate")
    assert "tts_rate" not in _on_disk(settings_file)
    s.set("tts_rate", 300)
    s.set("last_path", "/a.md")
    s.reset("tts_rate")
    s.reset("last_path")
    assert (s.get("tts_rate"), s.get("last_path")) == (DEFAULTS["tts_rate"], "")
    assert "tts_rate" not in _on_disk(settings_file)
    assert _json(settings_file.with_name("reading_data.json"))["last_path"] == ""


def test_a_held_file_is_tried_again(settings_file, monkeypatch, waits):
    """Windows holds a file for a moment: two refusals, then it works."""
    real = settingsfile.os.replace
    refusals = [1, 1]

    def replace(src, dst):
        if refusals:
            refusals.pop()
            raise PermissionError("held by another program")
        real(src, dst)

    monkeypatch.setattr(settingsfile.os, "replace", replace)
    s = Settings()
    said = []
    s.on_save_failed = said.append
    s.set("tts_rate", 300)
    assert _on_disk(settings_file)["tts_rate"] == 300
    assert len(waits) == 2 and said == []


def test_a_failed_save_is_said_once_for_each_file(settings_file, monkeypatch, caplog):
    s = Settings()
    said = []
    s.on_save_failed = said.append

    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(settingsfile.os, "replace", refuse)
        s.set("tts_rate", 300)  # must not raise
        s.set("tts_rate", 310)
        s.set("last_path", "/a.md")
        s.set("last_path", "/b.md")
    assert said == ["Could not save settings.toml.", "Could not save reading_data.json."]
    assert "disk full" in caplog.text
    assert _names(settings_file) == []  # no temporary file left
    s.save()  # room again: nothing was lost
    again = Settings()
    assert (again.get("tts_rate"), again.get("last_path")) == (310, "/b.md")


def test_save_never_raises_on_unwritable_target(tmp_path, monkeypatch):
    """A settings folder that cannot exist: star starts, and only logs."""
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    target = blocker / "sub" / "settings.toml"
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", target)
    s = Settings()
    assert s.load_error == ""
    s.set("tts_rate", 300)
    assert s.get("tts_rate") == 300 and not target.exists()


def test_a_value_of_the_wrong_kind_is_not_saved(settings_file, caplog):
    s = Settings()
    s._data["highlight_lead_words"] = "one"
    s.set("tts_rate", 300.0)
    assert _on_disk(settings_file) == {
        "settings_version": SETTINGS_VERSION, "tts_rate": 300,
    }
    assert "highlight_lead_words" in caplog.text


def test_saves_from_many_threads_lose_nothing(settings_file):
    s = Settings()
    keys = ["tts_rate", "tab_width", "scroll_margin", "gui_width", "gui_height", "font_size"]

    def work(key):
        for value in range(1, 6):
            s.set(key, value)

    threads = [threading.Thread(target=work, args=(key,)) for key in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    found = _on_disk(settings_file)
    assert [found[key] for key in keys] == [5] * len(keys)
    assert _names(settings_file) == ["settings.toml"]


def test_a_picked_theme_is_written_even_when_it_is_the_default(settings_file):
    s = Settings()
    s.set("qt_theme_explicit", True)
    assert _on_disk(settings_file) == {
        "settings_version": SETTINGS_VERSION,
        "qt_theme_explicit": True, "theme": DEFAULTS["theme"],
    }


def test_eloquence_license_ack_survives_a_restart(settings_file):
    """The OpenEVV consent is recorded once; a new Settings (the next launch)
    must still see it, or the consent dialog returns every session.  Only
    DEFAULTS keys are saved, so the key has to be seeded there."""
    from star.tts.eloquence import license_acknowledged

    assert DEFAULTS["eloquence_license_ack"] is False
    first = Settings()
    assert license_acknowledged(first) is False
    first.set("eloquence_license_ack", True)

    restarted = Settings()
    assert restarted.get("eloquence_license_ack") is True
    assert license_acknowledged(restarted) is True


# ── reading_data.json ────────────────────────────────────────────────────────


def test_reading_data_holds_the_nine_and_nothing_else(settings_file, data_file):
    s = Settings()
    s.set("annotations", {"/é.md": [{"note": "naïve 🦝", "cite": None}]})
    assert tuple(_json(data_file)) == READING_DATA_KEYS
    text = data_file.read_text(encoding="utf-8")
    assert "naïve 🦝" in text and text.startswith('{\n  "reading_positions": {}')
    assert not settings_file.exists()
    assert Settings().get("annotations") == {"/é.md": [{"note": "naïve 🦝", "cite": None}]}


def test_a_path_that_is_not_utf8_does_not_stop_the_notes(data_file):
    s = Settings()
    s.set("recent_files", ["/odd\udcff.md"])
    assert Settings().get("recent_files") == ["/odd\udcff.md"]


@pytest.mark.parametrize("damaged", [b'{"bookmarks": ', b'["x"]', b"", b'{"a": "\xe9"}'])
def test_damaged_reading_data_starts_empty_and_saving_goes_on(
    settings_file, data_file, damaged
):
    settings_file.write_text("settings_version = 3\n[speech]\nrate = 300\n", encoding="utf-8")
    data_file.write_bytes(damaged)
    s = Settings()
    (copied,) = data_file.parent.glob("reading_data.json.corrupt-*.bak")
    assert copied.read_bytes() == damaged
    assert s.load_error == (
        f"Damaged reading_data.json. A copy is {copied.name}. "
        "Notes and reading places start empty."
    )
    assert s.get("tts_rate") == 300 and s.get("bookmarks") == {}
    s.set("bookmarks", {"/a.md": {"x": 1}})
    assert _json(data_file)["bookmarks"] == {"/a.md": {"x": 1}}


def test_reading_data_of_the_wrong_kind_starts_empty(data_file):
    _write(data_file, {"bookmarks": [], "last_path": "/a.md", "spare": 1})
    s = Settings()
    assert s.load_error == (
        "Wrong value in reading_data.json: bookmarks. It starts empty."
    )
    assert (s.get("bookmarks"), s.get("last_path"), s.get("spare")) == ({}, "/a.md", None)
    s.set("last_path", "/b.md")
    assert tuple(_json(data_file)) == READING_DATA_KEYS


def test_reading_data_that_cannot_be_opened_is_never_written_over(data_file, waits):
    data_file.mkdir()
    s = Settings()
    assert s.load_error == (
        "Cannot open reading_data.json. Notes and reading places start empty, "
        "and changes to them are not saved."
    )
    data_file.rmdir()
    s.set("last_path", "/a.md")
    assert not data_file.exists()
    s.set("tts_rate", 300)  # the settings are another file
    assert Settings().get("tts_rate") == 300


# ── The first start after the update ─────────────────────────────────────────


def _a_full_old_file():
    """Return a settings.json as 0.1.34 writes it, with made-up data in it."""
    data = _plain_defaults()
    docs = ["/home/ada/é.md", "C:\\Users\\Ada Example\\new\\book.epub", "https://example.org/a"]
    data.update({
        "tts_rate": 310,
        "tts_volume": 0.5,
        "highlight_color": "#00ffff",
        "qt_syllable_sep": "\n",
        "dictionary_file": "C:\\Users\\Ada Example\\terms\\new.json",
        "library_folders": ["C:\\Users\\Ada Example\\Reading"],
        "tts_favorite_voices": ["Zoë", 'the "other" one'],
        "pronunciations": {"CHF": "see aitch eff", 'a "b" = c': "d # e"},
        "keybindings": {"Ctrl+O": "Ctrl+Shift+O"},
        "annotation_filter_presets": {"to do": "#todo"},
        "profiles": {"A name": {"tts_rate": 200, "theme": "dark", "highlight_speed": 1.5}},
        "speed_presets": {**DEFAULTS["speed_presets"], "skim": 400, "my own": 500},
        "video": {**DEFAULTS["video"], "theme": "dark"},
        "last_path": docs[1],
        "recent_files": docs,
        "citations": [{"id": "ada", "title": "On “notes”", "issued": None}],
    })
    for n, doc in enumerate(docs):
        data["reading_positions"][doc] = {"offset": n, "pct": 10 * n, "ts": "t"}
        data["bookmarks"][doc] = {"here": {"word": n}}
        data["annotations"][doc] = [{"char_pos": n, "note": "line\nbreak 🦝", "tags": []}]
        data["user_highlights"][doc] = [{"start": n, "end": n + 1, "color": "#ffff00"}]
        data["reading_stats"][doc] = {"seconds": 1.5 * n, "sessions": n}
        data["library"][doc] = {"title": "é", "format": "md"}
    return data


def test_the_first_start_makes_both_files_and_leaves_the_old_one(
    settings_file, data_file, old_file, monkeypatch
):
    data = _a_full_old_file()
    _write(old_file, data)
    before = old_file.read_bytes()

    s = Settings()
    assert s.load_error == ""
    assert settingsfile.same(s._data, data)
    assert s.take_migration_notes() == MOVED
    assert old_file.read_bytes() == before
    assert _names(settings_file) == ["reading_data.json", "settings.json", "settings.toml"]
    assert _json(data_file) == {key: data[key] for key in READING_DATA_KEYS}
    found = _on_disk(settings_file)
    assert found == {
        "settings_version": SETTINGS_VERSION,
        **{
            key: value for key, value in data.items()
            if key not in READING_DATA_KEYS and value != DEFAULTS[key]
        },
        "speed_presets": {"skim": 400, "my own": 500},
        "video": {"theme": "dark"},
    }
    text = settings_file.read_text(encoding="utf-8")
    assert '[star.profiles."A name"]' in text and '"Ctrl+O" = "Ctrl+Shift+O"' in text

    # The second start reads the new files, and never the old one.
    made = settings_file.read_bytes(), data_file.read_bytes()
    old_file.write_text("{ damaged since", encoding="utf-8")
    again = Settings()
    assert settingsfile.same(again._data, data)
    assert again.load_error == "" and again.migration_notes == []
    assert (settings_file.read_bytes(), data_file.read_bytes()) == made
    again.set("tts_rate", 320)
    assert old_file.read_text(encoding="utf-8") == "{ damaged since"


@pytest.mark.parametrize("there", ["settings.toml", "reading_data.json"])
def test_either_new_file_keeps_the_old_one_out_of_use(settings_file, old_file, there):
    _write(old_file, {"settings_version": 3, "tts_rate": 310})
    text = "settings_version = 3\n" if there == "settings.toml" else "{}"
    settings_file.with_name(there).write_text(text, encoding="utf-8")
    s = Settings()
    assert s.get("tts_rate") == DEFAULTS["tts_rate"]
    assert s.load_error == "" and s.migration_notes == []


@pytest.mark.parametrize("explicit", [True, False])
def test_a_picked_theme_is_converted_even_when_it_is_the_default(
    settings_file, old_file, explicit
):
    data = _plain_defaults()
    data["qt_theme_explicit"] = explicit
    _write(old_file, data)
    Settings()
    found = _on_disk(settings_file)
    assert found.pop("settings_version") == SETTINGS_VERSION
    assert found == (
        {"qt_theme_explicit": True, "theme": DEFAULTS["theme"]} if explicit else {}
    )


def test_an_old_file_that_cannot_be_converted_stays_in_use(
    settings_file, old_file, monkeypatch, caplog
):
    data = _a_full_old_file()
    _write(old_file, data)
    before = old_file.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(settingsfile, "toml_key", lambda name: '"wrong ' + name[1:] + '"')
        s = Settings()
        assert s.load_error == "Settings not converted. Still using settings.json."
        assert s.migration_notes == []
        assert s.path == old_file
        assert _names(settings_file) == ["settings.json"]  # no temporary file left
        assert old_file.read_bytes() == before
        assert settingsfile.same(s._data, data)
        s.set("tts_rate", 320)  # this run saves as 0.1.34 did
        s.set("last_path", "/a.md")
        assert _names(settings_file) == ["settings.json"]
        assert _json(old_file) == {**data, "tts_rate": 320, "last_path": "/a.md"}

    again = Settings()  # the next start tries again
    assert again.take_migration_notes() == MOVED
    assert again.path == settings_file
    assert (again.get("tts_rate"), again.get("last_path")) == (320, "/a.md")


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
def test_a_damaged_old_file_is_copied_and_said_once(
    settings_file, data_file, old_file, step_runs, damaged
):
    old_file.write_bytes(damaged)
    s = Settings()
    (copied,) = old_file.parent.glob("settings.json.corrupt-*.bak")
    assert copied.read_bytes() == damaged and old_file.read_bytes() == damaged
    assert s.load_error == (
        f"Damaged settings.json. Defaults are in use. A copy is {copied.name}."
    )
    assert step_runs == [] and settingsfile.same(s._data, DEFAULTS)
    assert _toml(settings_file) == {"settings_version": SETTINGS_VERSION}
    assert _json(data_file) == {key: DEFAULTS[key] for key in READING_DATA_KEYS}
    again = Settings()
    assert again.load_error == "" and again.migration_notes == []


def test_an_old_file_that_cannot_be_opened_is_tried_at_the_next_start(
    settings_file, old_file, waits
):
    old_file.mkdir()
    s = Settings()
    assert s.load_error == (
        "Cannot open settings.json. Defaults are in use, and changes are not saved."
    )
    s.set("tts_rate", 300)
    s.set("last_path", "/a.md")
    assert _names(settings_file) == ["settings.json"]
    old_file.rmdir()
    _write(old_file, {"settings_version": 3, "tts_rate": 310})
    assert Settings().get("tts_rate") == 310


def test_old_values_of_the_wrong_kind_take_their_defaults(settings_file, old_file):
    _write(old_file, {
        "settings_version": 3, "tts_rate": "fast", "tab_width": 2.0, "theme": None,
        "bookmarks": [], "tts_skip_code": False,
    })
    s = Settings()
    assert s.load_error == (
        "Wrong value in settings.json: tts_rate. Its default is used. "
        "Wrong value in settings.json: bookmarks. It starts empty."
    )
    assert s.migration_notes == [MOVED]
    assert _on_disk(settings_file) == {
        "settings_version": 3, "tab_width": 2, "tts_skip_code": False,
    }
    assert (s.get("theme"), s.get("bookmarks")) == (DEFAULTS["theme"], {})


def test_old_tables_are_merged_with_their_defaults(settings_file, old_file):
    """An old file that holds only one entry of a table keeps the other
    defaults of it."""
    _write(old_file, {"settings_version": 3, "speed_presets": {"skim": 999}})
    presets = Settings().get("speed_presets")
    assert presets == {**DEFAULTS["speed_presets"], "skim": 999}


# ── The settings version and its migration steps ─────────────────────────────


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


def _all_steps():
    return [number for number, _step in settings_mod._MIGRATIONS]


def test_migration_steps_are_numbered_from_one_and_end_at_the_newest_version():
    assert _all_steps() == list(range(1, SETTINGS_VERSION + 1))
    assert DEFAULTS["settings_version"] == SETTINGS_VERSION


def test_an_old_file_without_a_version_runs_every_step_once(
    settings_file, old_file, step_runs
):
    """A version 0 file goes through steps 1 to 3 on its way to the new one."""
    _write(old_file, {
        "qt_font_family": "Georgia", "highlight_speed": 0.85, "theme": "zed-one-dark",
        "qt_rsvp_context": False, "highlight_lead_words": 1,
        "tts_backend": "festival", "tts_voice": "kal_diphone", "tts_rate": 300,
        "profiles": {"old": {"theme": "obsidian", "tts_backend": "coqui"}},
    })
    before = old_file.read_bytes()
    s = Settings()
    assert step_runs == _all_steps()
    assert s.take_migration_notes() == "Engine now automatic, Festival is gone. " + MOVED
    assert _on_disk(settings_file) == {
        "settings_version": SETTINGS_VERSION,
        "theme": "one-dark", "tts_rate": 300,
        "qt_rsvp_show_prev": False, "qt_rsvp_show_next": False,
        "profiles": {"old": {"theme": "galaxy", "tts_backend": "auto"}},
    }
    assert s.get("qt_font_family") == DEFAULTS["qt_font_family"]
    assert "qt_rsvp_context" not in s._data
    assert old_file.read_bytes() == before

    again = Settings()  # the next start
    assert step_runs == _all_steps()
    assert again.migration_notes == [] and again.load_error == ""


@pytest.mark.parametrize("new", [True, False])
def test_a_file_at_the_newest_version_keeps_a_value_a_step_would_change(
    settings_file, old_file, step_runs, new
):
    """Georgia chosen on purpose, after the upgrade, stays chosen."""
    if new:
        settings_file.write_text(
            f'settings_version = {SETTINGS_VERSION}\n[star]\nqt_font_family = "Georgia"\n',
            encoding="utf-8",
        )
    else:
        _write(old_file, {
            "settings_version": SETTINGS_VERSION, "qt_font_family": "Georgia",
        })
    assert Settings().get("qt_font_family") == "Georgia"
    assert step_runs == []


def test_an_old_file_from_a_newer_star_runs_nothing_and_keeps_its_number(
    settings_file, old_file, step_runs
):
    newer = SETTINGS_VERSION + 5
    _write(old_file, {"settings_version": newer, "qt_font_family": "Georgia"})
    s = Settings()
    assert step_runs == []
    assert s.get("settings_version") == newer
    s.set("tts_rate", 300)
    assert _on_disk(settings_file) == {
        "settings_version": newer, "qt_font_family": "Georgia", "tts_rate": 300,
    }


@pytest.mark.parametrize("version", ["1", 99.0, None, [99], True, False])
def test_a_version_that_is_not_an_integer_counts_as_zero(
    settings_file, old_file, step_runs, version
):
    _write(old_file, {"settings_version": version, "qt_font_family": "Georgia"})
    s = Settings()
    assert step_runs == _all_steps()
    assert s.get("qt_font_family") == DEFAULTS["qt_font_family"]
    assert type(_on_disk(settings_file)["settings_version"]) is int


@pytest.fixture
def a_new_step(monkeypatch):
    """A made-up next step: it retires a setting, and changes two others."""
    def step(data):
        if data.pop("old_switch", False):
            data["tab_width"] = 8
        for values in settings_mod._settings_and_profiles(data):
            if values.get("theme") == "onyx":
                values["theme"] = "dark"
        return ["Tabs are wider now."]

    number = SETTINGS_VERSION + 1
    monkeypatch.setattr(settings_mod, "SETTINGS_VERSION", number)
    monkeypatch.setattr(
        settings_mod, "_MIGRATIONS", (*settings_mod._MIGRATIONS, (number, step))
    )
    monkeypatch.setattr(
        settings_mod, "_LEGACY_KEYS", settings_mod._LEGACY_KEYS | {"old_switch"}
    )
    return number


def test_a_later_step_works_on_the_new_file(settings_file, a_new_step, waits):
    text = (
        "# mine\nsettings_version = 3\n\n[star]\nold_switch = true\nsomeday = 1\n"
        'qt_font_family = "Georgia"\n\n[display]\ntheme = "onyx"  # dark\n'
        '\n[star.profiles."A name"]\ntheme = "onyx"\n'
    )
    settings_file.write_bytes(text.encode("utf-8"))
    s = Settings()
    assert s.take_migration_notes() == "Tabs are wider now."
    assert s.load_error == "Unknown settings kept in settings.toml: [star] someday."
    assert settings_file.read_bytes().decode("utf-8") == (
        f"# mine\nsettings_version = {a_new_step}\n\n[star]\nsomeday = 1\n"
        'qt_font_family = "Georgia"\n\n[display]\ntheme = "dark"  # dark\ntab_width = 8\n'
        '\n[star.profiles."A name"]\ntheme = "dark"\n'
    )
    before = settings_file.read_bytes()
    again = Settings()
    assert again.migration_notes == [] and again.get("tab_width") == 8
    assert settings_file.read_bytes() == before


def test_a_step_whose_save_fails_does_not_stop_star(
    settings_file, a_new_step, monkeypatch
):
    settings_file.write_text(
        "settings_version = 3\n[star]\nold_switch = true\n", encoding="utf-8"
    )
    before = settings_file.read_bytes()

    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(settingsfile.os, "replace", refuse)
        s = Settings()  # must not raise
    assert s.get("tab_width") == 8
    assert settings_file.read_bytes() == before
    s.save()  # the next save does the whole of it
    assert _toml(settings_file) == {
        "settings_version": a_new_step, "star": {}, "display": {"tab_width": 8},
    }


def test_migration_notes_are_joined_given_once_and_never_saved(
    settings_file, old_file, monkeypatch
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
    _write(old_file, {"tts_rate": 300})
    s = Settings()
    assert "changed" not in settings_file.read_text(encoding="utf-8")
    assert s.take_migration_notes() == (
        "The first thing changed. So did another. " + MOVED
    )
    assert s.take_migration_notes() == ""


# ── Step 2: the highlight paints the word being heard ────────────────────────


def test_highlight_lead_defaults_to_the_word_being_heard(settings_file):
    assert DEFAULTS["highlight_lead_words"] == 0
    assert Settings().get("highlight_lead_words") == 0


@pytest.mark.parametrize("version", [None, 1])
def test_step_2_turns_the_old_default_lead_into_0_in_settings_and_profiles(
    settings_file, old_file, version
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
    _write(old_file, data)
    s = Settings()
    assert s.get("highlight_lead_words") == 0
    expected = {
        "old default": {"highlight_lead_words": 0, "tts_rate": 200},
        "chosen": {"highlight_lead_words": 3},
        "none": {"tts_rate": 250},
    }
    assert s.get("profiles") == expected
    assert _on_disk(settings_file)["profiles"] == expected
    assert s.migration_notes == [MOVED]  # the changelog tells this one
    assert Settings().get("highlight_lead_words") == 0


@pytest.mark.parametrize("lead", [3, -1, 2, 0])
def test_step_2_keeps_every_other_saved_lead(old_file, lead):
    _write(old_file, {"highlight_lead_words": lead})
    assert Settings().get("highlight_lead_words") == lead
    assert Settings().get("highlight_lead_words") == lead


def test_a_lead_of_1_chosen_after_step_2_is_kept(old_file):
    _write(
        old_file,
        {
            "settings_version": SETTINGS_VERSION,
            "highlight_lead_words": 1,
            "profiles": {"ahead": {"highlight_lead_words": 1}},
        },
    )
    for _start in range(2):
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
    settings_file, old_file, engine, name, version
):
    data = {"tts_backend": engine, "tts_voice": "a voice of its own"}
    if version is not None:
        data["settings_version"] = version
    _write(old_file, data)
    s = Settings()
    assert s.get("tts_backend") == "auto"
    assert s.get("tts_voice") == ""
    assert _on_disk(settings_file) == {"settings_version": SETTINGS_VERSION}
    assert s.migration_notes == [f"Engine now automatic, {name} is gone.", MOVED]
    assert name in s.migration_notes[0][:40]  # one Braille line says it all
    assert Settings().migration_notes == []  # said once, not at every start


@pytest.mark.parametrize("engine", ["auto", "espeak", "piper", "silent", "someplugin"])
def test_step_3_keeps_every_other_engine_and_its_voice(old_file, engine):
    _write(old_file, {"tts_backend": engine, "tts_voice": "kal_diphone"})
    s = Settings()
    assert s.get("tts_backend") == engine
    assert s.get("tts_voice") == "kal_diphone"
    assert s.migration_notes == [MOVED]


def test_step_3_runs_over_every_stored_profile(settings_file, old_file):
    _write(
        old_file,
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


def test_the_elevenlabs_key_does_not_reach_the_new_files(
    settings_file, data_file, old_file
):
    _write(
        old_file, {"elevenlabs_api_key": "placeholder-secret-value", "tts_rate": 300}
    )
    s = Settings()
    assert "elevenlabs_api_key" not in DEFAULTS
    assert s.get("elevenlabs_api_key") is None
    raw = settings_file.read_bytes() + data_file.read_bytes()
    assert b"elevenlabs" not in raw
    assert b"placeholder-secret-value" not in raw
    assert b"rate = 300" in raw


def test_step_3_survives_an_engine_that_is_not_a_name(old_file):
    _write(old_file, {"tts_backend": ["festival"], "tts_voice": "x"})
    s = Settings()
    assert s.get("tts_backend") == "auto"  # the default, and it is said
    assert "tts_backend" in s.load_error
    assert s.migration_notes == [MOVED]
