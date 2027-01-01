"""The real reading rate of a voice, measured without a sound.

An engine told to read at 265 words per minute may read at 200 or at 367.  The
highlight timer needs the real rate.  :class:`RateMeter` has the engine render
a short passage to a file, divides its words by the length of its speech, and
remembers the answer for that voice and rate until star closes.
"""
from __future__ import annotations

import array
import os
import sys
import tempfile
import threading
import wave
from typing import Callable, Dict, Optional, Tuple

from ..._runtime import CACHE_DIR
from ...ttstext.narration import spoken_words
from ..base import TTSBackend

__all__ = ["PASSAGE", "RateMeter", "can_render", "spoken_seconds"]

#: What is rendered: one sentence of plain words, with nothing an engine reads
#: as more words than are written.
PASSAGE = (
    "The library opens early in the morning, and most readers come before "
    "noon, because the tables beside the tall windows are quiet, the light "
    "is good, and there is always somebody at the desk who can find a book."
)
#: A measurement outside these words per minute is taken to be a fault.
_PLAUSIBLE_WPM = (30.0, 1500.0)


def can_render(backend: TTSBackend) -> bool:
    """Return True if *backend* can render to a file while it also speaks."""
    if type(backend).export_to_wav is TTSBackend.export_to_wav:
        return False
    # Away from Windows pyttsx3 drives the eSpeak library, which holds one
    # state for the whole process: rendering would cut into the speech.
    return not (backend.name == "pyttsx3" and sys.platform != "win32")


def spoken_seconds(wav_path: str) -> float:
    """Return how long the speech in a WAV file lasts, or 0.0 for none.

    The quiet at each end is left out of 16-bit audio: an engine adds up to a
    second of it to every file.
    """
    with wave.open(wav_path, "rb") as wav:
        rate, channels = wav.getframerate(), wav.getnchannels()
        width = wav.getsampwidth()
        data = wav.readframes(wav.getnframes())
    frames = len(data) // (width * channels)
    if not rate or not frames:
        return 0.0
    if width == 2:
        samples = array.array("h", data[: frames * channels * width])
        if sys.byteorder == "big":
            samples.byteswap()
        quiet = max(max(samples), -min(samples)) // 100
        loud = (i for i, sample in enumerate(samples) if abs(sample) > quiet)
        first = next(loud, None)
        if first is None:
            return 0.0
        last = len(samples) - 1
        while abs(samples[last]) <= quiet:
            last -= 1
        frames = (last - first) // channels + 1
    return frames / rate


class RateMeter:
    """Measures each voice and rate once, on a thread of its own.

    *start* runs the worker; a test passes one that runs it in place.
    """

    def __init__(self, start: Optional[Callable[[Callable[[], None]], None]] = None) -> None:
        self._start = start or _start_thread
        self._measured: Dict[Tuple, Optional[float]] = {}
        self._lock = threading.Lock()
        self._wanted: Optional[Tuple[TTSBackend, Tuple]] = None
        self._busy = False

    def wpm(self, backend: TTSBackend, rate: int) -> float:
        """Return the real rate of *backend* set to *rate*, or *rate* if unknown."""
        own = backend.effective_wpm()
        return own or self._measured.get(_key(backend, rate)) or float(rate)

    def request(self, backend: TTSBackend, rate: int) -> None:
        """Have *backend*, set to *rate* now, measured if it was not yet.

        One measurement runs at a time.  If the rate changes again while one
        runs, only the newest is done after it.
        """
        key = _key(backend, rate)
        if key in self._measured or not can_render(backend) or backend.effective_wpm():
            return
        with self._lock:
            self._wanted = (backend, key)
            if self._busy:
                return
            self._busy = True
        self._start(self._work)

    def _work(self) -> None:
        while True:
            with self._lock:
                job, self._wanted = self._wanted, None
                if job is None:
                    self._busy = False
                    return
            backend, key = job
            if key in self._measured:
                continue
            before = _state(backend)
            try:
                wpm = _measure(backend)
            except Exception:  # noqa: BLE001 - any engine fault means "not known"
                wpm = None
            if _state(backend) == before:  # else it was another rate or voice
                self._measured[key] = wpm


def _start_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="star-speech-rate").start()


def _state(backend: TTSBackend) -> Tuple:
    """Return what an engine would render with now."""
    return tuple(getattr(backend, name, None) for name in ("_rate", "_voice", "_model"))


def _key(backend: TTSBackend, rate: int) -> Tuple:
    return (type(backend), rate, *_state(backend)[1:])


def _measure(backend: TTSBackend) -> Optional[float]:
    """Render the passage and return its words per minute, or None."""
    folder = CACHE_DIR / "speech-rate"
    folder.mkdir(parents=True, exist_ok=True)
    handle, path = tempfile.mkstemp(suffix=".wav", dir=folder)
    os.close(handle)
    try:
        backend.export_to_wav(PASSAGE, path)
        seconds = spoken_seconds(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if not seconds:
        return None
    wpm = len(spoken_words(PASSAGE)) * 60.0 / seconds
    low, high = _PLAUSIBLE_WPM
    return wpm if low <= wpm <= high else None
