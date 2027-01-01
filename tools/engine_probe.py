#!/usr/bin/env python3
"""Measure the speech engines on this computer.  Nothing is played.

Each engine star finds renders a short passage to a file or to memory, and this
tool reads the audio.  For each engine it reports, in short lines:

* how many word events it sends for the words of the passage;
* how fast it really reads, in words per minute, at the rate it was set to;
* how far the time of each event is from the engine's own silences.  At a
  sentence start the first word should begin where a silence ends, and no word
  can start deep inside a silence.  A large gap means a highlight that is off.

An engine that can only play its audio is named and not measured.  Every engine
runs in a process of its own, so one that crashes does not stop the others.

Run it from the root of the checkout.  It writes only in ``build/probe`` there::

    python tools/engine_probe.py [--rate 265] [--engine NAME]
"""
from __future__ import annotations

import argparse
import array
import contextlib
import math
import os
import statistics
import subprocess
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "build" / "probe"
TIME_LIMIT_SECONDS = 50

#: Plain words, so that every engine says as many as are written.
PASSAGE = (
    "The library opens early in the morning. Most readers come before noon, "
    "because the tables beside the windows are quiet. Somebody at the desk "
    "can always find a book. When the sun goes down, the lamps are lit. Then "
    "the last readers put on their coats and walk home."
)

WINDOW_MS = 10
SILENCE_MIN_MS = 80
DEEP_MS = 50


@dataclass
class Rendering:
    """The passage as one engine rendered it."""

    rate: int
    samples: Sequence[int]
    #: Word events, as (character offset, milliseconds or None if not told).
    events: List[Tuple[int, Optional[float]]] = field(default_factory=list)
    #: False when rendering to a file tells nothing about word events.
    events_known: bool = True


# One way to render for each kind of engine ------------------------------------


def render_espeak_library(backend) -> Rendering:
    """Have libespeak-ng hand over its samples and its timed word events."""
    import ctypes

    lib = type(backend)._lib
    pcm = array.array("h")
    events: List[Tuple[int, Optional[float]]] = []

    def on_audio(wav, count, event):
        if wav and count > 0:
            pcm.frombytes(ctypes.string_at(wav, count * 2))
        i = 0
        while event[i].type != 0:
            if event[i].type == backend._EVENT_WORD:
                start, _ = backend._event_span(
                    len(PASSAGE), event[i].text_position, event[i].length
                )
                events.append((start, float(event[i].audio_position)))
            i += 1
        return 0

    callback = type(backend)._callback_type(on_audio)
    lib.espeak_SetSynthCallback(callback)
    lib.espeak_SetVoiceByName(backend._voice.encode("utf-8"))
    lib.espeak_SetParameter(backend._PARAM_RATE, max(80, min(450, backend._rate)), 0)
    raw = PASSAGE.encode("utf-8")
    lib.espeak_Synth(raw, len(raw) + 1, 0, 0, 0, backend._CHARS_UTF8, None, None)
    lib.espeak_Synchronize()
    lib.espeak_ng_GetSampleRate.restype = ctypes.c_int
    return Rendering(lib.espeak_ng_GetSampleRate(), pcm, events)


def render_eloquence(backend) -> Rendering:
    """Have Eloquence synthesize to memory with a mark before each word."""
    from star.tts.eloquence import _preset_for_voice_id, _speed_for_wpm, _split_words

    engine = backend._ensure_engine()
    if engine is None:
        raise RuntimeError("the engine did not start")
    preset = _preset_for_voice_id(backend._voice)
    if preset is not None:
        engine.load_preset(preset)
    engine.set_speed(_speed_for_wpm(backend._rate))
    words = _split_words(PASSAGE)
    pcm, marks = engine.synth_marked([word for word, _ in words])
    events = [
        (words[i][1], sample * 1000.0 / engine.sample_rate)
        for i, sample in marks if i < len(words)
    ]
    return Rendering(engine.sample_rate, array.array("h", pcm), events)


def render_pyttsx3(backend) -> Rendering:
    """Have pyttsx3 write a file, and count the events it sends meanwhile."""
    path = WORK / "pyttsx3.wav"
    events: List[Tuple[int, Optional[float]]] = []
    engine = backend._make_engine()
    engine.connect("started-word", lambda name, location, length: events.append((location, None)))
    engine.save_to_file(PASSAGE, str(path))
    engine.runAndWait()
    engine.stop()
    rate, samples = read_wav(path)
    return Rendering(rate, samples, events)


def render_file(backend) -> Rendering:
    """Have any other engine write a file, which says nothing about events."""
    path = WORK / f"{type(backend).__name__}.wav"
    backend.export_to_wav(PASSAGE, str(path))
    rate, samples = read_wav(path)
    return Rendering(rate, samples, events_known=False)


RENDERERS: Dict[str, Callable[..., Rendering]] = {
    "ESpeakLibBackend": render_espeak_library,
    "EloquenceBackend": render_eloquence,
    "Pyttsx3Backend": render_pyttsx3,
}


def read_wav(path: Path) -> Tuple[int, Sequence[int]]:
    """Return the sample rate and the first channel of a 16-bit WAV file."""
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError(f"{wav.getsampwidth() * 8}-bit audio is not read here")
        samples = array.array("h", wav.readframes(wav.getnframes()))
        if sys.byteorder == "big":
            samples.byteswap()
        return wav.getframerate(), samples[:: wav.getnchannels()]


# What the audio says ------------------------------------------------------------


def silences(rate: int, samples: Sequence[int]) -> List[Tuple[int, int]]:
    """Return each silence as (start, end) in milliseconds.

    Silence is 40 dB below the loud parts, for at least 80 milliseconds.
    """
    size = max(1, rate * WINDOW_MS // 1000)
    loudness = [
        math.sqrt(sum(s * s for s in part) / len(part))
        for part in (samples[i:i + size] for i in range(0, len(samples), size))
    ]
    if not loudness:
        return []
    loud = sorted(loudness)[int(len(loudness) * 0.95)]
    found, start = [], None
    for i, level in enumerate(loudness + [loud + 1]):
        if level <= loud / 100:
            start = i if start is None else start
        elif start is not None:
            if (i - start) * WINDOW_MS >= SILENCE_MIN_MS:
                found.append((start * WINDOW_MS, i * WINDOW_MS))
            start = None
    return found


def report(backend, rendering: Rendering, set_rate: int) -> List[str]:
    """Return the lines that describe *rendering*, the meaning first."""
    from star.ttstext.narration import spoken_words

    words = spoken_words(PASSAGE)
    length_ms = len(rendering.samples) * 1000.0 / rendering.rate
    quiet = silences(rendering.rate, rendering.samples)
    first = quiet[0][1] if quiet and quiet[0][0] == 0 else 0
    last = quiet[-1][0] if quiet and quiet[-1][1] >= length_ms - WINDOW_MS else length_ms
    if last <= first:
        return ["Fail: the audio is silent"]
    lines = [
        f"Speed: {len(words) * 60000 / (last - first):.0f} words a minute, "
        f"set to {set_rate}"
    ]
    if not rendering.events_known:
        declared = "sends them when it speaks" if backend.emits_word_events else "sends none"
        return lines + [f"Word events: not in a file; it {declared}"]
    lines.append(
        f"Word events: {len(rendering.events)} for {len(words)} words, "
        f"{len(rendering.events) / len(words):.2f} a word"
    )
    timed = [(at, ms) for at, ms in rendering.events if ms is not None]
    if not timed:
        return lines + ["Event times: not told"]
    gaps = []
    for start, _ in words[1:]:
        if PASSAGE[start - 2] not in ".?!":
            continue  # not the first word of a sentence
        at = next((ms for offset, ms in timed if offset == start), None)
        if at is not None and quiet:
            gaps.append(at - min((end for _, end in quiet), key=lambda end: abs(end - at)))
    if gaps:
        lines.append(
            f"Gap at sentence starts: {statistics.median(gaps):+.0f} ms, "
            f"at most {max(gaps, key=abs):+.0f} ms ({len(gaps)} starts; plus is late)"
        )
    deep = sum(any(a + DEEP_MS < ms < b - DEEP_MS for a, b in quiet) for _, ms in timed)
    lines.append(f"Words inside a silence: {deep} of {len(timed)}")
    return lines


# The run ------------------------------------------------------------------------


def probe_one(name: str, rate: int) -> List[str]:
    """Measure the engine class called *name* in this process."""
    from star.plugins import PluginRegistry
    from star.tts.base import TTSBackend
    from star.tts.espeak import ESpeakLibBackend
    from star.tts.manager import _rates

    # Retrieval: libespeak-ng hands its audio over and opens no device.
    ESpeakLibBackend._AUDIO_OUTPUT_PLAYBACK = 1
    _rates.CACHE_DIR = WORK
    cls = next(c for c in PluginRegistry.get().backends if c.__name__ == name)
    try:
        backend = cls(rate=rate)
    except TypeError:
        backend = cls()
        backend.set_rate(rate)
    if not backend.available():
        return ["Not found on this computer"]
    render = RENDERERS.get(name)
    if render is None:
        if cls.export_to_wav is TTSBackend.export_to_wav:
            return ["Not measured: it can only play its audio"]
        render = render_file
    lines = report(backend, render(backend), rate)
    if _rates.can_render(backend):
        meter = _rates.RateMeter(start=lambda work: work())
        meter.request(backend, rate)
        measured = meter.wpm(backend, rate)
        lines.append(f"Star's own measurement: {measured:.0f} words a minute")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rate", type=int, default=265, help="words per minute to set")
    parser.add_argument("--engine", help="only the engine with this name")
    parser.add_argument("--one", help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    if args.one:
        with contextlib.redirect_stdout(sys.stderr):  # engines may print
            lines = probe_one(args.one, args.rate)
        print("\n".join(lines))
        return 0

    from star.plugins import PluginRegistry

    WORK.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TMP=str(WORK), TEMP=str(WORK), TMPDIR=str(WORK))
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    runs = []
    for cls in PluginRegistry.get().backends:
        if cls.name != "silent" and args.engine in (None, cls.name):
            command = [sys.executable, __file__, "--rate", str(args.rate), "--one", cls.__name__]
            runs.append((cls, subprocess.Popen(
                command, cwd=ROOT, env=env, text=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )))
    for cls, child in runs:
        print(f"{cls.name} ({cls.__name__})")
        try:
            out, err = child.communicate(timeout=TIME_LIMIT_SECONDS)
        except subprocess.TimeoutExpired:
            child.kill()
            out, err = "", f"no answer in {TIME_LIMIT_SECONDS} seconds"
        if child.returncode == 0:
            print(out.strip())
        else:
            reason = (err.strip().splitlines() or [f"exit code {child.returncode}"])[-1]
            print(f"Fail: {reason}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
