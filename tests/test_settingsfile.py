"""Tests for the TOML settings piece (star/settingsfile.py) by itself.

The piece knows nothing about star, so these tests use a small made-up
program's settings.  What star does with it is in tests/test_settings.py.
"""
from __future__ import annotations

import ast
import os
import random
import sys
import tomllib
from pathlib import Path

import pytest

from star import settingsfile
from star.settingsfile import EditRefused, Setting, SettingsFile, checked_edits

SETTINGS = [
    Setting("rate", "speech", "rate", 265),
    Setting("volume", "speech", "volume", 1.0),
    Setting("presets", "speech", "presets", {"slow": 150, "fast": 350}),
    Setting("theme", "display", "theme", "galaxy"),
    Setting("lines", "display", "show_lines", False),
    Setting("folders", "app", "folders", []),
    Setting("profiles", "app", "profiles", {}),
    Setting("old_switch", "app", "old_switch", None, retired=True),
]

AWKWARD = [
    "", " ", "plain", 'say "yes"', "it's", "C:\\Users\\Ada Example\\star\\new.txt",
    "two\nlines", "tab\tand\rreturn", "\x00\x01\x1f\x7f", "é ü ñ ß", "🦝 and 🐦‍⬛",
    "日本語", "a # not a comment", "[not a header]", "x = 1", "\u2028\u0085\ufeff",
    "ends with a backslash\\", '"""', "'''", "#00ffff",
]


@pytest.fixture
def waits(monkeypatch):
    """Record the waits between tries instead of sleeping."""
    slept = []
    monkeypatch.setattr(settingsfile.time, "sleep", slept.append)
    return slept


@pytest.fixture
def path(tmp_path):
    return tmp_path / "cfg" / "settings.toml"


def _file(path, text=None, version=3):
    """Return the made-up program's file, loaded, with *text* in it."""
    if text is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    f = SettingsFile(path, SETTINGS, version=version, app="reader")
    f.load()
    return f


def _only(path):
    """Return the names in the settings folder."""
    return sorted(p.name for p in path.parent.iterdir())


def test_the_piece_imports_only_the_standard_library():
    tree = ast.parse(Path(settingsfile.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import ties the piece to star"
            names = [node.module]
        else:
            continue
        for name in names:
            assert name.split(".")[0] in sys.stdlib_module_names, name


# ── The writer ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("text", AWKWARD)
def test_awkward_text_comes_back_as_it_was(text):
    line = f"{settingsfile.toml_key(text)} = {settingsfile.toml_value(text)}"
    assert "\n" not in line
    assert tomllib.loads(line) == {text: text}


@pytest.mark.parametrize(
    "value",
    [0, -1, 2**53, 1.0, 0.1, 1e22, 1e-7, -2.5, True, False, [], [1, 2.5, True, "x"],
     [["a"], []], [{"a b": 1, "c": {"d": []}}, {}]],
)
def test_values_come_back_as_they_were(value):
    back = tomllib.loads("x = " + settingsfile.toml_value(value))["x"]
    assert settingsfile.same(back, value)
    assert type(back) is type(value)


def test_tables_come_back_as_they_were():
    value = {
        "profiles": {"A name": {"rate": 200, "theme": "dark"}, "empty": {}},
        "deep": {"a": {"b": {"c.d": 1}}},
        "rate": 1,
        "nothing in it": {},
    }
    text = "\n".join(settingsfile.toml_table(("app",), value))
    assert tomllib.loads(text) == {"app": value}
    assert '[app.profiles."A name"]' in text


def test_a_setting_with_no_value_is_left_out_and_a_list_with_one_is_refused(path):
    f = _file(path)
    f.set("profiles", {"a": {"rate": None, "theme": "dark"}})
    f.set("rate", None)
    assert f.save() == []
    assert tomllib.loads(path.read_text(encoding="utf-8")) == {
        "settings_version": 3, "app": {"profiles": {"a": {"theme": "dark"}}},
    }
    with pytest.raises(ValueError):
        f.set("folders", ["x", None])
    with pytest.raises(ValueError):
        f.set("theme", "half a pair \ud83d")


def test_true_is_not_one():
    assert not settingsfile.same(True, 1)
    assert not settingsfile.same({"a": [1]}, {"a": [True]})
    assert settingsfile.same(1, 1.0)
    assert not settingsfile.right_kind(True, 1)
    assert not settingsfile.right_kind(1, True)
    assert settingsfile.right_kind(1, 1.0)
    assert not settingsfile.right_kind(1.0, 1)


# ── The line editor ──────────────────────────────────────────────────────────

WRITTEN = """\
# My reading setup
settings_version = 3

[display]
show_lines = true
theme = "onyx"   # easy on the eyes

# for email
[speech]
rate=300# brisk
mystery = [ 1,   # odd
  2 ]

[other]
"a key" = 1979-05-27
"""


def test_a_change_leaves_every_other_byte(path):
    f = _file(path, WRITTEN)
    f.set("rate", 310)
    f.set("theme", "dark")
    assert f.save() == []
    assert path.read_bytes().decode("utf-8") == WRITTEN.replace(
        "rate=300#", "rate=310#"
    ).replace('"onyx"   #', '"dark"   #')
    assert _only(path) == ["settings.toml"]


def test_a_byte_order_mark_and_windows_line_endings_stay(path):
    data = b"\xef\xbb\xbf" + WRITTEN.replace("\n", "\r\n").encode("utf-8")
    f = _file(path, data)
    assert f.get("rate") == (300, True)
    f.set("rate", 310)
    f.set("volume", 0.5)
    assert f.save() == []
    after = path.read_bytes()
    assert after.startswith(b"\xef\xbb\xbf# My reading setup\r\n")
    assert after.count(b"\n") == after.count(b"\r\n")
    assert after == data.replace(b"=300#", b"=310#").replace(
        b"  2 ]\r\n", b"  2 ]\r\nvolume = 0.5\r\n"
    )


@pytest.mark.parametrize(
    "old",
    [
        '[\n  "one", # first\n  "two",\n]',
        '[ """\n[speech]\nrate = 1\n""" ]',
        "[ '''\n# x = '''  ,\n\n 'b' ]",
    ],
)
def test_a_value_over_several_lines_is_replaced(path, old):
    text = f"[app]\nfolders = {old}  # where\nkeep = 1\n\n[speech]\nrate = 300\n"
    f = _file(path, "settings_version = 3\n" + text)
    f.set("folders", ["three"])
    assert f.save() == []
    assert path.read_text(encoding="utf-8") == (
        'settings_version = 3\n[app]\nfolders = ["three"]  # where\nkeep = 1\n\n'
        "[speech]\nrate = 300\n"
    )


def test_a_new_setting_goes_in_its_section(path):
    f = _file(path, WRITTEN)
    f.set("volume", 0.5)
    f.set("folders", ["/a"])
    f.set("presets", {"slow": 100, "fast": 350})
    assert f.save() == []
    assert path.read_text(encoding="utf-8") == WRITTEN.replace(
        "  2 ]\n",
        "  2 ]\nvolume = 0.5\n\n[speech.presets]\nslow = 100\n",
    ) + '\n[app]\nfolders = ["/a"]\n'


def test_a_file_without_a_last_line_ending_is_added_to(path):
    f = _file(path, "settings_version = 3\n[speech]\nrate = 300")
    f.set("volume", 0.5)
    f.set("theme", "dark")
    assert f.save() == []
    assert path.read_text(encoding="utf-8") == (
        "settings_version = 3\n[speech]\nrate = 300\nvolume = 0.5\n"
        '\n[display]\ntheme = "dark"\n'
    )


@pytest.mark.parametrize(
    "text",
    [
        "speech.rate = 300\nspeech.presets.slow = 100\nunknown = 1\n",
        "[speech]\npresets = { slow = 100 }\nrate = 300\nunknown = 1\n",
        "[speech]\npresets.slow = 100\nrate = 300\nunknown = 1\n",
        "[speech.presets]\n# mine\nslow = 100\n\n[speech]\nrate = 300\nunknown = 1\n",
        '["speech"]\n"rate" = 300\n[ speech . presets ]\nslow = 100\n[x]\nunknown = 1\n',
    ],
    ids=["dotted-top", "inline", "dotted", "sub-table-first", "quoted"],
)
def test_other_ways_to_write_the_same_settings_can_be_edited(path, text):
    before = tomllib.loads(text)
    f = _file(path, "settings_version = 3\n" + text)
    assert f.get("presets") == ({"slow": 100, "fast": 350}, True)
    f.set("presets", {"slow": 120, "fast": 400})
    f.set("rate", 310)
    f.set("volume", 0.5)
    assert f.save() == []
    after = tomllib.loads(path.read_text(encoding="utf-8"))
    assert after.pop("settings_version") == 3
    assert after.pop("speech") == {
        **before.pop("speech"),
        "presets": {"slow": 120, "fast": 400}, "rate": 310, "volume": 0.5,
    }
    assert after == before


def test_rewriting_a_table_again_and_again_does_not_grow_the_file(path):
    f = _file(path, WRITTEN + "\n# my sets\n[app.profiles.a]\n# inside\nx = 1\n\n[last]\ny = 2\n")
    sizes = set()
    for turn in range(4):
        f.set("profiles", {"a": {"x": turn + 2}, "b c": {"x": 1}})
        assert f.save() == []
        text = path.read_text(encoding="utf-8")
        sizes.add(len(text))
        assert text.startswith(WRITTEN + "\n# my sets\n# inside\n[app.profiles.a]\n")
        assert text.endswith('\n[app.profiles."b c"]\nx = 1\n\n[last]\ny = 2\n')
    assert len(sizes) == 1


def test_an_empty_table_is_written_when_it_was_emptied(path):
    f = _file(path, 'settings_version = 3\n[app.profiles.a]\nx = 1\n')
    f.set("profiles", {})
    assert f.save() == []
    assert path.read_text(encoding="utf-8") == "settings_version = 3\n\n[app.profiles]\n"
    assert _file(path).get("profiles") == ({}, True)


def test_an_edit_that_would_change_anything_else_is_refused(path, monkeypatch):
    f = _file(path, WRITTEN)
    real = settingsfile.edit
    f.set("rate", 310)
    with monkeypatch.context() as patch:
        patch.setattr(
            settingsfile, "edit", lambda *a: real(*a).replace('"a key"', '"b key"')
        )
        (problem,) = f.save()
    assert problem == "Could not save settings.toml."
    assert problem.kind == "not saved" and "something else" in problem.reason
    assert path.read_text(encoding="utf-8") == WRITTEN
    assert f.save() == []  # the change was kept for the next save
    assert _file(path).get("rate") == (310, True)


def test_a_section_that_is_not_one_is_refused():
    with pytest.raises(EditRefused):
        checked_edits("speech = 5\n", [(("speech", "rate"), 1)])
    with pytest.raises(EditRefused):
        checked_edits("speech = { volume = 1 }\n", [(("speech", "rate"), 1)])


def test_many_random_edits_change_only_what_was_asked():
    """Whatever the order of edits, the file reads back as the plain values."""
    dice = random.Random(20270102)
    text = WRITTEN
    wanted = tomllib.loads(text)
    places = [("speech", "rate"), ("speech", "presets"), ("display", "theme"),
              ("app", "profiles"), ("app", "folders"), ("new", "thing")]
    for _turn in range(300):
        section, name = dice.choice(places)
        value = dice.choice([
            None, 5, 1.5, False, dice.choice(AWKWARD), [dice.choice(AWKWARD)], {},
            {dice.choice(AWKWARD): 1, "t": {dice.choice(AWKWARD): "x"}},
        ])
        text = checked_edits(text, [((section, name), value)])
        if value is None:
            wanted.get(section, {}).pop(name, None)
        else:
            wanted.setdefault(section, {})[name] = value
        got = tomllib.loads(text)
        assert {k: v for k, v in got.items() if v != {}} == {
            k: v for k, v in wanted.items() if v != {}
        }
    for kept in ("# My reading setup", "# for email", "# odd", '"a key" = 1979-05-27'):
        assert kept in text


# ── The seven operations ─────────────────────────────────────────────────────


def test_get_says_whether_it_is_set_and_reset_takes_the_line_out(path):
    f = _file(path, WRITTEN)
    assert f.get("rate") == (300, True)
    assert f.get("volume") == (1.0, False)
    f.reset("rate")
    assert f.get("rate") == (265, False)
    assert f.save() == []
    assert path.read_text(encoding="utf-8") == WRITTEN.replace("rate=300# brisk\n", "")
    f.set("rate", 265)  # the default already: nothing to write
    assert f.save() == []
    assert "rate" not in path.read_text(encoding="utf-8")


def test_a_value_changed_to_the_default_is_written(path):
    f = _file(path, WRITTEN)
    f.set("rate", 265)
    f.save()
    assert "rate=265# brisk\n" in path.read_text(encoding="utf-8")


def test_set_refuses_the_wrong_kind(path):
    f = _file(path)
    for key, value in [("rate", "fast"), ("rate", True), ("rate", 1.5),
                       ("lines", 1), ("theme", 5), ("folders", {}), ("profiles", [])]:
        with pytest.raises(ValueError):
            f.set(key, value)
    assert f.save() == [] and not path.exists()
    f.set("rate", 300.0)
    f.set("volume", 2)
    assert (f.get("rate"), f.get("volume")) == ((300, True), (2, True))


def test_describe(path):
    told = _file(path).describe("lines")
    assert (told.file, told.section, told.name) == ("settings.toml", "display", "show_lines")
    assert (told.old_name, told.kind, told.default) == ("lines", "true or false", False)
    assert told.allowed == () and told.help == ""


def test_nothing_is_written_when_nothing_changed(path, monkeypatch):
    f = _file(path, WRITTEN)
    monkeypatch.setattr(settingsfile, "write_safely", None)  # a call would raise
    f.set("rate", 300)
    f.set("theme", "onyx")
    f.reset("volume")
    assert f.save() == []


def test_a_file_made_by_the_first_save(path):
    f = _file(path)
    f.set("theme", "dark")
    assert f.save() == []
    assert path.read_text(encoding="utf-8") == (
        'settings_version = 3\n\n[display]\ntheme = "dark"\n'
    )


def test_a_file_damaged_while_the_program_runs_is_not_written_over(path):
    f = _file(path, WRITTEN)
    path.write_text("[speech\n", encoding="utf-8")
    f.set("rate", 310)
    (problem,) = f.save()
    assert problem.kind == "not saved"
    assert path.read_text(encoding="utf-8") == "[speech\n"
    path.write_text(WRITTEN, encoding="utf-8", newline="\n")  # fixed by hand
    assert f.save() == []
    assert "rate=310#" in path.read_text(encoding="utf-8")


def test_a_held_file_is_tried_five_times_in_half_a_second(path, monkeypatch, waits):
    f = _file(path, WRITTEN)
    tries = []

    def held(*_args):
        tries.append(1)
        raise PermissionError("held")

    monkeypatch.setattr(settingsfile.os, "replace", held)
    f.set("rate", 310)
    assert [p.kind for p in f.save()] == ["not saved"]
    assert len(tries) == 5 and sum(waits) == pytest.approx(0.5)
    assert _only(path) == ["settings.toml"]  # no temporary file left
    assert path.read_text(encoding="utf-8") == WRITTEN


def test_a_retired_setting_is_read_only_from_an_older_file(path):
    text = "settings_version = {}\n[app]\nold_switch = true\n"
    f = _file(path, text.format(2))
    values, problems = f.load()
    assert values["old_switch"] is True and problems == []
    assert f.version == 2
    f.reset("old_switch")
    f.raise_version()
    assert f.save() == []
    assert path.read_text(encoding="utf-8") == "settings_version = 3\n[app]\n"

    values, problems = _file(path, text.format(3)).load()
    assert "old_switch" not in values
    assert problems == ["Unknown settings kept in settings.toml: [app] old_switch."]


@pytest.mark.parametrize("failing", [0, 1])
def test_a_conversion_swaps_all_its_files_in_or_none(path, monkeypatch, failing):
    """A swap that fails takes back the one before it."""
    f = _file(path)
    other = path.with_name("other.json")
    real = os.replace
    swapped = []

    def replace(src, dst):
        if Path(dst) in (path, other):
            if len(swapped) == failing:
                raise OSError("disk full")
            swapped.append(dst)
        real(src, dst)

    values = {"rate": 300, "profiles": {"a": {"x": 1}}}
    beside = [(other, b"[]", lambda back: back == b"[]")]
    with monkeypatch.context() as patch:
        patch.setattr(settingsfile.os, "replace", replace)
        (problem,) = f.convert(values, beside=beside)
    assert problem.kind == "not converted"
    assert _only(path) == []

    assert f.convert(values, beside=beside, always=["theme"]) == []
    assert _only(path) == ["other.json", "settings.toml"]
    assert path.read_text(encoding="utf-8") == (
        "settings_version = 3\n\n[speech]\nrate = 300\n\n"
        '[display]\ntheme = "galaxy"\n\n[app.profiles.a]\nx = 1\n'
    )
    assert f.get("rate") == (300, True) and f.get("volume") == (1.0, False)
