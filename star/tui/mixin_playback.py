"""TTS playback controls, and the speech service's news.

Methods of StarApp, split out of the former monolithic star/tui.py.
Mixed into StarApp in app.py; calls other groups via ``self``.
"""
from .._runtime import *  # noqa: F401,F403
from ..tts.frontend import SpeechFrontend
from ..ttstext import _preprocess_tts_text
from .mixin_caret import _CARET_GRACE_S


class PlaybackMixin(SpeechFrontend):
    #: The caret's word when the reading paused.
    _pause_caret = -1

    # ── The speech service's news ──────────────────────────────────────────

    def _show_spoken_word(self, word: int) -> None:
        """Move the highlight and the caret to the word being heard."""
        # The caret follows the spoken word (so Enter always resumes "from
        # here"), unless the user just moved it deliberately, which gets a
        # grace window.
        if (
            self.settings.get("tui_caret_follow_speech", True)
            and time.monotonic() - self._caret_manual_ts > _CARET_GRACE_S
        ):
            self._caret_word = word
        wm = self._speech_words()
        word = max(0, min(word + self._lead_words(), len(wm) - 1))
        self._highlight_word = word
        if self._rsvp_mode:
            self._rsvp_curr_word = wm[word].word
            self._rsvp_prev_word = wm[word - 1].word if word > 0 else ""
            self._rsvp_next_word = wm[word + 1].word if word + 1 < len(wm) else ""

    def _clear_spoken_word(self) -> None:
        self._highlight_word = -1

    def _show_speech_status(self, text: str, seldom: bool) -> None:
        self.notify(text, dur=8.0 if seldom else 4.0)

    def _mark_cursor(self) -> None:
        self._pause_caret = self._caret_word

    def _moved_cursor_word(self) -> int:
        return -1 if self._caret_word == self._pause_caret else self._caret_word

    # ── TTS controls ──────────────────────────────────────────────────

    def _tts_play(self) -> None:
        """Start speaking from the current reading position.

        Uses _current_word_for_nav, so a placed caret wins (caret browsing),
        falling back to the first word on-screen — the engine never re-reads
        content that is already above the viewport."""
        if not self.doc:
            self.notify("No document loaded.", error=True)
            return
        start_word = 0
        if self.doc.word_map:
            start_word = max(
                0, min(self._current_word_for_nav(), len(self.doc.word_map) - 1)
            )
        self._tts_play_from_word(start_word)
        self.notify(
            f"Reading at {self.settings['tts_rate']} wpm via {self.tts.backend_name}"
        )

    def _tts_play_from_word(self, word_idx: int) -> None:
        """Start reading from a specific word-map index, or skip to it."""
        if not self.doc:
            return
        self._clear_spoken_word()
        self._read_from_word(word_idx)

    def _tts_stop(self) -> None:
        """Full stop — also of a paused reading."""
        self._stop_speech()
        self._clear_spoken_word()

    def _tts_toggle(self) -> None:
        """Pause/resume speech.

        * While reading   → pause at the word being heard.
        * While paused    → go on from there, or from the caret if it moved.
        * While a short text is spoken → stop it.
        * While stopped   → start from the current reading position.
        """
        if self._reading:
            self._pause_reading()
        elif self._paused:
            self._resume_reading()
        elif self._said and self.tts.speaking:
            self._tts_stop()
        else:
            self._tts_play()

    def _tts_speak_current_line(self) -> None:
        if not self.rendered or self.scroll >= len(self.rendered):
            return
        line = self.rendered[self.scroll]
        text = "".join(t for t, _ in line).strip()
        if text:
            self._say(_preprocess_tts_text(text, self.settings))
            self._clear_spoken_word()

    def _ssml_toggle(self) -> None:
        val = not bool(self.settings.get("use_ssml", False))
        state = "ON" if val else "OFF"
        self.settings.set("use_ssml", val)
        self.notify(f"SSML prosody: {state}")

    def _rate_change(self, delta: int) -> None:
        new_rate = max(50, min(600, int(self.settings["tts_rate"]) + delta))
        self.speech.set_rate(new_rate)
        self.notify(f"Speech rate: {new_rate} wpm")

    def _volume_change(self, delta: float) -> None:
        new_vol = max(0.0, min(1.0, float(self.settings["tts_volume"]) + delta))
        self.tts.set_volume(new_vol)
        self._read_with_new_voice()
        self.notify(f"Volume: {int(new_vol * 100)}%")
