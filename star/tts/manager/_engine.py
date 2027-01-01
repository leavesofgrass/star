"""A thin adapter between the speech service and a :class:`TTSBackend`.

The service gives a backend one utterance at a time.  The adapter ties each
callback to the id of that utterance, so an event that comes late can be told
from a current one, and turns every way a backend can fail into one event.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Optional, Tuple

from ..base import TTSBackend
from ..silent import SilentBackend
from ._pacer import AHEAD_LOOSE, AHEAD_PACED

__all__ = ["DONE", "WORD", "Engine"]

#: Event kinds.  An event is (kind, utterance id, start, length, error).
WORD = "word"
DONE = "done"

#: Engines that work only on the thread that runs the window's event loop.
_UI_THREAD_ENGINES = frozenset({"qtspeech"})

UtteranceId = Tuple[int, int]
Event = Tuple[str, UtteranceId, int, int, str]


class Engine:
    """One backend, as the speech service uses it.

    *post* takes each event, on whatever thread the backend calls from.
    *call_on_ui* runs a function on the window's thread; without it an engine
    that needs that thread reports a failure, and the service moves on.
    """

    def __init__(
        self,
        backend: TTSBackend,
        post: Callable[[Event], None],
        settings: Mapping[str, Any],
        call_on_ui: Optional[Callable[[Callable[[], None]], None]] = None,
    ) -> None:
        self.backend = backend
        self._post = post
        self._settings = settings
        self._needs_ui = backend.name in _UI_THREAD_ENGINES
        self._call_on_ui = call_on_ui
        #: True when the backend makes no sound and is done at once.  The
        #: service then paces the reading itself, so the highlight still moves.
        self.silent = isinstance(backend, SilentBackend)
        self.emits_words = bool(getattr(backend, "emits_word_events", False))
        #: How many words of an utterance the backend has been seen to report:
        #: None before that is known, 0, 1 (the first word only), or 2 for
        #: word after word.
        self.words_reported: Optional[int] = None
        self.live_rate = self.silent or bool(getattr(backend, "live_rate", False))
        self.can_pause = bool(getattr(backend, "can_pause", False))
        paced = bool(getattr(backend, "word_events_paced", False))
        self.max_ahead = AHEAD_PACED if paced else AHEAD_LOOSE

    @property
    def name(self) -> str:
        return self.backend.name

    def speak(self, uid: UtteranceId, text: str) -> None:
        """Start speaking *text*.  Every event carries *uid*.  Never raises."""
        backend = self.backend

        def on_word(start: int, length: int) -> None:
            self._post((WORD, uid, start, length, ""))

        def on_done() -> None:
            error = str(getattr(backend, "last_error", "") or "")
            self._post((DONE, uid, 0, 0, error))

        def start() -> None:
            try:
                if getattr(backend, "last_error", ""):
                    backend.last_error = ""
                set_offset = getattr(backend, "set_highlight_offset_ms", None)
                if callable(set_offset):
                    set_offset(int(self._settings.get("espeak_highlight_offset_ms", 120)))
                if self.emits_words:
                    backend.speak(text, on_word=on_word, on_done=on_done)
                else:
                    backend.speak(text, on_done=on_done)
            except Exception as exc:  # noqa: BLE001 - a broken engine is an event
                self._post((DONE, uid, 0, 0, str(exc) or type(exc).__name__))

        if self._needs_ui and self._call_on_ui is None:
            self._post((DONE, uid, 0, 0, "it needs the window"))
        else:
            self._run(start)

    def stop(self) -> None:
        self._run(self.backend.stop)

    def pause(self) -> None:
        self._run(self.backend.pause)

    def resume(self) -> None:
        self._run(self.backend.resume)

    def _run(self, call: Callable[[], None]) -> None:
        """Run *call* where the backend lives.  A fault in it goes no further."""
        if self._needs_ui:
            if self._call_on_ui is not None:
                self._call_on_ui(lambda: _quietly(call))
            return
        _quietly(call)


def _quietly(call: Callable[[], None]) -> None:
    try:
        call()
    except Exception:  # noqa: BLE001 - stopping a broken engine must not stop star
        pass
