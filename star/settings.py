"""Persistent settings store and the default settings table."""
import copy as _copy
import logging as _logging

from . import settingsfile as _settingsfile
from ._runtime import *  # noqa: F401,F403

_log = _logging.getLogger("star.settings")

# =============================================================================
# Default settings
# =============================================================================

# Valid values for the "whisper_model" setting — the multilingual Whisper
# sizes both dictation backends resolve by name (the .en variants are
# deliberately left out; star's dictation is language-agnostic).  The GUI's
# Preferences chooser and the TUI's M-x whisper-model both offer this list.
WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"]

#: The newest settings version: the number of the last migration step below
#: (see ``_MIGRATIONS``).  Adding a step means raising this by one.
SETTINGS_VERSION = 3

DEFAULTS: Dict[str, Any] = {
    # Which migration steps a settings file has been through (an integer).  A
    # fresh profile starts at the newest version; a file without the key is
    # version 0.  Written by star, never chosen by the user.
    "settings_version": SETTINGS_VERSION,
    "theme": "galaxy",
    # ── OS colour-scheme / contrast following (Qt GUI) ────────────────────
    # When True, star queries the OS appearance on startup (Qt 6.5+
    # QStyleHints.colorScheme) and, if the user prefers Dark or Light, picks a
    # matching built-in theme — UNLESS the user has explicitly chosen one, in
    # which case their choice always wins (see qt_theme_explicit).  Set False to
    # always honour the saved ``theme`` regardless of the OS appearance.
    "qt_follow_os_theme": True,
    # Set to True the first time the user *deliberately* picks a theme (Choose
    # Theme, Next Theme, or a profile that carries a theme).  Once set, OS
    # auto-detection never overrides the choice.  This is how "do not override
    # an explicit user theme choice" is enforced across launches.
    "qt_theme_explicit": False,
    # Optional-dependency auto-install (star/autodeps.py). auto_install gates the
    # first-run chooser and on-demand fetches; deps_prompted flips true once the
    # chooser has been shown so it never nags again. STAR_NO_AUTOINSTALL overrides.
    "auto_install": True,
    "deps_prompted": False,
    # ── Onboarding & discoverability (Qt GUI) ─────────────────────────────
    # First-run guided tour (star/gui/mixin_tour.py). tour_seen flips true once
    # the tour has been shown (or explicitly skipped) so it never re-triggers on
    # its own; it stays re-runnable from Help ▸ Guided Tour.
    "tour_seen": False,
    # Quiet startup update check (star/update.py). OFF by default to respect
    # privacy and offline use — star never phones home unless the user opts in.
    # When True, star does one best-effort, cached PyPI check shortly after
    # launch and only speaks up if a newer release exists. Help ▸ Check for
    # Updates… always runs a manual check regardless of this setting.
    "auto_check_updates": False,
    # UI chrome language (menus, toolbar, docks).  ISO-639-1 code of a catalog
    # in star/locale/ ("en" = English source, no catalog needed).  See star/i18n.py.
    "ui_language": "en",
    "tts_backend": "auto",  # "auto"|"pyttsx3"|"espeak"|"piper"|"dectalk"|"none"
    "tts_rate": 265,  # words per minute — intentionally brisk
    "tts_volume": 1.0,  # 0.0 – 1.0
    "tts_voice": "",  # empty = system default (auto-resolved per platform)
    "tts_prefer_voice": "eloquence",  # substring of a preferred default voice
    # Voice Manager favorites (F4): starred voice ids.  Must live in DEFAULTS —
    # only known keys are saved, so an unseeded key written at runtime would be
    # gone on the next launch.
    "tts_favorite_voices": [],
    # The user's yes to the OpenEVV (Eloquence) licensing notice, recorded by
    # star.tts.eloquence.install_openevv so the consent dialog is one-time.
    # Must live in DEFAULTS for the same reason as above: without it the yes
    # was dropped on the next launch and the dialog came back.
    "eloquence_license_ack": False,
    "tts_auto_play": False,  # start reading on file open
    "tts_skip_code": True,  # don't read code blocks aloud
    "wrap_width": 0,  # 0 = terminal width
    "tab_width": 4,
    "show_line_numbers": False,
    "syntax_highlight": True,
    "scroll_margin": 3,
    # Legacy Qt font-size override.  0 = defer to qt_font_size (the canonical
    # knob below); a non-zero value wins for back-compat with old settings
    # files and manual edits.  _set_font keeps it in sync on GUI font changes.
    "font_size": 0,
    "ocr_lang": "eng",  # Tesseract language(s), e.g. "eng+spa"
    "braille_table": "en-ueb-g2.ctb",
    "braille_grade2": False,  # opt-in liblouis Grade 2; built-in Grade 1 is default
    "audio_export_format": "wav",  # default audio export container (no ffmpeg needed)
    "audiobook_bitrate": "128k",  # AAC bitrate for M4B audiobook export (needs ffmpeg)
    "last_path": "",
    "recent_files": [],  # list of recently opened paths/URLs
    # Reading statistics & progress: per-document time read, furthest word
    # reached, progress %, session count, and last-read time.
    "reading_stats": {},  # {path: {seconds, words_read, words_total, pct, sessions, last_ts}}
    # Library / bookshelf: metadata for every opened document.
    "library": {},  # {path: {title, format, added, last_opened}}
    # Folder-as-library: directories scanned for documents (e.g. a Dropbox /
    # OneDrive / Syncthing folder).  The library is the filesystem itself, so it
    # syncs across machines for free.  See star/library.py.
    "library_folders": [],  # [absolute folder paths]
    # Conflict-resolution policy when a synced .star/ sidecar diverges between
    # machines: "newest" (newer timestamp wins — the historical last-write-wins
    # behaviour), "highest_progress" (keep the furthest reading position), or
    # "manual" (keep local and surface conflicts).  See star/sync.py.
    "sync_conflict_policy": "newest",
    # Voice & profile presets: named bundles of voice, rate, theme, font,
    # spacing, and highlight settings that can be applied in one step.
    "profiles": {},  # {name: {setting_key: value}}
    # Pronunciation lexicon: spoken-form overrides for specific terms (drug
    # names, anatomy, acronyms) so TTS says them correctly and consistently.
    "pronunciations": {},  # {term: spoken_form}
    "use_pronunciations": True,
    # Optional custom dictionary for Define Word: a JSON file mapping term ->
    # definition (string) or {pos, definition, pronunciation, examples}.  Checked
    # before WordNet, so a reader can layer their own domain glossary on top.
    "dictionary_file": "",
    "highlight_current_word": True,
    "highlight_color": "cyan",  # color of the TTS word highlight
    # Sentence-band color used in "both" highlight granularity.  Empty = follow
    # the theme's selection color (previous behaviour); set a hex like "#3b3f52"
    # for a fixed band that clearly contrasts with the word color.  Both are
    # pickable from View ▸ Reading Aids ▸ Karaoke Highlight….
    "sentence_highlight_color": "",
    # Auto-scroll the reading view to follow the spoken/highlighted word so the
    # reader never loses their place.  Set False to scroll manually.
    "qt_autoscroll": True,
    "gui_width": 1000,
    "gui_height": 700,
    "footnote_mode": "inline",  # "inline" | "deferred" | "skip"
    "epub_show_chapters": True,
    "document_cache": True,
    # (Removed 0.1.26: qt_show_toc / qt_show_notes.  The Contents and Notes
    # docks now derive their visibility per-document — shown only when the
    # document has headings / notes respectively (see _qt_auto_toc_visibility
    # and _qt_auto_notes_visibility) — so an empty pane never steals reading
    # space.  Any stale saved values are simply ignored.)
    "annotations": {},  # {path: [{"char_pos", "word_idx", "anchor", "note", "tags", "cite", "ts", "id", "relations"}]}
    "annotation_filter_presets": {},  # {name: filter-query} saved note filters
    # Knowledge graph: typed relations between annotations across documents.
    "graph": {
        "auto_rebuild_on_annotation_change": True,
        "default_layout": "spring",  # "spring" | "dot" | "neato" | "fdp"
        "node_color_by": "doc",  # "doc" | "tag" | "rel_type"
        "show_orphan_nodes": False,  # include nodes that have no edges
        "concept_domain": "general",  # "general" | "legal" | "medical" | "sociological"
        "last_export_dir": "",
    },
    # Obsidian vault import/export.
    "vault": {
        "last_vault_dir": "",
        "default_link_relation": "SEE_ALSO",  # type for untyped [[wikilinks]] on import
    },
    # ── Video export ─────────────────────────────────────────────────────────
    "video": {
        "resolution": "1280x720",  # WxH for rendered frames
        "theme": "",               # "" = inherit global theme
        "font_scale": 1.0,         # scale factor applied to the render font size
        "subtitles": "soft",       # "soft" | "burn" | "none"
        "last_export_dir": "",
    },
    "citations": [],  # citation library: list of CSL-ish dicts (see _citation_label)
    "whisper_model": "base",  # Whisper model size for dictation/transcription
    "transcribe_timestamps": False,  # prefix [hh:mm:ss] segment times in transcripts
    "whisper_chunk_seconds": 6,  # chunk length for live streaming dictation
    "keybindings": {},  # {default_shortcut: custom_shortcut} GUI remap overrides
    "bookmarks": {},
    "nav_history_size": 50,
    "qt_hidpi": True,
    "qt_font_family": _default_sans_font(),  # sans-serif for reading accessibility
    "qt_font_size": 14,
    # ── Text spacing (WCAG 1.4.12) — Qt GUI ─────────────────────────────
    # Generous, independently adjustable spacing reduces crowding effects
    # for dyslexic and low-vision readers.
    "qt_line_height": 1.5,  # line-height multiplier (1.0 = single)
    "qt_letter_spacing": 0.0,  # extra letter spacing, % of font size (0 = normal)
    "qt_word_spacing": 0.0,  # extra word spacing in px (0 = normal)
    # ── Caret browsing (Qt GUI) ──────────────────────────────────────
    # Show a visible, freely-movable text caret in the read-only document view
    # so the user can navigate by keyboard (arrows / Ctrl+arrows / Home-End),
    # select passages for highlighting, and look up the word under the caret
    # (Define Word). On by default for accessibility; toggle with F7 or
    # View ▸ Caret Browsing. False restores the clean caret-free reader view.
    "qt_caret_browsing": True,
    # ── JAWS-style bare-Ctrl tap to play/pause (Qt GUI) ──────────────
    # Tapping (pressing and releasing) the Ctrl key on its own toggles speech,
    # mirroring the JAWS "Ctrl silences speech" habit.  Using Ctrl as a
    # modifier in a chord (Ctrl+O, etc.) never triggers it.  Set False to
    # disable if it ever misfires.
    "qt_ctrl_pause": True,
    # ── Live HTML preview while editing (Qt GUI) ──────────────────
    # When True, edit mode shows a split pane with a live-rendered HTML
    # preview of the Markdown source beside the editor (debounced).
    "qt_edit_preview": False,
    # ── Autosave / crash recovery (Qt GUI) ────────────────────────
    # When True, star snapshots unsaved edit-mode changes to
    # <config>/recovery/ every ~20 s and offers to recover them on the next
    # launch after a crash or unexpected quit. Set False to disable both the
    # snapshotting and the startup recovery prompt.
    "autosave_recovery": True,
    # ── Large-document pagination (Qt GUI) — see docs/PERFORMANCE.md ───────
    # QTextEdit lays out a whole document's HTML at once; for very large
    # documents that one-shot layout (and every later scroll/repaint) is slow.
    # When this is on AND a document exceeds qt_paginate_threshold_words, star
    # renders only a *window* of pages into the editor at a time, advancing the
    # window as reading / navigation / Find crosses a page boundary.  The full
    # plain text and word map stay in memory so speech, highlighting, caret
    # navigation, and Define-Word remain correct; the word→char map is rebuilt
    # per window (out-of-window words carry a sentinel).  OFF by default: normal
    # documents (and all existing behavior) are completely unaffected, and even
    # opted-in it engages only past the threshold.  See docs/PERFORMANCE.md for
    # the design, the size gate, and the features that degrade under paging.
    "qt_paginate_large_docs": False,
    # Only paginate documents with at least this many words (the size gate).
    # Chosen high so ordinary books/articles always take the unchanged
    # whole-document path; pagination is for the pathologically large outliers.
    "qt_paginate_threshold_words": 60000,
    # Target words per rendered page and how many pages flank the active one in
    # the rendered window (a larger window re-renders less often but lays out
    # more at once).  See star/pagination.py.
    "qt_paginate_words_per_page": 1200,
    "qt_paginate_window_pages": 2,
    # ── Dyslexia-friendly reading aids — Qt GUI ───────────────────
    "qt_dyslexia_font": False,  # prefer a bundled/installed dyslexia-friendly font
    # Reading-font chooser (Preferences ▸ Display ▸ Reading font): "default" (no
    # override), "opendyslexic", "atkinson" (Atkinson Hyperlegible), or "lexend".
    # Fetched on demand from GitHub (OFL) and applied app-wide + in-document.
    "qt_reading_font": "default",
    "qt_current_line_highlight": False,  # band-highlight the line being read
    # Tint of the current-line band; "" = the theme's selection color.
    "qt_current_line_color": "",
    "qt_bionic_reading": False,  # embolden the leading part of each word
    # Highlight Difficult Words overlay (Ctrl+Alt+O).  Seeded here so the
    # toggle's state survives restarts (see tts_favorite_voices note above).
    "qt_vocab_highlight": False,
    # ── Syllable splitting (offline decoding aid, needs pyphen) ────
    # Display-only: inserts a middot between syllables (read·a·bil·i·ty) in the
    # rendered document; never alters the TTS text or the highlight word map.
    "qt_syllable_split": False,      # whether syllable separators are shown
    "qt_syllable_sep": "·",          # the visible separator (U+00B7 middot)
    # ── Reading ruler / typoscope (Qt GUI) ────────────────────────
    # A wide translucent band tracking the caret line — a movable typoscope,
    # distinct from the thin current-line focus tint above.
    "qt_reading_ruler": False,       # whether the ruler overlay is shown
    "qt_ruler_height": 40,           # band height in pixels (16–160)
    "qt_ruler_opacity": 22,          # band opacity, 0–100 (percent)
    # Reading-ruler band color.  Empty = match the spoken-word highlight color;
    # set a hex (e.g. "#ffcc00") for an independent ruler color.  Pickable in the
    # Reading Ruler… dialog.
    "qt_ruler_color": "",
    # ── RSVP (Rapid Serial Visual Presentation) ───────────────────
    # One word at a time displayed at a fixed point — an aid for some dyslexic
    # readers and users with restricted visual fields.
    "qt_rsvp_mode": False,          # whether the floating overlay is shown
    "qt_rsvp_position": "top-center",  # top-left/center/right, center-left/right,
                                     # center, bottom-left/center/right
    "qt_rsvp_font_size": 48,        # point size of the focused word
    # Context words around the focused word — each independently toggleable
    # (some readers want ONLY the single large word).  Replaces the combined
    # pre-0.1.27 qt_rsvp_context switch (migrated in _migrate).
    "qt_rsvp_show_prev": True,      # show the previous word above
    "qt_rsvp_show_next": True,      # show the next word below
    "qt_rsvp_text_color": "",       # focused-word color; "" = light default
    "qt_rsvp_bg_color": "",         # overlay panel color; "" = dark default
    "tui_rsvp_mode": False,         # TUI mirror of the toggle
    "tui_rsvp_position": "top-center",  # same 9-key set, TUI placement
    # ── TUI caret browsing ─────────────────────────────────
    # While reading aloud, the free caret (arrow keys) tracks the spoken word
    # so Enter always resumes "from here".  Set False to keep the caret fully
    # manual during speech.
    "tui_caret_follow_speech": True,
    # ── Karaoke word-highlight tuning — Qt GUI (highlight_speed is shared) ─
    "highlight_style": "background",  # background|underline|box|bold|color
    # Words the painted highlight runs ahead of (+) or behind (-) the voice;
    # 0 paints the word being heard.
    "highlight_lead_words": 0,
    # ── Highlight granularity — TUI + Qt GUI ─────────────
    # "word"     — highlight the single word being spoken (default).
    # "sentence" — highlight the whole sentence being spoken (less flicker).
    # "both"     — tint the sentence and mark the word within it.
    "highlight_granularity": "word",  # word|sentence|both
    # ── Piper neural TTS ───────────────────────────────
    # Path to a Piper voice model (.onnx).  Required for the "piper" backend;
    # the matching .onnx.json config must sit beside it.  Free, offline,
    # neural-quality voices: https://github.com/rhasspy/piper
    "piper_model": "",
    # ── Timestamped subtitle export ────────────────────
    "subtitle_format": "srt",  # srt|vtt — format used when emitting captions
    "subtitle_word_level": False,  # one cue per word instead of per sentence
    "export_subtitles_with_audio": False,  # also write captions on audio export
    "normalize_math": True,
    "recent_files_limit": 20,
    # Abbreviation expansion
    "expand_abbreviations": True,
    "abbrev_expansions": {},  # user overrides: {"abbrev.": "expansion"}
    # Number normalization
    "normalize_numbers": True,
    # Table reading mode
    "table_reading_mode": "structured",  # "structured" | "flat" | "skip"
    # PDF reading order: "reconstruct" rebuilds multi-column reading order and
    # suppresses running headers/footers; "raw" keeps pdfminer's native order.
    "pdf_reading_order": "reconstruct",  # "reconstruct" | "raw"
    # Prefer Pandoc as a first-class importer when it is installed: it handles
    # the office/markup formats it supports (and Pandoc-only types like .rtf,
    # .fb2, .typst, …) in preference to the native loaders. EPUB always stays
    # native (for chapter navigation). Set false to always use native loaders.
    "prefer_pandoc": True,
    # User text highlights (persistent per-document colored annotations)
    "user_highlights": {},  # {path: [{"start": int, "end": int, "color": str}]}
    # Reading position memory
    "tts_auto_resume": True,  # restore position automatically on open
    "reading_positions": {},  # {path: {"offset": int, "pct": int, "ts": str}}
    # Speed presets
    "speed_presets": {
        "skim": 350,
        "normal": 265,
        "study": 200,
        "slow": 150,
    },
    # SSML prosody
    # Off by default: plain-text mode enables pyttsx3 word-boundary callbacks
    # which give accurate word highlighting.  SSML disables those callbacks
    # (character offsets point into the XML string, not the plain text) so the
    # timer runs blind and races ahead of speech.  Enable SSML with the
    # 'ssml-on' command or by setting use_ssml=true in the settings file.
    "use_ssml": False,  # wrap TTS text in SSML for better pausing (opt-in)
    "ssml_sentence_pause_ms": 350,  # pause after . ! ?
    "ssml_clause_pause_ms": 150,  # pause after , ; :
    # Pauses between the parts of a document, in milliseconds at 265 words per
    # minute; they get shorter as the speech gets faster.  0 to 3000; 0 is off.
    "pause_heading_ms": 400,  # after a heading
    "pause_paragraph_ms": 300,  # at a blank line
    "pause_list_item_ms": 150,  # between two list items
    # Highlight timing (fraction of speech rate the cursor advances at).
    # 1.0 = match speech WPM exactly.  The pacing guard in the highlight timer
    # (capped at _MAX_AHEAD words past the last callback-confirmed position)
    # is the true throttle, so running the timer at full speed keeps the
    # highlight tight to the audio instead of lagging behind it.
    "highlight_speed": 1.0,
    # In-process eSpeak-NG (libespeak-ng) highlight latency compensation, in
    # milliseconds.  That backend paces each word highlight to the word's actual
    # audio position reported by the engine; this offset is added to that target
    # so the highlight is not painted slightly *before* the word is heard (which
    # is unavoidable otherwise, because audio reaches the speakers a little after
    # the engine queues it).  Increase it if highlights still run ahead of the
    # audio; lower it toward 0 if they lag behind.
    "espeak_highlight_offset_ms": 120,
    # ── Batch conversion & hot-folder watching ───────────
    # Default output format for batch conversion and the --watch hot-folder
    # (any of: markdown | text | braille; see convert.supported_formats()).
    "batch_format": "markdown",
    "watch_format": "markdown",
    # Hot-folder debounce: a file is only converted once its size has held
    # steady for watch_stable_seconds (polled every watch_poll_interval),
    # so files still being copied in are never read half-written.
    "watch_stable_seconds": 2.0,
    "watch_poll_interval": 0.5,
    # Move each source into <input>/processed/ after a successful conversion
    # (failures always go to <input>/failed/).
    "watch_move_processed": True,
}

# Keys that no longer exist in DEFAULTS but must still LOAD from older
# settings files so a migration step can convert them (a key dropped here
# before the step runs would silently lose the user's value).  The steps'
# save takes each one's line out, so they never persist back out.
_LEGACY_KEYS = frozenset({
    "qt_rsvp_context",  # 0.1.27: split into qt_rsvp_show_prev / _show_next
})

# =============================================================================
# Where each setting is kept
# =============================================================================
#
# settings.toml holds the settings, and reading_data.json what star gathers
# while reading.  Every key of DEFAULTS has one home: the version number at the
# top of settings.toml, one of these nine in reading_data.json, one of the
# names below, or the section [star] under its own name.  Only the file uses
# the names below; star's code says settings.get("tts_rate") as always.

#: What reading_data.json holds, always all nine and nothing else.
READING_DATA_KEYS: Tuple[str, ...] = (
    "reading_positions",
    "bookmarks",
    "annotations",
    "user_highlights",
    "reading_stats",
    "library",
    "recent_files",
    "last_path",
    "citations",
)

#: The settings that share their name with TextWeaver: star's key -> (section,
#: name in the file).
SHARED_NAMES: Dict[str, Tuple[str, str]] = {
    "tts_rate": ("speech", "rate"),
    "tts_prefer_voice": ("speech", "prefer_voice"),
    "tts_auto_play": ("speech", "auto_play"),
    "tts_skip_code": ("speech", "skip_code"),
    "espeak_highlight_offset_ms": ("speech", "latency_offset_ms"),
    "speed_presets": ("speech", "speed_presets"),
    "normalize_math": ("normalization", "math"),
    "expand_abbreviations": ("normalization", "abbreviations"),
    "normalize_numbers": ("normalization", "numbers"),
    "table_reading_mode": ("normalization", "table_mode"),
    "pronunciations": ("normalization", "pronunciations"),
    "use_pronunciations": ("normalization", "use_pronunciations"),
    "abbrev_expansions": ("normalization", "abbrev_expansions"),
    "footnote_mode": ("normalization", "footnote_mode"),
    "highlight_current_word": ("highlight", "enabled"),
    "highlight_color": ("highlight", "color"),
    "sentence_highlight_color": ("highlight", "sentence_color"),
    "highlight_lead_words": ("highlight", "lead_words"),
    "highlight_granularity": ("highlight", "granularity"),
    "highlight_speed": ("highlight", "speed"),
    "tts_auto_resume": ("reading", "auto_resume"),
    "tui_caret_follow_speech": ("reading", "cursor_follows_speech"),
    "nav_history_size": ("reading", "nav_history_size"),
    "theme": ("display", "theme"),
    "wrap_width": ("display", "wrap_width"),
    "tab_width": ("display", "tab_width"),
    "show_line_numbers": ("display", "show_line_numbers"),
    "scroll_margin": ("display", "scroll_margin"),
    "autosave_recovery": ("editing", "autosave_recovery"),
    "recent_files_limit": ("library", "recent_limit"),
}


def _expected_settings() -> List[_settingsfile.Setting]:
    """Return every setting settings.toml may hold, with its place there."""
    def expect(key: str, default: Any, retired: bool = False) -> _settingsfile.Setting:
        section, name = SHARED_NAMES.get(key, ("star", key))
        return _settingsfile.Setting(key, section, name, default, retired)

    shared = [expect(key, DEFAULTS[key]) for key in SHARED_NAMES]
    own = [
        expect(key, default)
        for key, default in DEFAULTS.items()
        if key != "settings_version"
        and key not in READING_DATA_KEYS
        and key not in SHARED_NAMES
    ]
    return shared + own + [expect(key, None, retired=True) for key in _LEGACY_KEYS]


# =============================================================================
# Migration steps
# =============================================================================
#
# A step upgrades a settings file written by an earlier star.  Each one runs
# once per file: when the file's version is below the step's number.  After
# the steps the file is at SETTINGS_VERSION.  Rules for a new step:
#
# * append it to _MIGRATIONS with the next number and raise SETTINGS_VERSION;
# * never change or reorder a released step;
# * it changes the data in place, and returns the notes the user should hear
#   at startup (usually none).  A note puts its meaning in its first 40
#   characters, in words, and ends with a period (several are joined).


def _migrate_early_defaults(data: Dict[str, Any]) -> List[str]:
    """Step 1: the special cases that ran on every load before versions existed.

    Older versions persisted every default into settings.json, which means
    deprecated defaults (the serif ``Georgia`` display font and the lagging
    ``0.85`` highlight speed) would otherwise be pinned forever.  Only values
    that exactly match the old default are replaced.
    """
    if data.get("qt_font_family") == "Georgia":
        # Serif default deprecated for reading-accessibility reasons.
        data["qt_font_family"] = _default_sans_font()
    if data.get("highlight_speed") == 0.85:
        data["highlight_speed"] = 1.0
    # 0.1.27 theme renames (obsidian→galaxy, zed-one-*→one-*): migrate the
    # saved theme and every profile's theme so old settings keep working.
    # Imported lazily — themes.py imports the runtime hub, and settings is
    # constructed very early.
    try:
        from .themes import LEGACY_THEME_ALIASES as _ALIASES
    except Exception:  # pragma: no cover - defensive
        _ALIASES = {}
    if data.get("theme") in _ALIASES:
        data["theme"] = _ALIASES[str(data["theme"])]
    # 0.1.27: the combined RSVP context switch split into independent
    # prev/next toggles — carry the saved value over to both.  Plain
    # assignment (not setdefault): the defaults were already merged in,
    # and the new keys cannot have been user-set while the old key still
    # exists, so the migrated value always wins.
    if "qt_rsvp_context" in data:
        ctx = bool(data.pop("qt_rsvp_context"))
        data["qt_rsvp_show_prev"] = ctx
        data["qt_rsvp_show_next"] = ctx
    for _profile in (data.get("profiles") or {}).values():
        if isinstance(_profile, dict) and _profile.get("theme") in _ALIASES:
            _profile["theme"] = _ALIASES[str(_profile["theme"])]
    return []


def _settings_and_profiles(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return *data* and every stored profile in it, each to be migrated.

    A profile holds copies of settings (``PROFILE_KEYS`` in ``star/stats.py``),
    so a step that changes one of those keys must change the profiles too, or
    loading an old profile would bring the old value back.
    """
    profiles = data.get("profiles")
    stored = profiles.values() if isinstance(profiles, dict) else ()
    return [data, *(p for p in stored if isinstance(p, dict))]


def _migrate_highlight_lead(data: Dict[str, Any]) -> List[str]:
    """Step 2: the highlight paints the word being heard.

    ``highlight_lead_words`` defaulted to 1, one word ahead of the voice, and
    every default is written to the file.  Exactly 1 becomes the new default
    of 0; any other value was chosen by the user and stays.
    """
    for values in _settings_and_profiles(data):
        if values.get("highlight_lead_words") == 1:
            values["highlight_lead_words"] = 0
    return []


# Engines star no longer has: the tts_backend value -> the name users know.
_REMOVED_ENGINES: Dict[str, str] = {
    "festival": "Festival",
    "coqui": "Coqui",
    "elevenlabs": "ElevenLabs",
}


def replace_removed_engine(values: Dict[str, Any]) -> str:
    """Point settings, or a profile, that name a removed engine at ``auto``.

    The saved voice is emptied with it.  ``tts_voice`` is one setting shared
    by every engine, so the engine chosen next would be handed a voice it does
    not have (eSpeak's command line then speaks nothing at all).  A voice
    saved with any other engine, or with no engine, is left alone.

    Returns the removed engine's name, or "" when *values* names none.
    """
    engine = _REMOVED_ENGINES.get(str(values.get("tts_backend")), "")
    if engine:
        values["tts_backend"] = "auto"
        if "tts_voice" in values:
            values["tts_voice"] = ""
    return engine


def _migrate_removed_engines(data: Dict[str, Any]) -> List[str]:
    """Step 3: Festival, Coqui and the ElevenLabs cloud voice left star.

    The ElevenLabs key needs no code here: it is no longer in ``DEFAULTS``, so
    it is dropped while loading, and the save after the steps takes it out of
    the file.
    """
    settings, *profiles = _settings_and_profiles(data)
    for profile in profiles:
        replace_removed_engine(profile)
    engine = replace_removed_engine(settings)
    return [f"Engine now automatic, {engine} is gone."] if engine else []


#: The migration steps in order: (number, step).
_MIGRATIONS: "Tuple[Tuple[int, Callable[[Dict[str, Any]], List[str]]], ...]" = (
    (1, _migrate_early_defaults),
    (2, _migrate_highlight_lead),
    (3, _migrate_removed_engines),
)


def _version_of(raw: Dict[str, Any]) -> int:
    """Return the settings version a file's own contents name.

    A file without the key, or with a value that is not an integer, is
    version 0.  ``true`` and ``false`` are not integers here, although Python
    counts them as 1 and 0.
    """
    version = raw.get("settings_version")
    if isinstance(version, int) and not isinstance(version, bool):
        return version
    return 0


# =============================================================================
# Settings manager
# =============================================================================


def _compact(value: Any) -> str:
    """Return *value* as JSON text, to tell whether it has changed."""
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _json_bytes(value: Any) -> bytes:
    """Return *value* as the JSON star writes to its files."""
    text = json.dumps(value, indent=2, ensure_ascii=False)
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        # A file name that is not UTF-8 (Linux allows one) fits only escaped.
        return json.dumps(value, indent=2).encode("utf-8")


def _read_json(path: Path) -> Dict[str, Any]:
    """Return the JSON object in *path*; ``ValueError`` if it holds none."""
    try:
        raw = json.loads(_settingsfile.patiently(path.read_bytes).decode("utf-8"))
    except RecursionError as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(raw, dict):
        raise ValueError("the file does not hold a JSON object")
    return raw


def _is_there(path: Path) -> bool:
    """Return True if *path* exists, also when it cannot be opened."""
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


def _starts_empty(file: str, names: List[str]) -> str:
    """Return the sentence that names reading data of the wrong kind."""
    instead = "It starts empty." if len(names) == 1 else "They start empty."
    return _settingsfile.wrong_values(file, names, instead)


class Settings:
    """Persistent settings, by the names in ``DEFAULTS``.

    The settings are in settings.toml and the reading data in
    reading_data.json, in the folder of ``SETTINGS_FILE``.  The first start
    after the update makes both from the old settings.json, which is never
    written again.
    """

    def __init__(self):
        # A copy all the way down: star's code changes lists and tables in
        # place, and must never change the defaults with them.
        self._data: Dict[str, Any] = _copy.deepcopy(DEFAULTS)
        # What was wrong with the files, in sentences: the UIs say it once at
        # startup, so a reset never happens invisibly.
        self.load_error: str = ""
        # What a migration changed that the user should know about.  Kept in
        # memory only; the UIs show it once, after the first document has
        # finished loading (take_migration_notes).
        self.migration_notes: List[str] = []
        #: Called with one sentence when a save fails, once in a run for each
        #: file, on the thread that saved.  Each UI sets it.
        self.on_save_failed: Optional[Callable[[str], None]] = None
        self._lock = threading.RLock()
        self._told: set = set()  # files the user knows are not being saved
        self._file = _settingsfile.SettingsFile(
            SETTINGS_FILE, _expected_settings(), version=SETTINGS_VERSION, app="star"
        )
        # Beside the settings file, wherever that is, so a caller that moves
        # SETTINGS_FILE moves all three.
        self._data_path: Path = SETTINGS_FILE.with_name(READING_DATA_FILE.name)
        self._old_path: Path = SETTINGS_FILE.with_name(OLD_SETTINGS_FILE.name)
        self._data_saved = self._data_now()
        self._data_locked = False  # it could not be opened: never write it
        self._use_old = False  # the conversion failed: this run is on settings.json
        self._load()

    @property
    def path(self) -> Path:
        """The file the settings are in: settings.toml, or for one run the old
        settings.json when it could not be converted."""
        return self._old_path if self._use_old else self._file.path

    # ── loading ───────────────────────────────────────────────────────────

    def _load(self) -> None:
        if (
            not _is_there(self._file.path)
            and not _is_there(self._data_path)
            and _is_there(self._old_path)
        ):
            self._first_start()
        else:
            self._read_files()
        # A retired key must never be written back, whatever version the file
        # it came from claimed to be.
        for key in _LEGACY_KEYS:
            self._data.pop(key, None)

    def _read_files(self) -> None:
        """Read settings.toml and reading_data.json, and run the steps due."""
        values, problems = self._file.load()
        self._data.update(values)
        self._data["settings_version"] = self._file.version
        for problem in problems:
            _log.warning("%s %s", problem, problem.reason)
            if problem.kind in ("damaged", "locked"):
                self._told.add(self._file.path.name)
        said = [*problems, *self._read_reading_data()]
        self.load_error = " ".join(said)
        # No file, or one that could not be read, counts as the newest version:
        # no step runs, so a damaged file is never overwritten by a migration.
        if self._file.state == "good" and self._run_steps(self._file.version):
            for key in _LEGACY_KEYS:
                self._file.reset(key)
            self._file.raise_version()
            self.save()

    def _read_reading_data(self) -> List[str]:
        """Read reading_data.json.  Returns what the user should hear of it."""
        name = self._data_path.name
        try:
            raw = _read_json(self._data_path)
        except (FileNotFoundError, NotADirectoryError):
            return []
        except ValueError as exc:  # broken JSON, or text that is not UTF-8
            _log.warning("Could not read %s: %s", self._data_path, exc)
            backup = _settingsfile.keep_copy(self._data_path)
            return [
                f"Damaged {name}. "
                + (f"A copy is {backup}. " if backup else "")
                + "Notes and reading places start empty."
            ]
        except OSError as exc:
            # It may be a good file that another program holds.
            _log.warning("Could not open %s: %s", self._data_path, exc)
            self._data_locked = True
            self._told.add(name)
            return [
                f"Cannot open {name}. Notes and reading places start empty, "
                "and changes to them are not saved."
            ]
        wrong = []
        for key in READING_DATA_KEYS:
            if key not in raw:
                continue
            if _settingsfile.right_kind(raw[key], DEFAULTS[key]):
                self._data[key] = raw[key]
            else:
                wrong.append(key)
        self._data_saved = self._data_now()
        return [_starts_empty(name, wrong)] if wrong else []

    def _run_steps(self, file_version: int) -> bool:
        """Run the migration steps a file at *file_version* has not had.

        Returns True when any ran.  A file from a newer star is left alone,
        number included.
        """
        pending = [step for number, step in _MIGRATIONS if file_version < number]
        for step in pending:
            self.migration_notes.extend(step(self._data))
        if pending:
            self._data["settings_version"] = SETTINGS_VERSION
        return bool(pending)

    # ── the first start after the update ──────────────────────────────────

    def _first_start(self) -> None:
        """Make the two new files from the old settings.json, once."""
        old = self._old_path.name
        said: List[str] = []
        ran = False
        damaged = False
        try:
            raw = _read_json(self._old_path)
        except FileNotFoundError:
            return  # it went away just now: a fresh start
        except ValueError as exc:
            _log.warning("Could not read %s: %s", self._old_path, exc)
            damaged = True
            backup = _settingsfile.keep_copy(self._old_path)
            said.append(
                f"Damaged {old}. Defaults are in use."
                + (f" A copy is {backup}." if backup else "")
            )
        except OSError as exc:
            # It may be a good file that another program holds.  New files made
            # from the defaults would put it out of use for good, so this run
            # writes nothing, and the next start tries again.
            _log.warning("Could not open %s: %s", self._old_path, exc)
            self._file.state = "locked"
            self._data_locked = True
            self._told.update((self._file.path.name, self._data_path.name))
            self.load_error = (
                f"Cannot open {old}. Defaults are in use, and changes are not saved."
            )
            return
        else:
            self._take_old(raw)
            self._data["settings_version"] = _version_of(raw)
            ran = self._run_steps(_version_of(raw))

        values: Dict[str, Any] = {}
        wrong: List[str] = []
        for key in self._file.settings:
            if key in _LEGACY_KEYS:
                continue
            try:
                values[key] = self._file.fitted(key, self._data.get(key))
            except ValueError as exc:
                _log.warning("Not converted, its default is used: %s", exc)
                values[key] = self._file.fitted(key, None)
                wrong.append(key)
        gathered = {key: self._data.get(key) for key in READING_DATA_KEYS}
        wrong_data = [
            key for key, value in gathered.items()
            if not _settingsfile.right_kind(value, DEFAULTS[key])
        ]
        for key in wrong_data:
            gathered[key] = _copy.deepcopy(DEFAULTS[key])

        def same_data(back: bytes) -> bool:
            return _compact(json.loads(back.decode("utf-8"))) == _compact(gathered)

        problems = self._file.convert(
            values,
            version=self._data["settings_version"],
            always=["theme"] if values.get("qt_theme_explicit") is True else [],
            beside=[(self._data_path, _json_bytes(gathered), same_data)],
        )
        if problems:
            _log.warning(
                "Could not convert %s: %s", self._old_path, problems[0].reason
            )
            said.append(f"Settings not converted. Still using {old}.")
            self._use_old = True
            if ran:
                self._save_old()  # as 0.1.34 did after its steps
        else:
            self._data.update(values)
            self._data.update(gathered)
            self._data_saved = self._data_now()
            if wrong:
                said.append(_settingsfile.wrong_values(old, wrong))
            if wrong_data:
                said.append(_starts_empty(old, wrong_data))
            if not damaged:
                self.migration_notes.append(
                    f"Settings are now in {self._file.path.name}."
                )
        self.load_error = " ".join(said)

    def _take_old(self, raw: Dict[str, Any]) -> None:
        """Take every known key, and the retired ones a step needs, from a
        settings.json.  A table is merged with its default, which may have
        grown."""
        for key, value in raw.items():
            if key in DEFAULTS or key in _LEGACY_KEYS:
                default = DEFAULTS.get(key)
                if isinstance(default, dict) and isinstance(value, dict):
                    value = {**_copy.deepcopy(default), **value}
                self._data[key] = value

    def take_migration_notes(self) -> str:
        """Return the migration notes as one message, once.

        Both UIs call this after the first document load has finished.  The
        notes are forgotten as they are returned; "" means there is nothing
        to say.
        """
        message = " ".join(self.migration_notes)
        self.migration_notes.clear()
        return message

    # ── saving ────────────────────────────────────────────────────────────

    def save(self) -> None:
        """Write what has changed, each file only if something in it did.

        Never raises: a failure is logged, and said once in a run.
        """
        with self._lock:
            if self._use_old:
                self._save_old()
                return
            failed = []
            if not self._save_settings():
                failed.append(self._file.path.name)
            if not self._save_reading_data():
                failed.append(self._data_path.name)
        for name in failed:
            self._say_not_saved(name)

    def _save_settings(self) -> bool:
        """Write the settings that changed since they were read or saved."""
        for key in self._file.settings:
            if key in _LEGACY_KEYS or key not in self._data:
                continue
            try:
                self._file.set(key, self._data[key])
            except ValueError as exc:
                _log.warning("Not saved to %s: %s", self._file.path, exc)
        if self._file.change_to("qt_theme_explicit") is True:
            # A theme the user picked stays theirs when the default changes.
            try:
                self._file.set("theme", self._data.get("theme"), force=True)
            except ValueError as exc:
                _log.warning("Not saved to %s: %s", self._file.path, exc)
        problems = self._file.save()
        for problem in problems:
            # Otherwise fully silent: preferences would appear to save and be
            # gone on the next launch.
            _log.warning("%s %s", problem, problem.reason)
        return not problems

    def _data_now(self) -> Dict[str, str]:
        """Return each of the nine as text, to compare with what was saved."""
        return {
            key: _compact(self._data.get(key, DEFAULTS[key]))
            for key in READING_DATA_KEYS
        }

    def _save_reading_data(self) -> bool:
        """Write reading_data.json if one of its nine values changed."""
        try:
            now = self._data_now()
            if now == self._data_saved:
                return True
            if self._data_locked:
                raise OSError("the file could not be opened at the start")
            _settingsfile.write_safely(self._data_path, _json_bytes(
                {key: self._data.get(key, DEFAULTS[key]) for key in READING_DATA_KEYS}
            ))
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            # RuntimeError: another thread changed a table while it was read.
            _log.warning("Could not save %s: %s", self._data_path, exc)
            return False
        self._data_saved = now
        return True

    def _save_old(self) -> None:
        """Write everything to settings.json, as 0.1.34 did.

        Only for a run in which the conversion failed.
        """
        try:
            _settingsfile.write_safely(self._old_path, _json_bytes(self._data))
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            _log.warning("Could not save settings to %s: %s", self._old_path, exc)

    def _say_not_saved(self, name: str) -> None:
        """Tell the UI that a file could not be saved, once in a run."""
        if name in self._told or self.on_save_failed is None:
            return
        self._told.add(name)
        try:
            self.on_save_failed(f"Could not save {name}.")
        except Exception:
            _log.exception("Could not say that %s was not saved", name)

    # ── single settings ───────────────────────────────────────────────────

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self.save()

    def reset(self, key: str) -> None:
        """Put a setting back to its default, and take its line out of the file."""
        if key == "settings_version":
            return  # star's own, and always written
        value = _copy.deepcopy(DEFAULTS[key])
        with self._lock:
            self._data[key] = value
            if key in self._file.settings:
                self._file.reset(key)
        self.save()

    def describe(self, key: str) -> _settingsfile.Description:
        """Return a setting's names, its kind, its default and its file."""
        if key in self._file.settings:
            return self._file.describe(key)
        default = _copy.deepcopy(DEFAULTS[key])
        file = self._data_path if key in READING_DATA_KEYS else self._file.path
        return _settingsfile.Description(
            file.name, "", key, key, _settingsfile.kind_of(default), default
        )

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.set(key, value)
