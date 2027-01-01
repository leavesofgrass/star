"""PlaybackMixin — methods extracted from StarWindow (main_window.py).

Mixed into StarWindow via ``class StarWindow(PlaybackMixin, ...)``; operates
on StarWindow instance state and other methods via ``self``, holding no
state of its own.  IMPORT SAFETY: references Qt at module scope — imported
lazily by main_window.py (itself imported by runner.py after the _QT guard).
"""
from .._runtime import *  # noqa: F401,F403
from ..i18n import tr
from ..tts.frontend import SpeechFrontend
from ._qtcompat import _FULL_WIDTH_SEL, _KEEP_ANCHOR
from .a11y import announce

try:
    from PyQt6.QtGui import QPen
except ImportError:
    from PyQt5.QtGui import QPen  # type: ignore


#: How long a message from the speech service stays on the status bar, in ms.
#: The word being read shows there again after that.
_MESSAGE_MS = 5000


class PlaybackMixin(SpeechFrontend):
    #: The last message from the speech service.
    _speech_message = ""
    #: The editor's cursor when the reading paused.
    _pause_cursor: Optional[Any] = None

    # ── The speech service's news ─────────────────────────────────────

    def _pass_on_news(self) -> None:
        """Have the window's thread take the news.  Runs on the speech thread.

        A closing window must never be emitted into: the C++ object may be
        mid-destruction (the teardown-segfault class).
        """
        if getattr(self, "_closing", False):
            return
        try:
            self._news_signal.emit()
        except RuntimeError:
            pass  # the window went away meanwhile

    def _call_on_ui(self, call: Callable[[], None]) -> None:
        """Have the window's thread run *call*, for Qt speech."""
        if getattr(self, "_closing", False):
            return
        try:
            self._call_signal.emit(call)
        except RuntimeError:
            pass

    def _run_call(self, call: Callable[[], None]) -> None:
        call()

    def _show_spoken_word(self, word: int) -> None:
        self._apply_word_highlight(word, self._hl_session)

    def _show_speech_status(self, text: str, seldom: bool) -> None:
        """Show *text* on the status bar, and announce it."""
        self._speech_message = text if seldom else ""
        self.statusBar().showMessage(text, _MESSAGE_MS if seldom else 0)
        announce(self.editor, text)

    def _mark_cursor(self) -> None:
        # A Qt cursor of its own follows the text: when the page is rendered
        # again both go to the top, and the user has moved neither.
        self._pause_cursor = QTextCursor(self.editor.textCursor())

    def _moved_cursor_word(self) -> int:
        cursor, mark = self.editor.textCursor(), self._pause_cursor
        if mark is None or cursor.position() == mark.position():
            return -1
        return self._qt_char_to_word(cursor.selectionStart())

    # ── TTS controls ──────────────────────────────────────────────────

    def _qt_maybe_auto_play(self) -> None:
        """Start reading a freshly opened document when tts_auto_play is on.

        Runs on _restore_signal right after _qt_restore_reading_position (slot
        order), so a returning reader hears the book resume from their saved
        spot rather than the top.  The flag is one-shot per document load —
        set by _on_doc_loaded_impl for real documents only (never the welcome
        page or a failed load), so pagination re-renders can't retrigger it.
        """
        if not getattr(self, "_auto_play_pending", False):
            return
        self._auto_play_pending = False
        # The queued _restore_signal can land AFTER closeEvent (same class as
        # the modal-on-closing-window hang): never start a fresh engine on a
        # window that is going away.
        if not self._modal_ok():
            return
        if not self.doc or self._reading or self._paused:
            return
        word = self._qt_current_word_for_nav()
        if word > 0:
            self._tts_play_from_word(word)
        else:
            self._tts_play()

    def _tts_play(self) -> None:
        """Start speech from the beginning (word 0)."""
        self._play_from(0, "Reading at {rate} wpm …")

    def _tts_play_from_word(self, word_idx: int) -> None:
        """Start speech from a specific word-map index, or skip to it."""
        self._play_from(word_idx, "Resuming at {rate} wpm …")

    def _play_from(self, word_idx: int, status: str) -> None:
        if not self.doc:
            return
        skips = self._reading
        self._clear_spoken_word()
        self._read_from_word(word_idx)
        self.statusBar().showMessage(status.format(rate=self.settings["tts_rate"]))
        if not skips:
            # Announce to assistive tech without moving focus (pairs with the
            # status).  A skip says nothing: the speech itself is the answer.
            announce(self.editor, tr("Playing"))

    def _qt_play_from_cursor(self) -> None:
        """Start speech from the current text-cursor or selection position.

        If text is selected (e.g. the user click-dragged or used
        Shift+arrow), speech begins at the *start* of the selection so
        the user hears the passage they highlighted.  If there is no
        selection, speech begins at the plain cursor position (the
        word whose character offset is closest to or just after the
        cursor).

        Shortcut: Ctrl+Space (pairs with caret browsing — move the caret with the
        arrow keys, then Ctrl+Space to read from there).

        """
        if not self.doc:
            self.statusBar().showMessage("No document loaded")
            return
        cursor = self.editor.textCursor()
        # Use selection start so clicking and highlighting a passage
        # then pressing Ctrl+Space reads from the top of the highlight.
        char_pos = (
            cursor.selectionStart() if cursor.hasSelection() else cursor.position()
        )
        word_idx = self._qt_char_to_word(char_pos)
        self._tts_play_from_word(word_idx)

    def _tts_toggle(self) -> None:
        """Pause/resume speech (Space bar).

        * While reading  → pause at the word being heard.
        * While paused   → go on from there, or from the cursor if it moved.
        * While a short text is spoken → stop it.
        * While stopped  → start from the beginning.
        """
        if self._reading:
            self._qt_save_reading_position()
            self._pause_reading()
        elif self._paused:
            self._resume_reading()
        elif self._said and self.tts_manager.speaking:
            self._tts_stop()
        else:
            self._tts_play()

    def _tts_stop(self, announce_state: bool = True) -> None:
        """Full stop — saves position, clears speech.

        *announce_state* is False when something else is about to be said, as
        when the microphone opens.
        """
        self._qt_save_reading_position()
        self._stop_speech()
        self._clear_spoken_word()
        if announce_state:
            self.statusBar().showMessage("Stopped.")
            announce(self.editor, tr("Stopped"))

    # ── Word highlight ────────────────────────────────────────────────

    def _clear_spoken_word(self) -> None:
        """Take the spoken-word highlight away.  The user's own stay."""
        # Those are places in the rendered text, which edit mode does not show.
        editing = getattr(self, "_qt_edit_mode", False)
        self.editor.setExtraSelections(
            [] if editing else self._get_user_highlight_selections()
        )

    def _spoken_word_format(self) -> QTextCharFormat:
        """Return the format of the spoken word: the user's color, and bold.

        Qt draws an extra selection in the weight the text has already, so a
        thin outline in the letters' own color thickens them.  Nothing moves: a
        heavier font would wrap the lines anew at every word.
        """
        fmt = self._with_underline(self._hl_fmt)
        fmt.setFontWeight(max(700, fmt.fontWeight()))
        if self.settings.get("highlight_style", "background") in ("underline", "box"):
            pal = self._effective_palette(self.settings.get("theme", "dark"))
            letters = QColor(str(pal.get("fg", "#ffffff")))
        else:
            letters = fmt.foreground().color()
        width = max(1.0, self.editor.fontMetrics().height() / 24)
        fmt.setTextOutline(QPen(letters, width))
        return fmt

    def _spoken_sentence_format(self, granularity: str) -> QTextCharFormat:
        """Return the format of the spoken sentence: underlined.

        It is colored too when *granularity* is ``sentence`` or ``both``.
        """
        if granularity == "sentence":
            return self._with_underline(self._hl_fmt)
        fmt = QTextCharFormat()
        if granularity == "both":
            # A softer band, which the word is marked on.
            color = QColor(str(self.settings.get("sentence_highlight_color", "") or "").strip())
            if not color.isValid():
                pal = self._effective_palette(self.settings.get("theme", "dark"))
                color = QColor(str(pal.get("sel", "#2c313a")))
            fmt.setBackground(color)
        return self._with_underline(fmt)

    def _with_underline(self, fmt: QTextCharFormat) -> QTextCharFormat:
        """Return a copy of *fmt* with an underline, unless it has its own."""
        fmt = QTextCharFormat(fmt)
        if fmt.underlineStyle() == QTextCharFormat().underlineStyle():
            fmt.setFontUnderline(True)
        return fmt

    def _scroll_read_word_into_view(self, char_pos: int) -> None:
        """Keep the spoken word in a comfortable reading band as playback moves.

        Scrolls only when the word drifts out of the middle of the viewport,
        then brings it to ~40% down so there is already-read context above and
        upcoming text below — steadier than ensureCursorVisible's edge nudge,
        which lets the read line pin to the bottom where it's easy to lose.
        """
        ed = self.editor
        vh = ed.viewport().height()
        if vh <= 0:
            return
        cur = QTextCursor(ed.document())
        cur.setPosition(max(0, char_pos))
        r = ed.cursorRect(cur)
        if r.top() < vh * 0.15 or r.bottom() > vh * 0.85:
            vbar = ed.verticalScrollBar()
            vbar.setValue(vbar.value() + int(r.center().y() - vh * 0.40))

    def _apply_word_highlight(self, word_idx: int, session: int) -> None:
        """Paint the currently spoken word using QTextEdit.setExtraSelections().

        setExtraSelections() is non-destructive: it does not modify the
        document, does not touch the undo stack, and is cleared simply
        by passing an empty list.  User highlights are merged so they
        are not erased on each TTS word advance.

        The word is bold and its sentence underlined, as well as colored: a
        color alone says nothing to a reader who cannot see it.

        *session* is the number of the reading the word belongs to.  A word of
        an earlier reading is dropped, so it cannot scroll the view back.
        """
        if session != self._hl_session:
            return

        # Pagination: if the spoken word has crossed out of the rendered window,
        # advance the window (a GUI-thread re-render) so its offset exists before
        # we paint.  No-op when pagination is off.  This is how reading continues
        # smoothly across a page boundary.
        if getattr(self, "_paginator", None) is not None and word_idx >= 0:
            self._page_ensure_word_visible(word_idx)

        # Build base list from persistent user highlights so they are
        # never erased by TTS word advances.
        selections = self._get_user_highlight_selections()

        if word_idx < 0 or not self._qt_word_map:
            self.editor.setExtraSelections(selections)
            return

        # Under pagination a word can still be out of window (e.g. the highlight
        # lead pushed vis_idx past the edge, or the re-render lagged); skip the
        # paint rather than dereference a sentinel offset.
        if self._qt_word_map[min(word_idx, len(self._qt_word_map) - 1)] < 0:
            self.editor.setExtraSelections(selections)
            return

        # Lead/lag tuning: shift the *visual* highlight ahead of (or
        # behind) the spoken word so the cursor can be made to anticipate
        # the audio for users who track best slightly ahead.
        vis_idx = word_idx + self._lead_words()
        vis_idx = max(0, min(vis_idx, len(self._qt_word_map) - 1))

        char_pos = self._qt_word_map[vis_idx]
        # Under pagination the lead-shifted vis_idx may fall just outside the
        # rendered window (sentinel -1); anchor the visual highlight on the
        # spoken word itself instead of painting at a bogus offset.
        if char_pos < 0:
            char_pos = self._qt_word_map[word_idx] if word_idx < len(
                self._qt_word_map
            ) else -1
            if char_pos < 0:
                self.editor.setExtraSelections(selections)
                return
            vis_idx = word_idx

        # Word length from the word map built in _build_qt_word_map.
        word_len = 1
        if self.doc and vis_idx < len(self.doc.word_map):
            word_len = max(1, self.doc.word_map[vis_idx].tts_len)

        # Clamp to actual document length.
        doc_obj = self.editor.document()
        doc_len = doc_obj.characterCount()
        if char_pos >= doc_len:
            return
        word_len = min(word_len, doc_len - char_pos - 1)
        if word_len <= 0:
            return

        # Where the voice itself is.  The caret goes there, whatever the lead.
        spoken_pos = char_pos
        if word_idx < len(self._qt_word_map) and self._qt_word_map[word_idx] >= 0:
            spoken_pos = self._qt_word_map[word_idx]

        # Build the selection cursor that spans exactly this word.
        cursor = QTextCursor(doc_obj)
        cursor.setPosition(char_pos)
        cursor.setPosition(char_pos + word_len, _KEEP_ANCHOR)

        # Master switch (Preferences ▸ Reading ▸ Spoken-word highlight): when
        # off, only the persistent user highlights are painted — but cursor
        # tracking, autoscroll, the status line, and the RSVP feed stay alive,
        # so the aid can be disabled without killing the rest of the pipeline.
        paint = bool(self.settings.get("highlight_current_word", True))

        # Optional current-line band: a full-width tint behind the line
        # being read, drawn *under* the word highlight (a reading aid).
        # Tint = the user's line color when set, else the theme's selection.
        if paint and self.settings.get("qt_current_line_highlight", False):
            _line_col = str(
                self.settings.get("qt_current_line_color", "") or ""
            ).strip()
            if _line_col and QColor(_line_col).isValid():
                band = QColor(_line_col)
            else:
                pal = self._effective_palette(self.settings.get("theme", "dark"))
                band = QColor(str(pal.get("sel", "#2c313a")))
            line_fmt = QTextCharFormat()
            line_fmt.setBackground(band)
            # Property id is an int; PyQt6 enums expose it via .value.
            _fw = getattr(_FULL_WIDTH_SEL, "value", _FULL_WIDTH_SEL)
            line_fmt.setProperty(int(_fw), True)
            line_cur = QTextCursor(doc_obj)
            line_cur.setPosition(char_pos)
            line_sel = QTextEdit.ExtraSelection()
            line_sel.format = line_fmt
            line_sel.cursor = line_cur
            selections = selections + [line_sel]

        # The character span of the sentence containing this word.
        gran = str(self.settings.get("highlight_granularity", "word"))
        sent_cursor = None
        if paint and self._qt_sentence_starts:
            ss = self._qt_sentence_starts
            si = self._qt_find_sentence_idx(vis_idx)
            s_word = ss[si] if si < len(ss) else vis_idx
            e_word = (
                ss[si + 1] - 1 if si + 1 < len(ss) else len(self._qt_word_map) - 1
            )
            s_word = max(0, min(s_word, len(self._qt_word_map) - 1))
            e_word = max(s_word, min(e_word, len(self._qt_word_map) - 1))
            s_char = self._qt_word_map[s_word]
            e_char = self._qt_word_map[e_word]
            e_len = 1
            if self.doc and e_word < len(self.doc.word_map):
                e_len = max(1, self.doc.word_map[e_word].tts_len)
            e_char = min(e_char + e_len, doc_len - 1)
            # Under pagination the sentence may straddle the window edge (one end
            # a sentinel -1); fall back to the word-level mark rather than paint a
            # bogus span.
            if s_char >= 0 and e_char > s_char:
                sent_cursor = QTextCursor(doc_obj)
                sent_cursor.setPosition(s_char)
                sent_cursor.setPosition(e_char, _KEEP_ANCHOR)

        # With the master toggle off only the user's own highlights are painted.
        if paint:
            marks = [(self._spoken_word_format(), cursor)]
            if sent_cursor is not None:
                marks.insert(0, (self._spoken_sentence_format(gran), sent_cursor))
            for fmt, span in marks:
                sel = QTextEdit.ExtraSelection()
                sel.format = fmt
                sel.cursor = span
                selections = selections + [sel]
        self.editor.setExtraSelections(selections)

        # Move the (caret-invisible) text cursor to the spoken word so the
        # reading ruler and the resume point track it, then keep the word in a
        # steady reading band.  ensureCursorVisible only nudges the word to the
        # nearest edge — which lets the read line drift down to the bottom and is
        # easy to lose track of — so scroll it into the middle instead (honours
        # the qt_autoscroll preference).
        #
        # COLLAPSED caret, not the word-span cursor: a real selection paints
        # the theme's selection color OVER the ExtraSelection, so the user's
        # highlight_color never showed — every word lit up in the theme's
        # `sel` purple no matter what Preferences said.
        caret = QTextCursor(doc_obj)
        caret.setPosition(spoken_pos)
        self.editor.setTextCursor(caret)
        if self.settings.get("qt_autoscroll", True):
            self._scroll_read_word_into_view(spoken_pos)

        # Status bar: word text + reading progress, unless the speech service
        # has just said something there.
        held = self._speech_message and (
            self.statusBar().currentMessage() == self._speech_message
        )
        if self.doc and word_idx < len(self.doc.word_map) and not held:
            word_text = self.doc.word_map[word_idx].word
            pct = int(100 * word_idx / max(1, len(self.doc.word_map)))
            self.statusBar().showMessage(
                f'▶  “{word_text}”  —  {pct}%  —  {self.settings["tts_rate"]} wpm'  # noqa: RUF001
            )

        # ── RSVP overlay update ─────────────────────────────────────
        if (
            self._rsvp_overlay is not None
            and self._rsvp_overlay.isVisible()
            and self.doc
            and word_idx < len(self.doc.word_map)
        ):
            wm = self.doc.word_map
            vis_idx = min(
                max(0, word_idx + int(self.settings.get('highlight_lead_words', 0))),
                len(wm) - 1,
            )
            prev_word = wm[vis_idx - 1].word if vis_idx > 0 else ''
            curr_word = wm[vis_idx].word
            next_word = wm[vis_idx + 1].word if vis_idx + 1 < len(wm) else ''
            self._rsvp_overlay.update_word(prev_word, curr_word, next_word)

