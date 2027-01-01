"""Direct unit tests for :mod:`star.tts`.

``tts.py`` is the largest module in the project (the multi-backend speech
engine) and had **zero** direct tests: it was only ever exercised incidentally
through higher-level code paths.  This module pins the parts that are pure and
deterministic — and therefore testable without a sound card or a real speech
engine:

* the timestamped-subtitle pipeline (``_build_subtitle_cues`` /
  ``_format_subtitles`` / ``_fmt_subtitle_time`` / ``_generate_subtitles``),
* the WAV helpers (``_wav_duration_seconds`` / ``_apply_wav_adjustments`` /
  ``_convert_audio_format``),
* backend-local logic that needs no native library: Piper model resolution,
  eSpeak chunking, the WAV player command, DECtalk voice/markup mapping, and
* :class:`TTSManager` backend selection and default-voice resolution.

The real engine backends are **never constructed** here.  Several of them load
a native library or spin up a COM/SAPI engine in ``__init__`` (e.g.
``Pyttsx3Backend._probe`` creates a real engine), which is both non-deterministic
and unsafe under CI.  Selection tests substitute lightweight fakes so the
ordering contract is verified without touching any real engine.
"""
import struct
import sys
import wave

import pytest

from star import tts
from star.plugins import override_plugins
from star.settings import Settings


# ── helpers ─────────────────────────────────────────────────────────────────


def _write_wav(path, *, seconds=1.0, rate=8000, samples=None, sampwidth=2,
               nchannels=1):
    """Write a minimal mono PCM WAV and return its path (as ``str``)."""
    nframes = int(seconds * rate)
    if samples is None:
        samples = [0] * nframes
    if sampwidth == 2:
        frames = struct.pack(f"<{len(samples)}h", *samples)
    else:  # 8-bit unsigned
        frames = struct.pack(f"<{len(samples)}B", *samples)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(nchannels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(rate)
        wf.writeframes(frames)
    return str(path)


def _read_samples(path):
    with wave.open(str(path), "rb") as wf:
        params = wf.getparams()
        frames = wf.readframes(params.nframes)
    return list(struct.unpack(f"<{len(frames) // 2}h", frames))


# ============================================================================
# _fmt_subtitle_time
# ============================================================================


def test_fmt_subtitle_time_srt_uses_comma():
    assert tts._fmt_subtitle_time(0.0) == "00:00:00,000"


def test_fmt_subtitle_time_vtt_uses_dot():
    assert tts._fmt_subtitle_time(1.5, vtt=True) == "00:00:01.500"


def test_fmt_subtitle_time_hours_minutes_seconds():
    # 1h 1m 1.25s
    assert tts._fmt_subtitle_time(3661.25) == "01:01:01,250"


def test_fmt_subtitle_time_clamps_negative_to_zero():
    assert tts._fmt_subtitle_time(-5.0) == "00:00:00,000"


# ============================================================================
# _wav_duration_seconds
# ============================================================================


def test_wav_duration_seconds_reads_real_file(tmp_path):
    p = _write_wav(tmp_path / "a.wav", seconds=2.0, rate=8000)
    assert tts._wav_duration_seconds(p) == pytest.approx(2.0)


def test_wav_duration_seconds_missing_file_returns_zero(tmp_path):
    assert tts._wav_duration_seconds(str(tmp_path / "nope.wav")) == 0.0


def test_wav_duration_seconds_non_wav_returns_zero(tmp_path):
    junk = tmp_path / "junk.wav"
    junk.write_bytes(b"not a wav file")
    assert tts._wav_duration_seconds(str(junk)) == 0.0


# ============================================================================
# _apply_wav_adjustments
# ============================================================================


def test_apply_wav_adjustments_scales_amplitude(tmp_path):
    p = _write_wav(tmp_path / "s.wav", samples=[100, -200, 300, -400])
    tts._apply_wav_adjustments(p, 0.5)
    assert _read_samples(p) == [50, -100, 150, -200]


def test_apply_wav_adjustments_clamps_to_int16_range(tmp_path):
    p = _write_wav(tmp_path / "s.wav", samples=[20000, -20000])
    tts._apply_wav_adjustments(p, 4.0)  # would overflow int16
    assert _read_samples(p) == [32767, -32768]


def test_apply_wav_adjustments_volume_one_is_identity(tmp_path):
    p = _write_wav(tmp_path / "s.wav", samples=[1, 2, 3, -3, -2, -1])
    tts._apply_wav_adjustments(p, 1.0)
    assert _read_samples(p) == [1, 2, 3, -3, -2, -1]


def test_apply_wav_adjustments_ignores_non_16bit(tmp_path):
    # 8-bit PCM is left untouched (the function only scales 16-bit).
    p = _write_wav(tmp_path / "s8.wav", samples=[10, 20, 30], sampwidth=1)
    tts._apply_wav_adjustments(p, 0.5)
    with wave.open(p, "rb") as wf:
        assert wf.getsampwidth() == 1
        assert list(wf.readframes(wf.getnframes())) == [10, 20, 30]


# ============================================================================
# _build_subtitle_cues
# ============================================================================


def test_build_subtitle_cues_empty_text():
    assert tts._build_subtitle_cues("", 10.0) == []


def test_build_subtitle_cues_zero_duration():
    assert tts._build_subtitle_cues("hello world", 0.0) == []


def test_build_subtitle_cues_word_level_one_cue_per_token():
    cues = tts._build_subtitle_cues("alpha beta gamma", 9.0, word_level=True)
    assert [c[2] for c in cues] == ["alpha", "beta", "gamma"]


def test_build_subtitle_cues_times_monotonic_and_span_duration():
    cues = tts._build_subtitle_cues("one two three four", 12.0, word_level=True)
    starts = [c[0] for c in cues]
    ends = [c[1] for c in cues]
    assert starts == sorted(starts)
    assert cues[0][0] == pytest.approx(0.0)
    assert ends[-1] == pytest.approx(12.0)
    # each cue ends no later than the next one starts
    for i in range(len(cues) - 1):
        assert ends[i] == pytest.approx(starts[i + 1])


def test_build_subtitle_cues_breaks_at_sentence_boundary():
    cues = tts._build_subtitle_cues("Hello world. Goodbye now.", 10.0)
    assert [c[2] for c in cues] == ["Hello world.", "Goodbye now."]


def test_build_subtitle_cues_respects_max_words():
    text = " ".join(f"w{i}" for i in range(30))
    cues = tts._build_subtitle_cues(text, 30.0, max_words=5)
    # every caption line is at most max_words tokens
    assert all(len(c[2].split()) <= 5 for c in cues)
    # all words are accounted for, in order
    assert " ".join(c[2] for c in cues) == text


# ============================================================================
# _format_subtitles
# ============================================================================


def test_format_subtitles_srt_structure():
    out = tts._format_subtitles([(0.0, 1.0, "hi"), (1.0, 2.0, "there")], "srt")
    lines = out.strip().splitlines()
    assert lines[0] == "1"
    assert "-->" in lines[1] and "," in lines[1]
    assert lines[2] == "hi"
    assert "2" in lines
    assert out.endswith("\n")


def test_format_subtitles_vtt_header_and_dot_separator():
    out = tts._format_subtitles([(0.0, 1.0, "hi")], "vtt")
    assert out.startswith("WEBVTT")
    assert "." in out.splitlines()[2]  # timestamp line uses a dot
    # VTT cues are not numbered
    assert "\n1\n" not in out


def test_format_subtitles_nudges_zero_length_cue():
    # end <= start must be pushed out so players accept the cue.
    out = tts._format_subtitles([(5.0, 5.0, "x")], "srt")
    assert "00:00:05,000 --> 00:00:05,050" in out


# ============================================================================
# _generate_subtitles
# ============================================================================


def test_generate_subtitles_produces_srt(tmp_path):
    wav = _write_wav(tmp_path / "g.wav", seconds=3.0)
    out = tts._generate_subtitles("Hello world. Goodbye now.", wav, "srt")
    assert "-->" in out
    assert "Hello world." in out


def test_generate_subtitles_empty_text_returns_empty(tmp_path):
    wav = _write_wav(tmp_path / "g.wav", seconds=3.0)
    assert tts._generate_subtitles("", wav, "srt") == ""


def test_generate_subtitles_no_duration_returns_empty(tmp_path):
    # A missing WAV gives 0.0 duration, so no cues can be timed.
    assert tts._generate_subtitles("hi there", str(tmp_path / "x.wav")) == ""


# ============================================================================
# ESpeakLibBackend._chunk_offsets  (static; no library needed)
# ============================================================================


def test_chunk_offsets_offsets_point_into_source():
    text = "First sentence. Second sentence! Third?"
    chunks = tts.ESpeakLibBackend._chunk_offsets(text)
    for chunk, off in chunks:
        assert text[off:off + len(chunk)] == chunk


def test_chunk_offsets_splits_overlong_sentence_at_whitespace():
    text = "word " * 50  # 250 chars, one "sentence", no terminal punctuation
    chunks = tts.ESpeakLibBackend._chunk_offsets(text.strip(), max_len=40)
    assert len(chunks) > 1
    assert all(len(c) <= 40 for c, _ in chunks)


def test_chunk_offsets_empty_text_falls_back():
    assert tts.ESpeakLibBackend._chunk_offsets("") == [("", 0)]


def test_chunk_offsets_concatenation_preserves_visible_text():
    text = "Alpha beta. Gamma delta epsilon."
    chunks = tts.ESpeakLibBackend._chunk_offsets(text)
    # joining the chunks reconstructs the non-whitespace content in order
    assert "".join(c for c, _ in chunks).split() == text.split()


# ============================================================================
# ESpeakLibBackend._event_span  (static; no library needed)
#
# libespeak-ng reports a WORD event's text_position as a one-based CHARACTER
# (code point) position and its length in characters, even though the text
# goes in as UTF-8 bytes.  The vectors below are the engine's own events,
# recorded live from eSpeak NG 1.52.0 (synchronous output, espeakCHARS_UTF8).
# The 0.1.29 byte remap assumed bytes and moved the highlight one character
# left for every multibyte character earlier in the chunk.
# ============================================================================


def _spoken(chunk, events):
    out = []
    for pos, length in events:
        start, n = tts.ESpeakLibBackend._event_span(len(chunk), pos, length)
        out.append(chunk[start:start + n])
    return out


def test_event_span_ascii_words():
    assert _spoken("Alpha beta gamma.", [(1, 5), (7, 4), (12, 5)]) == [
        "Alpha", "beta", "gamma",
    ]


def test_event_span_after_a_two_byte_character():
    """"café word": the engine puts "word" at 6, its character position.
    Read as a byte position (the old remap) it landed on the space before."""
    assert _spoken("café word", [(1, 4), (6, 4)]) == ["café", "word"]


def test_event_span_after_three_byte_ideographs():
    """Three CJK ideographs then "test": the engine says 5 (bytes would be 11)."""
    assert _spoken("日本語 test", [(5, 4)]) == ["test"]


def test_event_span_lengths_are_characters():
    assert _spoken(
        "naïve façade résumé end", [(1, 5), (7, 6), (14, 6), (21, 3)]
    ) == ["naïve", "façade", "résumé", "end"]


def test_event_span_after_an_astral_character():
    """An emoji above U+FFFF counts as one code point."""
    assert _spoken("a 🎧 emoji", [(1, 1), (3, 1), (5, 5)]) == ["a", "🎧", "emoji"]


def test_event_span_clamps_to_the_chunk():
    span = tts.ESpeakLibBackend._event_span
    assert span(9, 0, 4) == (0, 4)     # position 0 or below starts the chunk
    assert span(9, 7, 10) == (6, 3)    # a length past the end is cut
    assert span(9, 40, 4) == (9, 0)    # a position past the end is empty
    assert span(9, 3, -2) == (2, 0)    # a negative length is empty


# ============================================================================
# PiperBackend model resolution
# ============================================================================


def test_resolve_model_accepts_existing_onnx(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPER_MODEL", raising=False)
    model = tmp_path / "voice.onnx"
    model.write_bytes(b"x")
    assert tts.PiperBackend._resolve_model(str(model)) == str(model)


def test_resolve_model_ignores_non_onnx_voice(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPER_MODEL", raising=False)
    monkeypatch.setattr(tts.piper, "_piper_voice_dirs", lambda: [])
    assert tts.PiperBackend._resolve_model("not-a-model.txt") == ""


def test_resolve_model_uses_piper_model_env(tmp_path, monkeypatch):
    model = tmp_path / "env.onnx"
    model.write_bytes(b"x")
    monkeypatch.setenv("PIPER_MODEL", str(model))
    assert tts.PiperBackend._resolve_model("") == str(model)


def test_resolve_model_scans_voice_dirs(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPER_MODEL", raising=False)
    (tmp_path / "found.onnx").write_bytes(b"x")
    monkeypatch.setattr(tts.piper, "_piper_voice_dirs", lambda: [tmp_path])
    assert tts.PiperBackend._resolve_model("") == str(tmp_path / "found.onnx")


def test_resolve_model_returns_empty_when_nothing_found(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPER_MODEL", raising=False)
    monkeypatch.setattr(tts.piper, "_piper_voice_dirs", lambda: [tmp_path])
    assert tts.PiperBackend._resolve_model("") == ""


def test_piper_voice_dirs_includes_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPER_VOICE_DIR", str(tmp_path))
    dirs = tts._piper_voice_dirs()
    assert tmp_path in dirs
    # the env override is searched first
    assert dirs[0] == tmp_path


def test_piper_length_scale_clamped(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPER_MODEL", raising=False)
    monkeypatch.setattr(tts.piper, "_piper_voice_dirs", lambda: [])
    assert tts.PiperBackend(rate=265)._length_scale() == pytest.approx(1.0)
    assert tts.PiperBackend(rate=10_000)._length_scale() == pytest.approx(0.4)
    assert tts.PiperBackend(rate=1)._length_scale() == pytest.approx(2.5)


def test_piper_config_for_finds_sidecar(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPER_MODEL", raising=False)
    monkeypatch.setattr(tts.piper, "_piper_voice_dirs", lambda: [])
    model = tmp_path / "v.onnx"
    model.write_bytes(b"x")
    backend = tts.PiperBackend()
    assert backend._config_for(str(model)) is None
    (tmp_path / "v.onnx.json").write_text("{}")
    assert backend._config_for(str(model)) == str(model) + ".json"


# ============================================================================
# player_cmd  (platform-dependent; nothing here starts a player)
# ============================================================================


def test_player_cmd_windows(monkeypatch):
    monkeypatch.setattr(tts.sys, "platform", "win32")
    cmd = tts.player_cmd("C:\\tmp\\a.wav")
    assert cmd[0] == "powershell"
    assert any("a.wav" in part for part in cmd)


def test_player_cmd_macos(monkeypatch):
    monkeypatch.setattr(tts.sys, "platform", "darwin")
    assert tts.player_cmd("/tmp/a.wav") == ["afplay", "/tmp/a.wav"]


def test_player_cmd_linux_prefers_available_player(monkeypatch):
    monkeypatch.setattr(tts.sys, "platform", "linux")
    monkeypatch.setattr(tts.shutil, "which", lambda p: "/usr/bin/aplay" if p == "aplay" else None)
    assert tts.player_cmd("/tmp/a.wav") == ["aplay", "/tmp/a.wav"]


def test_player_cmd_linux_ffplay_gets_flags(monkeypatch):
    monkeypatch.setattr(tts.sys, "platform", "linux")
    monkeypatch.setattr(tts.shutil, "which", lambda p: "/usr/bin/ffplay" if p == "ffplay" else None)
    assert tts.player_cmd("/tmp/a.wav") == [
        "ffplay", "-nodisp", "-autoexit", "/tmp/a.wav"
    ]


def test_player_cmd_linux_none_when_no_player(monkeypatch):
    monkeypatch.setattr(tts.sys, "platform", "linux")
    monkeypatch.setattr(tts.shutil, "which", lambda p: None)
    assert tts.player_cmd("/tmp/a.wav") is None


class _SyncThread:
    """threading.Thread stand-in that runs its target inside start()."""

    def __init__(self, target, daemon=None):
        self._target = target

    def start(self):
        self._target()


@pytest.mark.parametrize("player", ["paplay", None])
def test_piper_plays_its_wav_with_the_shared_player(tmp_path, monkeypatch, player):
    """Piper hands the file it made to player_cmd's player, waits for it and
    reports done; with no player it still reports done.  The process start is
    a stub, so nothing plays."""
    model = tmp_path / "voice.onnx"
    model.write_bytes(b"model")
    monkeypatch.setattr(tts.sys, "platform", "linux")
    monkeypatch.setattr(tts.shutil, "which", lambda p: p if p == player else None)
    monkeypatch.setattr(tts.piper.threading, "Thread", _SyncThread)
    made, started, done = [], [], []

    class _Player:
        def __init__(self, cmd, **_kwargs):
            assert made and made[0] == cmd[-1]  # the file exists by now
            started.append(cmd)

        def wait(self):
            started.append("waited")

    monkeypatch.setattr(tts.piper.subprocess, "Popen", _Player)
    backend = tts.PiperBackend(voice=str(model))
    backend._bin = "piper"
    monkeypatch.setattr(backend, "_synth", lambda _text, wav: made.append(wav))
    backend.speak("Hello.", on_done=lambda: done.append(True))
    assert started == ([[player, made[0]], "waited"] if player else [])
    assert done == [True]
    assert backend.speaking is False


# ============================================================================
# DECtalkDLLBackend voice + markup mapping  (no DLL loaded)
# ============================================================================


@pytest.fixture
def dectalk(monkeypatch):
    # __init__ would otherwise try to load DECtalk.dll; neutralise it so the
    # pure name/markup logic can be tested with no native dependency.
    monkeypatch.setattr(tts.DECtalkDLLBackend, "_load_library", classmethod(lambda cls: None))
    return tts.DECtalkDLLBackend


def test_voice_letter_known_names(dectalk):
    assert dectalk(voice="Paul")._voice_letter() == "p"
    assert dectalk(voice="Betty")._voice_letter() == "b"
    assert dectalk(voice="Harry")._voice_letter() == "h"


def test_voice_letter_accepts_single_letter_code(dectalk):
    assert dectalk(voice="h")._voice_letter() == "h"


def test_voice_letter_unknown_falls_back_to_paul(dectalk):
    assert dectalk(voice="SAPI_SomeRandomVoice")._voice_letter() == "p"
    # empty voice is normalised to Paul in __init__
    assert dectalk(voice="")._voice_letter() == "p"


def test_markup_embeds_voice_and_rate(dectalk):
    assert dectalk(rate=200, voice="Betty")._markup("Hello") == b"[:nb][:rate 200]Hello"


def test_markup_clamps_rate(dectalk):
    assert dectalk(rate=5, voice="Paul")._markup("x") == b"[:np][:rate 75]x"
    assert dectalk(rate=9999, voice="Paul")._markup("x") == b"[:np][:rate 650]x"


def test_dectalk_list_voices_has_nine(dectalk):
    voices = dectalk(voice="Paul").list_voices()
    assert len(voices) == 9
    assert all({"id", "name", "lang"} <= set(v) for v in voices)


# ============================================================================
# _convert_audio_format
# ============================================================================


def test_convert_audio_format_wav_is_copy(tmp_path):
    src = _write_wav(tmp_path / "in.wav", samples=[1, 2, 3])
    dest = tmp_path / "out.wav"
    tts._convert_audio_format(src, str(dest))
    assert dest.exists()
    assert dest.read_bytes() == (tmp_path / "in.wav").read_bytes()


def test_convert_audio_format_no_tool_raises(tmp_path, monkeypatch):
    src = _write_wav(tmp_path / "in.wav")
    # No ffmpeg (bundled or on PATH) and no importable pydub.
    monkeypatch.setattr(tts.shutil, "which", lambda _name: None)
    monkeypatch.setattr(tts.audio, "_FFMPEG_BUNDLED", tmp_path / "nonexistent-ffmpeg")
    monkeypatch.setitem(sys.modules, "pydub", None)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        tts._convert_audio_format(src, str(tmp_path / "out.mp3"))


def test_convert_audio_format_uses_ffmpeg(tmp_path, monkeypatch):
    src = _write_wav(tmp_path / "in.wav")
    dest = tmp_path / "out.mp3"
    monkeypatch.setattr(tts.shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(tts.audio, "_FFMPEG_BUNDLED", tmp_path / "nonexistent")
    calls = {}

    class _Result:
        returncode = 0
        stderr = b""

    def _fake_run(cmd, *a, **k):
        calls["cmd"] = cmd
        return _Result()

    monkeypatch.setattr(tts.subprocess, "run", _fake_run)
    tts._convert_audio_format(src, str(dest))
    assert calls["cmd"][0] == "/usr/bin/ffmpeg"
    assert str(dest) == calls["cmd"][-1]
    assert "libmp3lame" in calls["cmd"]


def test_convert_audio_format_ffmpeg_failure_raises(tmp_path, monkeypatch):
    src = _write_wav(tmp_path / "in.wav")
    monkeypatch.setattr(tts.shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(tts.audio, "_FFMPEG_BUNDLED", tmp_path / "nonexistent")

    class _Result:
        returncode = 1
        stderr = b"boom"

    monkeypatch.setattr(tts.subprocess, "run", lambda *a, **k: _Result())
    with pytest.raises(RuntimeError, match="ffmpeg conversion failed"):
        tts._convert_audio_format(src, str(tmp_path / "out.ogg"))


# ============================================================================
# Base contract: TTSBackend / SilentBackend
# ============================================================================


class _MinimalBackend(tts.TTSBackend):
    """Concrete backend implementing only the three required abstract methods,
    so the base class's optional no-op defaults can be exercised now that
    TTSBackend itself is an ABC and can no longer be instantiated."""

    name = "minimal"

    def available(self):
        return False

    def speak(self, text, on_word=None, on_done=None):
        if on_done:
            on_done()

    def stop(self):
        pass


def test_base_backend_is_abstract():
    # available/speak/stop are abstract — the bare base cannot be instantiated.
    with pytest.raises(TypeError):
        tts.TTSBackend()


def test_base_backend_optional_defaults_are_inert():
    b = _MinimalBackend()
    assert b.available() is False
    assert b.speaking is False
    assert b.list_voices() == []
    # no-op setters never raise
    b.set_rate(100)
    b.set_volume(0.5)
    b.set_voice("x")
    b.stop()


def test_silent_backend_speak_calls_on_done():
    done = []
    tts.SilentBackend().speak("hi", on_done=lambda: done.append(True))
    assert done == [True]


def test_base_backend_export_raises():
    with pytest.raises(RuntimeError, match="does not support audio file export"):
        _MinimalBackend().export_to_wav("hi", "out.wav")


def test_silent_backend_is_available():
    b = tts.SilentBackend()
    assert b.available() is True
    assert b.name == "silent"


# ============================================================================
# TTSManager — backend selection (with fake backends, no real engines)
# ============================================================================


def _fake_backend_cls(real_name, public_name, priority):
    """Build a lightweight stand-in for a real backend class.

    Availability is read from the class attribute ``_avail`` so a test can flip
    a single backend on/off without constructing any real engine.  ``priority``
    mirrors the real built-in so registry ordering — and thus auto-selection —
    matches production.
    """

    class _Fake(tts.TTSBackend):
        name = public_name
        _avail = False

        def __init__(self, *args, **kwargs):
            self.init_args = args
            self.init_kwargs = kwargs
            self.rate = self.volume = self.voice_set = None

        def available(self):
            return type(self)._avail

        def speak(self, text, on_word=None, on_done=None):
            if on_done:
                on_done()

        def stop(self):
            pass

        def set_rate(self, wpm):
            self.rate = wpm

        def set_volume(self, vol):
            self.volume = vol

        def set_voice(self, voice_id):
            self.voice_set = voice_id

        def list_voices(self):
            return []

    _Fake.__name__ = real_name
    _Fake.priority = priority
    return _Fake


# (real class attribute on tts → (public .name, priority)) for every backend
# selection may construct.  ESpeakLib/ESpeak share name "espeak"; the two DECtalk
# share "dectalk" — that mirrors the real module, where priority decides which
# implementation of a shared-name engine is tried first.
_BACKENDS = {
    "DECtalkDLLBackend": ("dectalk", 25),
    "Pyttsx3Backend": ("pyttsx3", 20),
    "AppleSayBackend": ("applesay", 15),
    "EloquenceBackend": ("eloquence", 18),
    "QtSpeechBackend": ("qtspeech", 35),
    "ESpeakLibBackend": ("espeak", 40),
    "ESpeakBackend": ("espeak", 50),
    "DECtalkBackend": ("dectalk", 70),
    "PiperBackend": ("piper", 100),
}


@pytest.fixture
def fake_backends():
    """Replace every selectable backend with a controllable fake.

    Injects the fakes through the plugin registry (``override_plugins``) — the
    same path TTSManager now uses for discovery — so no real engine is ever
    constructed.  Returns the mapping ``{class_name: fake_class}`` so a test can
    mark one available via ``fakes["PiperBackend"]._avail = True``.
    """
    fakes = {
        real_name: _fake_backend_cls(real_name, public, prio)
        for real_name, (public, prio) in _BACKENDS.items()
    }
    with override_plugins(backends=list(fakes.values())):
        yield fakes


def _manager(preference):
    s = Settings()
    s["tts_backend"] = preference
    s["tts_prefer_voice"] = ""  # skip default-voice resolution noise
    return tts.TTSManager(s)


def test_manager_all_unavailable_falls_back_to_silent(fake_backends):
    mgr = _manager("auto")
    assert mgr.backend_name == "silent"
    assert mgr.speaking is False
    assert mgr.current_word_idx == -1


def test_manager_auto_prefers_applesay_over_pyttsx3_on_mac(fake_backends):
    # On a Mac both are available; `say` (AVSpeech-backed, WPM-native) now
    # outranks pyttsx3 so star never rides pyttsx3's deprecated NSSpeech /
    # experimental AVSpeech macOS driver.
    fake_backends["Pyttsx3Backend"]._avail = True
    fake_backends["AppleSayBackend"]._avail = True
    assert _manager("auto").backend_name == "applesay"


def test_manager_auto_prefers_pyttsx3_when_say_unavailable(fake_backends):
    # Off macOS `say` is unavailable, so pyttsx3 stays star's default engine.
    fake_backends["Pyttsx3Backend"]._avail = True
    assert _manager("auto").backend_name == "pyttsx3"


def test_manager_auto_prefers_eloquence_when_installed(fake_backends):
    """Installing Eloquence (OpenEVV) is itself the opt-in: at priority 18 it
    outranks pyttsx3 (20) so the machine speaks with it by default — and it
    is star's own tts_prefer_voice default.  Absent, nothing changes."""
    fake_backends["Pyttsx3Backend"]._avail = True
    fake_backends["EloquenceBackend"]._avail = True
    assert _manager("auto").backend_name == "eloquence"
    assert _manager("eloquence").backend_name == "eloquence"
    fake_backends["EloquenceBackend"]._avail = False
    assert _manager("auto").backend_name == "pyttsx3"


def test_manager_auto_pyttsx3_outranks_dectalk_dll(fake_backends):
    # The system voice (pyttsx3) is star's default engine: with both
    # available, auto picks pyttsx3, and DECtalk is the next in line.
    fake_backends["Pyttsx3Backend"]._avail = True
    fake_backends["DECtalkDLLBackend"]._avail = True
    assert _manager("auto").backend_name == "pyttsx3"


def test_manager_auto_dectalk_dll_is_second_choice(fake_backends):
    fake_backends["DECtalkDLLBackend"]._avail = True
    assert _manager("auto").backend_name == "dectalk"


def test_manager_qtspeech_never_changes_auto_but_is_selectable(fake_backends):
    """qtspeech (registered 0.1.29, priority 35) must not shift any existing
    auto default — pyttsx3 (20) and the in-process DECtalk (25) still outrank
    it — while an explicit `tts_backend=qtspeech` selects it, and auto reaches
    it only when every higher-priority engine is gone."""
    fake_backends["Pyttsx3Backend"]._avail = True
    fake_backends["DECtalkDLLBackend"]._avail = True
    fake_backends["QtSpeechBackend"]._avail = True
    assert _manager("auto").backend_name == "pyttsx3"
    assert _manager("qtspeech").backend_name == "qtspeech"

    fake_backends["Pyttsx3Backend"]._avail = False
    assert _manager("auto").backend_name == "dectalk"
    fake_backends["DECtalkDLLBackend"]._avail = False
    assert _manager("auto").backend_name == "qtspeech"


def test_manager_explicit_preference_selected(fake_backends):
    fake_backends["PiperBackend"]._avail = True
    assert _manager("piper").backend_name == "piper"


def test_manager_silent_preference_is_silent(fake_backends):
    # No engine should even be probed for the "silent" preference.
    fake_backends["Pyttsx3Backend"]._avail = True
    assert _manager("silent").backend_name == "silent"


def test_manager_none_preference_is_silent_without_a_note(fake_backends):
    """"none" (the GUI picker's label, an older setting value) is a choice of
    no speech: it never falls back to another engine."""
    fake_backends["Pyttsx3Backend"]._avail = True
    for pref in ("none", "silent"):
        mgr = _manager(pref)
        assert mgr.backend_name == "silent", pref
        assert mgr.last_engine_error == "", pref


def test_manager_unavailable_explicit_engine_falls_back_and_says_so(fake_backends):
    """An explicit engine that is not available falls back to automatic
    selection and leaves a one-shot note for the UIs, instead of reading with
    the silent backend and a moving highlight."""
    fake_backends["Pyttsx3Backend"]._avail = True
    mgr = _manager("eloquence")  # Eloquence is not available here
    assert mgr.backend_name == "pyttsx3"
    assert mgr.last_engine_error == "eloquence unavailable, using pyttsx3"
    assert len(mgr.last_engine_error) <= 40  # one Braille line


def test_manager_unavailable_engine_with_nothing_else_says_so(fake_backends):
    mgr = _manager("piper")  # nothing at all is available
    assert mgr.backend_name == "silent"
    assert mgr.last_engine_error == "piper unavailable, no engine found"


def test_manager_auto_with_no_engine_says_so(fake_backends):
    """Automatic selection that finds nothing leaves a note too: the highlight
    moves while nothing is heard, so star must say why."""
    mgr = _manager("auto")
    assert mgr.backend_name == "silent"
    assert mgr.last_engine_error == "No speech engine found, reading silently"
    assert len(mgr.last_engine_error) <= 40  # one Braille line


def test_manager_auto_with_an_engine_leaves_no_note(fake_backends):
    fake_backends["Pyttsx3Backend"]._avail = True
    assert _manager("auto").last_engine_error == ""


@pytest.mark.parametrize("name", ["festival", "coqui", "elevenlabs"])
def test_manager_treats_a_removed_engine_as_any_unknown_name(fake_backends, name):
    """``--backend festival`` still works: it falls back and says so."""
    fake_backends["Pyttsx3Backend"]._avail = True
    mgr = _manager(name)
    assert mgr.backend_name == "pyttsx3"
    assert mgr.last_engine_error == f"{name} unavailable, using pyttsx3"


def test_manager_hands_its_first_engine_note_to_the_migration_notes(fake_backends):
    """A settings file that named a removed engine, on a computer with no
    other: both things are said, in one message, and the status tick finds
    nothing left that could replace it."""
    s = Settings()
    s["tts_backend"] = "auto"
    s.migration_notes = ["Engine now automatic, Festival is gone."]
    mgr = tts.TTSManager(s)
    assert mgr.last_engine_error == ""
    assert s.take_migration_notes() == (
        "Engine now automatic, Festival is gone. "
        "No speech engine found, reading silently"
    )


def test_manager_keeps_its_engine_note_when_nothing_was_migrated(fake_backends):
    s = Settings()
    s["tts_backend"] = "auto"
    mgr = tts.TTSManager(s)
    assert mgr.last_engine_error == "No speech engine found, reading silently"
    assert s.take_migration_notes() == ""


def test_manager_available_explicit_engine_leaves_no_note(fake_backends):
    fake_backends["PiperBackend"]._avail = True
    fake_backends["Pyttsx3Backend"]._avail = True
    mgr = _manager("piper")
    assert mgr.backend_name == "piper"
    assert mgr.last_engine_error == ""


def test_change_backend_to_unavailable_engine_falls_back(fake_backends):
    fake_backends["Pyttsx3Backend"]._avail = True
    mgr = _manager("auto")
    assert mgr.last_engine_error == ""
    mgr.change_backend("qtspeech")
    assert mgr.backend_name == "pyttsx3"
    assert mgr.last_engine_error == "qtspeech unavailable, using pyttsx3"
    # The user's choice is kept, so the engine is used once it is installed.
    assert mgr._settings["tts_backend"] == "qtspeech"


def test_manager_applies_rate_and_volume_to_selected_backend(fake_backends):
    fake_backends["PiperBackend"]._avail = True
    s = Settings()
    s["tts_backend"] = "piper"
    s["tts_rate"] = 180
    s["tts_volume"] = 0.4
    s["tts_prefer_voice"] = ""
    mgr = tts.TTSManager(s)
    assert mgr._backend.rate == 180
    assert mgr._backend.volume == pytest.approx(0.4)


# ============================================================================
# TTSManager — word-map plumbing + default-voice resolution
# ============================================================================


def test_manager_setters(fake_backends):
    mgr = _manager("silent")
    sentinel = object()
    mgr.set_word_map([sentinel])
    assert mgr._word_map == [sentinel]

    def cb(_i=None):
        return None

    mgr.set_on_highlight(cb)
    mgr.set_on_done(cb)
    assert mgr._on_highlight is cb and mgr._on_done is cb


class _VoiceBackend(tts.TTSBackend):
    """A fake backend that exposes a fixed voice list and records set_voice."""

    name = "voicy"

    def __init__(self, voices):
        self._voices = voices
        self.chosen = None

    def available(self):
        return True

    def speak(self, text, on_word=None, on_done=None):
        if on_done:
            on_done()

    def stop(self):
        pass

    def list_voices(self):
        return self._voices

    def set_voice(self, voice_id):
        self.chosen = voice_id


def _voice_manager(fake_backends, voices, **settings):
    mgr = _manager("silent")
    mgr._backend = _VoiceBackend(voices)
    for k, v in settings.items():
        mgr._settings[k] = v
    return mgr


def test_resolve_default_voice_picks_us_variant_of_preferred(fake_backends):
    voices = [
        {"id": "eloq-gb", "name": "Eloquence Reed", "lang": "en-GB"},
        {"id": "eloq-us", "name": "Eloquence Reed", "lang": "en-US"},
        {"id": "other", "name": "Robotic", "lang": "en-US"},
    ]
    mgr = _voice_manager(fake_backends, voices, tts_voice="",
                         tts_prefer_voice="eloquence")
    mgr._resolve_default_voice()
    assert mgr._backend.chosen == "eloq-us"


def test_resolve_default_voice_first_match_when_no_us(fake_backends):
    voices = [
        {"id": "eloq-gb", "name": "Eloquence Reed", "lang": "en-GB"},
        {"id": "eloq-au", "name": "Eloquence Reed", "lang": "en-AU"},
    ]
    mgr = _voice_manager(fake_backends, voices, tts_voice="",
                         tts_prefer_voice="eloquence")
    mgr._resolve_default_voice()
    assert mgr._backend.chosen == "eloq-gb"


def test_resolve_default_voice_us_is_a_word_not_a_substring(fake_backends):
    """"us" inside "Australia" or "Russian" is not the US variant; the old
    substring test picked the Australian voice here."""
    voices = [
        {"id": "eloq-au", "name": "Eloquence Reed", "lang": "English (Australia)"},
        {"id": "eloq-ru", "name": "Eloquence Reed", "lang": "Russian"},
        {"id": "eloq-us", "name": "Eloquence Reed", "lang": "en_US"},
    ]
    mgr = _voice_manager(fake_backends, voices, tts_voice="",
                         tts_prefer_voice="eloquence")
    mgr._resolve_default_voice()
    assert mgr._backend.chosen == "eloq-us"


@pytest.mark.parametrize(
    ("lang", "is_us"),
    [
        ("en-US", True), ("en_us", True), ("English (US)", True),
        ("English (United States)", True), ("[b'\\x05en-us']", True),
        ("en-AU", False), ("English (Australia)", False), ("Russian", False),
        ("Belarusian", False), ("", False), (None, False),
    ],
)
def test_us_english_tag_matches_a_whole_word(lang, is_us):
    from star.tts.manager._selection import _is_us_english_tag

    assert _is_us_english_tag(lang) is is_us


def test_resolve_default_voice_respects_explicit_user_voice(fake_backends):
    voices = [{"id": "eloq-us", "name": "Eloquence", "lang": "en-US"}]
    mgr = _voice_manager(fake_backends, voices, tts_voice="my-chosen-voice",
                         tts_prefer_voice="eloquence")
    mgr._resolve_default_voice()
    assert mgr._backend.chosen is None  # never overridden


def test_resolve_default_voice_no_preference_is_noop(fake_backends):
    voices = [{"id": "eloq-us", "name": "Eloquence", "lang": "en-US"}]
    mgr = _voice_manager(fake_backends, voices, tts_voice="", tts_prefer_voice="")
    mgr._resolve_default_voice()
    assert mgr._backend.chosen is None


def test_resolve_default_voice_no_match_is_noop(fake_backends):
    voices = [{"id": "robo", "name": "Robotic", "lang": "en-US"}]
    mgr = _voice_manager(fake_backends, voices, tts_voice="",
                         tts_prefer_voice="eloquence")
    mgr._resolve_default_voice()
    assert mgr._backend.chosen is None


# ── 0.1.22 audit: export guards ──────────────────────────────────────────────


def test_export_audio_rejects_empty_text(tmp_path):
    """Empty/whitespace text must fail with a clear message, not reach
    pyttsx3's bare `assert text` (which surfaced as 'Audio export error: ')."""
    from star.settings import Settings
    from star.tts import TTSManager

    mgr = TTSManager(Settings())
    with pytest.raises(ValueError, match="no readable text"):
        mgr.export_audio("   \n  ", str(tmp_path / "out.wav"))
    with pytest.raises(ValueError, match="no readable text"):
        mgr.export_subtitles("", str(tmp_path / "out.srt"))


def test_espeak_synth_size_shim_reports_true_buffer_size(monkeypatch):
    """pyttsx3's espeak binding tells espeak_Synth the buffer is
    ``len(text) * 10`` bytes; espeak-ng then memmoves that many bytes of the
    caller's buffer into its command fifo — reading up to 9× the utterance
    length past the Python bytes object (Valgrind: an invalid-read sweep
    through neighbouring live and freed heap blocks).  The shim replaces the
    wrapper so espeak is told the true size (buffer + NUL), idempotently."""
    import sys
    import types

    from star.tts import pyttsx3 as sp

    calls = {}

    def cSynth(text, size, position, position_type, end_position, flags,
               unique_identifier, user_data):
        calls["text"], calls["size"] = text, size
        return 0

    fake = types.ModuleType("pyttsx3.drivers._espeak")
    fake.POS_CHARACTER = 1
    fake.cSynth = cSynth

    def _orig_synth(text, position=0, position_type=1, end_position=0,
                    flags=0, user_data=None):
        if isinstance(text, str):
            text = text.encode("utf-8")
        return cSynth(text, len(text) * 10, position, position_type,
                      end_position, flags, None, user_data)

    fake.Synth = _orig_synth
    drivers = types.ModuleType("pyttsx3.drivers")
    drivers._espeak = fake
    monkeypatch.setitem(sys.modules, "pyttsx3.drivers", drivers)
    monkeypatch.setitem(sys.modules, "pyttsx3.drivers._espeak", fake)

    sp._fix_espeak_synth_size()
    fake.Synth("hello world")
    assert calls["size"] == len(b"hello world") + 1
    assert calls["text"] == b"hello world"

    # Idempotent: a second call must not stack another wrapper.
    patched = fake.Synth
    sp._fix_espeak_synth_size()
    assert fake.Synth is patched


def test_espeak_synth_size_shim_retires_on_fixed_upstream(monkeypatch):
    """A pyttsx3 whose ``Synth`` already passes the true buffer size (the
    upstream fix for #448 / PR #450) must be left untouched — the shim reads
    the wrapper's source and stands down when the ``* 10`` multiplier is gone,
    so star stops monkeypatching the moment a fixed release is installed."""
    import sys
    import types

    from star.tts import pyttsx3 as sp

    def cSynth(text, size, position, position_type, end_position, flags,
               unique_identifier, user_data):
        return 0

    fake = types.ModuleType("pyttsx3.drivers._espeak")
    fake.POS_CHARACTER = 1
    fake.cSynth = cSynth

    def _fixed_synth(text, position=0, position_type=1, end_position=0,
                     flags=0, user_data=None):
        if isinstance(text, str):
            text = text.encode("utf-8")
        return cSynth(text, len(text) + 1, position, position_type,
                      end_position, flags, None, user_data)

    fake.Synth = _fixed_synth
    drivers = types.ModuleType("pyttsx3.drivers")
    drivers._espeak = fake
    monkeypatch.setitem(sys.modules, "pyttsx3.drivers", drivers)
    monkeypatch.setitem(sys.modules, "pyttsx3.drivers._espeak", fake)

    sp._fix_espeak_synth_size()
    assert fake.Synth is _fixed_synth  # untouched — upstream is already right

    # Unreadable source (e.g. a frozen build) errs toward patching: safe on a
    # fixed driver (behavior-identical), essential on a buggy one.
    monkeypatch.setattr(
        "inspect.getsource", lambda _o: (_ for _ in ()).throw(OSError())
    )
    sp._fix_espeak_synth_size()
    assert fake.Synth is not _fixed_synth
    assert getattr(fake.Synth, "_star_size_fix", False)
