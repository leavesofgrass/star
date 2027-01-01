"""What the Qt window and the terminal app both do with the speech service.

Each mixes in :class:`SpeechFrontend`.  It keeps what an interface has to know of
the reading it asked for, and turns the service's news into words of the
document.  Everything here runs on the interface's own thread.

The interface has ``doc``, ``settings`` and ``speech``, its
:class:`~star.tts.manager.SpeechService`, and gives these methods:

* ``_show_spoken_word(word)`` moves the highlight to a word of the word map.
* ``_clear_spoken_word()`` takes the highlight away.
* ``_show_speech_status(text, seldom)`` shows what the service said.  *seldom*
  is True for what the user has to hear about, such as a change of engine.
* ``_mark_cursor()`` notes where the cursor is when the reading pauses.
* ``_moved_cursor_word()`` gives the word at the cursor, or -1 while the cursor
  is where the pause left it.
"""
from __future__ import annotations

from typing import Any, List, Sequence, Tuple

from ..i18n import tr
from ..ttstext import markdown_blocks
from .manager._playback import _word_index_for_event
from .status import FINISHED, PAUSED, RESUMED, STOPPED, Position, Status

__all__ = ["SpeechFrontend"]

#: The number of no reading, for news that is to be ignored.
_NO_READING = 0


class SpeechFrontend:
    """The reading that an interface asked the speech service for."""

    #: True while a reading goes on, and while one is paused.
    _reading = False
    _paused = False
    #: The number of the reading whose news counts.
    _hl_session = _NO_READING
    #: The word being heard, or the one the reading starts at; -1 for none.
    _spoken_word = -1
    #: The word the highlight is on, so that the same word is drawn once.
    _drawn_word = -1
    #: Where the word being heard starts in the text.
    _spoken_from = 0
    #: The utterance being heard, and the first place heard of it.
    _utterance_id: Tuple[int, int] = (0, 0)
    _utterance_from = 0
    #: True when the voice changed while the reading was paused.
    _voice_changed = False
    #: True when the next ``Paused`` is not to be shown.
    _quiet_pause = False
    #: True after a short text, until a reading or a stop.
    _said = False
    #: The text whose blocks were found last, and those blocks.
    _speech_blocks: Tuple[Any, Sequence[Any]] = (None, ())

    # Asking -----------------------------------------------------------------

    def _read_from_word(self, word: int) -> None:
        """Read the document from *word* of its word map on.

        It replaces the reading there is, so this is also how to skip.
        """
        words = self._speech_words()
        if not 0 <= word < len(words):
            word = 0
        self._read_from(words[word].tts_offset if words else 0, word)

    def _read_from(self, start: int, word: int) -> None:
        """Read the document from position *start* on, which is in *word*."""
        self._forget_reading()
        text = self.doc.plain_text or ""
        self._reading = True
        self._spoken_from = self._utterance_from = start
        self._spoken_word = word
        self._hl_session = self.speech.read(text, start, self._blocks_to_read())

    def _pause_reading(self, quiet: bool = False) -> None:
        """Pause.  The interface does not show a *quiet* pause."""
        self._reading, self._paused = False, True
        self._quiet_pause = quiet
        self.speech.pause()

    def _hush(self) -> bool:
        """Be silent before the microphone opens.

        It returns True when a reading was paused for that.
        """
        if self._said:
            self._stop_speech()
        paused = self._reading
        if paused:
            self._pause_reading(quiet=True)
        return paused

    def _resume_reading(self) -> None:
        """Go on where the reading paused, or at the cursor if it has moved."""
        word = self._moved_cursor_word()
        words = self._speech_words()
        if word == self._spoken_word or not 0 <= word < len(words):
            if self._voice_changed:
                self._read_from(self._spoken_from, self._spoken_word)
                return
            self.speech.resume()
        else:
            start = words[word].tts_offset
            # The service knows nothing of what came before the paused
            # sentence, and only a new reading uses a new engine.
            if self._voice_changed or start < self._utterance_from:
                self._read_from(start, word)
                return
            self._spoken_from, self._spoken_word = start, word
            self.speech.resume_at(start)
        self._reading, self._paused = True, False

    def _stop_speech(self) -> None:
        """Stop whatever is being spoken."""
        self._forget_reading()
        self.speech.stop()

    def _say(self, text: str) -> None:
        """Speak a short *text*.  It ends the reading."""
        self._forget_reading()
        self._said = True
        self.speech.say(text)

    def _read_with_new_voice(self) -> None:
        """Use the voice, engine or volume the manager was just given.

        A reading goes on from the word being heard, and a paused one from
        there when it is resumed.
        """
        if self._reading:
            self._read_from(self._spoken_from, self._spoken_word)
        elif self._paused:
            self._voice_changed = True

    def _forget_reading(self) -> None:
        """Have no reading, and ignore what is still to come of the last one."""
        self._reading = self._paused = self._said = False
        self._voice_changed = self._quiet_pause = False
        self._hl_session = _NO_READING
        self._spoken_word = self._drawn_word = -1

    # Text -------------------------------------------------------------------

    def _speech_words(self) -> List[Any]:
        """Return the document's word map, or an empty list."""
        return getattr(self.doc, "word_map", None) or []

    def _lead_words(self) -> int:
        """Return how many words the highlight is ahead of the voice."""
        try:
            return int(self.settings.get("highlight_lead_words", 0))
        except (TypeError, ValueError):
            return 0

    def _find_speech_blocks(self, doc: Any) -> Sequence[Any]:
        """Find the headings, lists and the like of *doc*, and keep them.

        It may run on the thread that loads *doc*, which spares the interface
        the wait.
        """
        text = doc.plain_text
        blocks = markdown_blocks(
            text or "",
            getattr(doc, "markdown", "") or "",
            bool(self.settings.get("tts_skip_code", True)),
            str(self.settings.get("table_reading_mode", "structured")),
        )
        self._speech_blocks = (text, blocks)
        return blocks

    def _blocks_to_read(self) -> Sequence[Any]:
        text, blocks = self._speech_blocks
        if text is self.doc.plain_text:
            return blocks
        return self._find_speech_blocks(self.doc)

    # News -------------------------------------------------------------------

    def _take_speech_news(self) -> None:
        """Take what happened since the last call, oldest first."""
        for news in self.speech.news():
            if news.reading_generation != self._hl_session:
                continue
            if isinstance(news, Position):
                self._take_position(news)
            else:
                self._take_status(news)

    def _take_position(self, position: Position) -> None:
        if position.src_range is None:
            return  # words that star put in: the highlight stays
        start, end = position.src_range
        if position.utterance_id != self._utterance_id:
            self._utterance_id = position.utterance_id
            self._utterance_from = start
        self._spoken_from = start
        word = _word_index_for_event(self._speech_words(), start, end - start)
        if word >= 0 and word != self._drawn_word:
            self._spoken_word = self._drawn_word = word
            self._show_spoken_word(word)

    def _take_status(self, status: Status) -> None:
        text, quiet = status.message, False
        if status.kind in (STOPPED, FINISHED):
            self._forget_reading()
            self._clear_spoken_word()
        elif status.kind == PAUSED:
            self._reading, self._paused = False, True
            quiet, self._quiet_pause = self._quiet_pause, False
            self._mark_cursor()
            text = text or tr("Paused")
        else:
            self._reading, self._paused = True, False
            if status.kind == RESUMED:
                text = text or tr("Resumed")
        if text and not quiet:
            self._show_speech_status(text, bool(status.message))
