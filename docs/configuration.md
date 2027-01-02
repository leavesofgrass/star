# ⚙️ Configuration

`star` keeps your settings in `settings.toml`, a plain text file you can edit,
and what it gathers while you read in `reading_data.json`. Both are in the same
folder, and star makes each one when it first has something to save.

**The folder:**

| Platform | Folder |
|---|---|
| Linux | `~/.config/star/` |
| macOS | `~/Library/Application Support/star/` |
| Windows | `%APPDATA%\star\` |

Find the exact path of `settings.toml` from the TUI with `M-x settings` (it prints the location in the status line).
Many of these settings are exercised in the [`docs/examples/`](examples/).

> **Optional features install themselves.** Most optional capabilities (neural
> voices, OCR, transcription, richer imports, extra fonts, etc.) fetch what they
> need on demand the first time you use them — no manual `pip install`. This is
> controlled by `auto_install` (see below) and can be turned off globally with
> the `STAR_NO_AUTOINSTALL` environment variable.

---

## The settings file

An example:

```toml
# My reading setup
settings_version = 3

[speech]
rate = 300  # for email

[speech.speed_presets]
skim = 400

[normalization.pronunciations]
CHF = "congestive heart failure"

[highlight]
color = "#00ffff"

[display]
theme = "sepia"

[star]
tts_volume = 0.8
pause_heading_ms = 600
```

- **Only what you changed is written.** A setting that is not in the file has
  its default, so the file stays short. To go back to a default, take the line
  out. A named set such as `speed_presets` works the same way: the file holds
  only the entries that differ.
- **Your comments are kept.** star changes one setting at a time and leaves
  every other line as it was: comments, order, and settings it does not know.
- **Edits count from the next start.** star reads the file when it starts. You
  may edit it while star is open; star reads it again before each save, and
  changes only the settings you changed in star.
- **Text is in quotation marks.** In double quotation marks, a Windows path
  needs each backslash twice. In single quotation marks it is written as it is:
  `piper_model = 'C:\voices\ada.onnx'`.
- **A name with spaces or signs is in quotation marks too,** as in
  `[star.profiles."Evening reading"]` or `"Ctrl+O" = "Ctrl+Shift+O"`.

### The sections

Seven sections hold the settings that
[TextWeaver](https://github.com/leavesofgrass/textweaver) has too, under the
names TextWeaver uses. Each program keeps its own file. Everything else is under `[star]`, with the name in the table
[below](#all-settings-keys). That table, and the rest of these pages, use
star's own names. For these 30, write the name in the file:

`[speech]`

- `rate` is `tts_rate`
- `prefer_voice` is `tts_prefer_voice`
- `auto_play` is `tts_auto_play`
- `skip_code` is `tts_skip_code`
- `latency_offset_ms` is `espeak_highlight_offset_ms`
- `speed_presets` has the same name

`[normalization]`

- `math` is `normalize_math`
- `abbreviations` is `expand_abbreviations`
- `numbers` is `normalize_numbers`
- `table_mode` is `table_reading_mode`
- `pronunciations`, `use_pronunciations`, `abbrev_expansions` and
  `footnote_mode` have the same names

`[highlight]`

- `enabled` is `highlight_current_word`
- `color` is `highlight_color`
- `sentence_color` is `sentence_highlight_color`
- `lead_words` is `highlight_lead_words`
- `granularity` is `highlight_granularity`
- `speed` is `highlight_speed`

`[reading]`

- `auto_resume` is `tts_auto_resume`
- `cursor_follows_speech` is `tui_caret_follow_speech`
- `nav_history_size` has the same name

`[display]`

- `theme`, `wrap_width`, `tab_width`, `show_line_numbers` and `scroll_margin`
  have the same names

`[editing]`

- `autosave_recovery` has the same name

`[library]`

- `recent_limit` is `recent_files_limit`

`settings_version` stands at the top of the file, above every section. The
settings inside a saved profile keep star's own names, such as `tts_rate`.

### When something is wrong with a file

star starts anyway, and says what it found once, at startup:

- **"Damaged settings.toml, line 5."** star uses the defaults, keeps a dated
  copy beside the file, and saves no settings until you fix the file or move it
  away. It never writes over a damaged file.
- **"Cannot open settings.toml."** Another program may be holding it. star uses
  the defaults and saves no settings until you start it again.
- **"Wrong value in settings.toml: [speech] rate."** That one setting has its
  default. The others are used.
- **"Unknown settings kept in settings.toml: [star] name."** Often a spelling
  mistake. star leaves the line in the file.
- **"settings.toml is from a newer star."** star uses what it knows and keeps
  the rest.
- **"Damaged reading_data.json."** star keeps a dated copy, and notes and
  reading places start empty.

If a save fails later, star says "Could not save settings.toml." or "Could not
save reading_data.json." once. The reason is in the log.

### The reading data file

`reading_data.json` holds nine things, and no settings: `reading_positions`,
`bookmarks`, `annotations`, `user_highlights`, `reading_stats`, `library`,
`recent_files`, `last_path` and `citations`. Close star before you edit this
file by hand, since star writes it whole.

---

## Coming from `settings.json`

star 0.1.34 and earlier kept everything in one file, `settings.json`. The first
time a newer star starts, it makes `settings.toml` and `reading_data.json` from
it, checks both, and says "Settings are now in settings.toml." Your
`settings.json` stays where it is, and star never changes it again.

If the new files cannot be made, star says "Settings not converted. Still using
settings.json.", works as before, and tries again at the next start.

**Going back to 0.1.34.** It still finds `settings.json`, and it runs. But that
file has nothing you changed after the update, and that includes new notes,
highlights and reading places. Those stay in the new files.

**With TextWeaver.** TextWeaver reads star's new files from beta 9. An older
TextWeaver imports the old `settings.json`, so it does not see what you changed
after the update.

---

## All settings keys

`tui_*` keys configure the terminal UI and are set from the settings file only
— they have no control in the GUI's Preferences dialog.

The nine keys of `reading_data.json` are in this table too.

| Key | Default | Description |
|---|---|---|
| `settings_version` | `3` | Which one-time upgrades this file has been through. Set by star; leave it alone. When a new star opens an older file, it upgrades the file once, saves it, and says at startup if a choice of yours had to change |
| `theme` | `"galaxy"` | Color theme: `galaxy`, `galaxy-light`, `one-dark`, `one-light`, `dark`, `light`, `contrast`, `high-contrast` (AAA low-vision), `phosphor`, `dracula`, `nord`, `solarized-dark`, `solarized-light`, `gruvbox-dark`, `tokyo-night`, `catppuccin-mocha`, `monokai`, `sepia` (warm e-reader page), `amber` (low-blue dark), `everforest-dark`, `rose-pine`, `kanagawa`, `gruvbox-light`, or the stem of any custom `.css` file in the themes folder (pre-0.1.27 names — `obsidian`, `obsidian-light`, `zed-one-dark`, `zed-one-light` — are migrated automatically). See `qt_follow_os_theme` for automatic light/dark/high-contrast switching |
| `qt_follow_os_theme` | `true` | Qt GUI: on startup, follow the OS light/dark/high-contrast appearance and pick a matching built-in theme — unless the user has explicitly chosen one (see `qt_theme_explicit`). Set `false` to always honor the saved `theme` |
| `qt_theme_explicit` | `false` | Set automatically the first time the user deliberately picks a theme (Choose Theme, Next Theme, or a profile that carries a theme). Once set, OS auto-detection never overrides that choice |
| `auto_install` | `true` | Auto-install optional dependencies on demand (neural voices, OCR, imports, fonts, …). Gates the first-run feature chooser and later on-demand fetches. Set `false` — or set the `STAR_NO_AUTOINSTALL` env var — to disable all automatic installs |
| `deps_prompted` | `false` | Set automatically once the first-run optional-feature chooser has been shown, so it never prompts again (populated automatically) |
| `tour_seen` | `false` | Set automatically once the first-run guided tour has been shown or skipped, so it never re-triggers on its own. The tour stays re-runnable from **Help ▸ Guided Tour** |
| `auto_check_updates` | `false` | Opt in to a quiet, best-effort update check shortly after launch (one cached PyPI query; only speaks up if a newer release exists). Off by default for privacy/offline use — **Help ▸ Check for Updates…** always runs a manual check regardless |
| `ui_language` | `"en"` | UI-chrome language (menus, toolbar, docks): `en`, `es`, `fr`, `de`, `pt`, `ar` (rendered right-to-left). See [Interface language](features.md#interface-language-i18n) |
| `tts_backend` | `"auto"` | TTS engine: `auto`, `pyttsx3`, `applesay` (macOS `say`; the `auto` default on macOS), `qtspeech` (Qt's `QTextToSpeech` — native word-boundary events; new in 0.1.29), `eloquence` (the classic Eloquence voice via OpenEVV, Windows; exact word highlighting — see [Getting Eloquence](features.md#getting-eloquence)), `espeak`, `piper`, `dectalk`, `none` |
| `piper_model` | `""` | Path to a Piper `.onnx` voice model for the `piper` backend (neural, offline). The matching `.onnx.json` must sit beside it. Also honored: `PIPER_MODEL` env var and Piper voice directories. |
| `tts_rate` | `265` | Reading speed in words per minute |
| `tts_volume` | `1.0` | Volume from `0.0` (silent) to `1.0` (full) |
| `tts_voice` | `""` | Voice ID; empty = system default (auto-resolved via `tts_prefer_voice`) |
| `tts_prefer_voice` | `"eloquence"` | Substring of the voice to auto-select when `tts_voice` is empty (favors US English) |
| `tts_favorite_voices` | `[]` | Voice IDs starred in the Voice Manager; favorites sort to the top and are marked with ★ (populated automatically) |
| `eloquence_license_ack` | `false` | Records your yes to the OpenEVV licensing notice, so the Eloquence consent question is asked only once (set automatically; see [Getting Eloquence](features.md#getting-eloquence)) |
| `tts_auto_play` | `false` | Start TTS automatically on file open |
| `tts_skip_code` | `true` | Skip fenced code blocks during TTS |
| `tts_auto_resume` | `true` | Restore the reading position automatically on open |
| `wrap_width` | `0` | Text wrap column; `0` = terminal width |
| `tab_width` | `4` | Spaces per tab character |
| `show_line_numbers` | `false` | Show line numbers in the left margin |
| `syntax_highlight` | `true` | Syntax-highlight code blocks |
| `scroll_margin` | `3` | Lines of context above/below current position |
| `font_size` | `0` | Legacy Qt font-size override; `0` = defer to `qt_font_size` (the canonical knob). A non-zero value wins, for old settings files and manual edits; GUI font changes keep both in sync |
| `ocr_lang` | `"eng"` | Tesseract language code(s) |
| `braille_table` | `"en-ueb-g2.ctb"` | liblouis translation table (only used when `braille_grade2` is true) |
| `braille_grade2` | `false` | Opt in to contracted Grade 2 via liblouis; otherwise the built-in Grade 1 translator is used |
| `audio_export_format` | `"wav"` | Default audio export container (WAV needs no external tools) |
| `audiobook_bitrate` | `"128k"` | AAC bitrate for M4B audiobook export (**File ▸ Export ▸ Audiobook**; needs ffmpeg) |
| `subtitle_format` | `"srt"` | Caption format for subtitle export: `srt` or `vtt` |
| `subtitle_word_level` | `false` | Emit one subtitle cue per word instead of sentence-grouped cues |
| `export_subtitles_with_audio` | `false` | Also write an SRT/VTT caption track next to every audio export |
| `highlight_current_word` | `true` | Highlight the spoken word during TTS (master switch — **Edit ▸ Preferences… ▸ Reading**; off keeps autoscroll, the status line, and RSVP alive but paints no karaoke highlight) |
| `highlight_color` | `"cyan"` | TTS word highlight color (any Qt/CSS color name or `#rrggbb`) |
| `sentence_highlight_color` | `""` | Sentence-band color in the `both` highlight granularity; empty = follow the theme's selection color (pickable in **Edit ▸ Preferences… (Ctrl+,)**, or live via the Command Palette (F2) **Tune Karaoke Highlight…**) |
| `highlight_style` | `"background"` | Qt karaoke highlight style: `background` (filled), `underline`, `box` (wavy underline), `bold`, `color` (colored text) |
| `highlight_lead_words` | `0` | Words the visual highlight leads (`+`) or lags (`-`) the audio; `0` paints the word being heard, `1` the word after it |
| `highlight_granularity` | `"word"` | Highlight by `word`, whole `sentence` (less flicker), or `both` (sentence band + word) |
| `highlight_speed` | `1.0` | Highlight timer speed as a fraction of the voice's own speed; `1.0` = match speech. star measures that speed where the engine can render to a file, and takes `tts_rate` otherwise. With an engine that reports its words, the timer stays within a few words of the last one, so values above `1.0` do not cause runaway drift. |
| `recent_files` | `[]` | Recently opened files (populated automatically) |
| `last_path` | `""` | Path/URL of the most recently opened document (populated automatically) |
| `recent_files_limit` | `20` | Maximum entries in the recent files list |
| `gui_width` | `1000` | Qt window width in pixels |
| `gui_height` | `700` | Qt window height in pixels |
| `qt_font_family` | platform sans-serif | Qt display font family (`Helvetica Neue` / `Segoe UI` / `DejaVu Sans`); serif faces are discouraged for accessibility |
| `qt_font_size` | `14` | Qt display font size in pt (canonical; see the legacy `font_size` override above) |
| `qt_hidpi` | `true` | Enable high-DPI scaling in the Qt GUI |
| `qt_ctrl_pause` | `true` | Tap the `Ctrl` key alone to play/pause speech (JAWS habit); chords like `Ctrl+O` never trigger it |
| `qt_edit_preview` | `false` | Show a live-rendered HTML preview beside the editor in edit mode (toggle with `Ctrl+Shift+Z`) |
| `autosave_recovery` | `true` | Snapshot unsaved edit-mode changes to `<config>/recovery/` every ~20 s and offer to recover them on the next launch after a crash or unexpected quit. Set `false` to disable snapshotting and the recovery prompt |
| `qt_caret_browsing` | `true` | Show a movable text caret in the read-only document view for keyboard navigation, passage selection, and Define Word (toggle with `F7` or **View ▸ Caret Browsing**) |
| `qt_autoscroll` | `true` | Auto-scroll the reading view to keep the spoken/highlighted word visible; set `false` to scroll manually |
| `reading_stats` | `{}` | Per-document reading time, progress, and session counts (populated automatically) |
| `library` | `{}` | Library/bookshelf metadata for every opened document (populated automatically) |
| `library_folders` | `[]` | Folders scanned as a folder-as-library (e.g. a Dropbox/OneDrive/Syncthing directory); the filesystem is the library, so it syncs across machines for free |
| `sync_conflict_policy` | `"newest"` | How to resolve a synced `.star/` sidecar that diverges between machines: `newest` (newer timestamp wins — the classic last-write-wins), `highest_progress` (keep the furthest reading position), or `manual` (keep local and surface conflicts). Annotations always union by id |
| `profiles` | `{}` | Named setting bundles (voice, rate, theme, font, spacing, highlight) saved via Edit ▸ Save Current Settings as Profile… |
| `pronunciations` | `{}` | Pronunciation lexicon: `{term: spoken form}` applied before other TTS normalization |
| `use_pronunciations` | `true` | Apply the pronunciation lexicon while reading |
| `dictionary_file` | `""` | Path to a custom JSON dictionary for Define Word (`{term: definition}` or `{term: {pos, definition, pronunciation, examples}}`); checked before WordNet |
| `qt_line_height` | `1.5` | Qt line-height multiplier (WCAG 1.4.12). Adjust in **Edit → Preferences… → Fonts**, or press `Ctrl+Alt+W` for the Text Spacing dialog (hidden shortcut) |
| `qt_letter_spacing` | `0.0` | Qt extra letter spacing, percent of font size (`0` = normal) |
| `qt_word_spacing` | `0.0` | Qt extra word spacing in pixels (`0` = normal) |
| `qt_dyslexia_font` | `false` | Prefer an installed dyslexia-friendly font (OpenDyslexic / Atkinson Hyperlegible / Lexend / Comic Sans) when available |
| `qt_reading_font` | `"default"` | Reading-font override (**Preferences ▸ Display ▸ Reading font**): `default` (none), `opendyslexic`, `atkinson` (Atkinson Hyperlegible, for low vision), or `lexend`. Fetched on demand and applied app-wide + in-document |
| `qt_current_line_highlight` | `false` | Tint the line being read with a focus band |
| `qt_current_line_color` | `""` | Color of the current-line tint; empty = the theme's selection color (swatch in **Preferences ▸ Reading Aids**) |
| `qt_bionic_reading` | `false` | Embolden the leading part of each word (bionic reading) |
| `qt_syllable_split` | `false` | Show words split into syllables (`read·a·bil·i·ty`) as a decoding aid (**View ▸ Reading Aids ▸ Syllable Splitting**; needs `pyphen`). Display-only — speech and highlighting are unaffected |
| `qt_syllable_sep` | `"·"` | The visible separator inserted between syllables (U+00B7 middot) |
| `qt_reading_ruler` | `false` | Show a movable, translucent band (typoscope) that follows the caret to help keep your place |
| `qt_ruler_height` | `40` | Reading-ruler band height in pixels (16–160) |
| `qt_ruler_opacity` | `22` | Reading-ruler band opacity, `0`–`100` (percent) |
| `qt_ruler_color` | `""` | Reading-ruler band color; empty = match `highlight_color` (pickable in **Edit ▸ Preferences… (Ctrl+,)**, or live via the Command Palette (F2) **Tune Reading Ruler…**) |
| `qt_vocab_highlight` | `false` | Highlight uncommon / academic vocabulary (difficult-word overlay; needs `wordfreq`) |
| `qt_rsvp_mode` | `false` | Qt GUI: show the RSVP (Rapid Serial Visual Presentation) overlay — one word at a time at a fixed point |
| `qt_rsvp_position` | `"top-center"` | Qt RSVP overlay placement: `top-left`/`center`/`right`, `center-left`/`right`, `center`, `bottom-left`/`center`/`right` |
| `qt_rsvp_font_size` | `48` | Qt RSVP focused-word point size |
| `qt_rsvp_show_prev` | `true` | Qt RSVP: show the previous word above the focused word (replaces the pre-0.1.27 combined `qt_rsvp_context`, which is migrated) |
| `qt_rsvp_show_next` | `true` | Qt RSVP: show the next word below the focused word — turn both off for only the single large word |
| `qt_rsvp_text_color` | `""` | Qt RSVP: color of the focused word (context words fade the same hue); empty = light default (swatch in **Preferences ▸ Reading Aids**) |
| `qt_rsvp_bg_color` | `""` | Qt RSVP: color of the floating panel (kept translucent); empty = dark default (swatch in **Preferences ▸ Reading Aids**) |
| `tui_rsvp_mode` | `false` | TUI mirror of the RSVP toggle |
| `tui_rsvp_position` | `"top-center"` | TUI RSVP placement (same nine-position set as `qt_rsvp_position`) |
| `tui_caret_follow_speech` | `true` | TUI: while reading aloud, the caret follows the spoken word so Enter resumes from here; a manual caret move gets a ~3-second grace window |
| `annotations` | `{}` | Per-document notes: `{path: [{char_pos, word_idx, anchor, note, tags, cite, ts, id, relations}]}`. Reviewable notes (a highlight and/or a note body) also carry an `sr_state` sub-dict — the spaced-repetition scheduler's per-card memory (next review date, interval, stability, difficulty, reps, lapses), so review scheduling persists across sessions. See [`star/sr.py`](../star/sr.py) (FSRS scheduler) and [`star/annotations.py`](../star/annotations.py) |
| `annotation_filter_presets` | `{}` | Saved note-filter queries, `{name: filter-query}` (populated automatically) |
| `citations` | `[]` | Shared citation library (BibTeX/RIS/CSL-JSON import/export) |
| `graph` | *(nested)* | Knowledge-graph options for typed relations between annotations: `auto_rebuild_on_annotation_change` (`true`), `default_layout` (`"spring"`), `node_color_by` (`"doc"`), `show_orphan_nodes` (`false`), `concept_domain` (`"general"`), `last_export_dir` (`""`) |
| `vault` | *(nested)* | Obsidian vault import/export: `last_vault_dir` (`""`) and `default_link_relation` (`"SEE_ALSO"`, the type given to untyped `[[wikilinks]]` on import) |
| `video` | *(nested)* | Video-export options: `resolution` (`"1280x720"`), `theme` (`""` = inherit global), `font_scale` (`1.0`), `subtitles` (`"soft"` = selectable muxed SRT track, `"none"` = no track), `last_export_dir` (`""`) |
| `whisper_model` | `"base"` | Whisper model size for transcription/dictation: `tiny`, `base`, `small`, `medium`, `large-v3`, or `large-v3-turbo`. Pick it in **Preferences ▸ Voice ▸ Dictation model** (GUI) or `M-x whisper-model` (TUI); `base` ships inside the packaged app, other sizes download once on first use |
| `transcribe_timestamps` | `false` | Prefix each transcript segment with its `[hh:mm:ss]` start time |
| `whisper_chunk_seconds` | `6` | Chunk length in seconds for live streaming dictation |
| `user_highlights` | `{}` | Persistent text highlights per document path |
| `document_cache` | `true` | Cache parsed documents for instant reopening |
| `qt_paginate_large_docs` | `false` | Qt GUI: opt into windowed pagination so only part of a very large document is laid out at a time (much faster first paint). Off by default; see the caveat below. See [Performance](PERFORMANCE.md) |
| `qt_paginate_threshold_words` | `60000` | Only paginate documents with at least this many words (the size gate) — ordinary books/articles always take the unchanged whole-document path |
| `qt_paginate_words_per_page` | `1200` | Target words per rendered page under pagination |
| `qt_paginate_window_pages` | `2` | Pages of context rendered on each side of the active page (a larger window re-renders less often but lays out more at once) |
| `footnote_mode` | `"inline"` | Footnote handling: `inline` (note text spoken at the reference), `deferred` (references removed; the notes are collected as a plain numbered list under a `## Footnotes` heading at the end), `skip` (removed entirely) |
| `pdf_reading_order` | `"reconstruct"` | PDF layout handling: `reconstruct` rebuilds multi-column reading order and suppresses running headers/footers/page numbers; `raw` keeps pdfminer's native box order |
| `prefer_pandoc` | `true` | When Pandoc is installed, prefer it as a first-class importer for the office/markup formats it handles (and Pandoc-only types like `.rtf`, `.fb2`, `.typst`); falls back to native loaders if Pandoc fails. EPUB always stays native (chapter navigation). Set `false` to always use native loaders |
| `epub_show_chapters` | `true` | Include chapter headings in EPUB rendering |
| `normalize_math` | `true` | Convert math expressions to spoken English |
| `normalize_numbers` | `true` | Convert numbers/dates/times/currency to spoken form |
| `expand_abbreviations` | `true` | Expand common abbreviations before TTS |
| `abbrev_expansions` | `{}` | Custom abbreviation overrides |
| `table_reading_mode` | `"structured"` | Table TTS: `structured`, `flat`, `skip` |
| `use_ssml` | `false` | Changes nothing in this version: both interfaces read plain text. star still saves the setting. For pauses, use the three `pause_*_ms` settings below |
| `ssml_sentence_pause_ms` | `350` | Changes nothing in this version, like `use_ssml` |
| `ssml_clause_pause_ms` | `150` | Changes nothing in this version, like `use_ssml` |
| `pause_heading_ms` | `400` | Pause after a heading, in milliseconds at 265 words per minute; shorter at faster rates. `0` to `3000`; `0` is off |
| `pause_paragraph_ms` | `300` | The same after a paragraph |
| `pause_list_item_ms` | `150` | The same between list items |
| `speed_presets` | *(see below)* | Named speed presets |
| `bookmarks` | `{}` | Named bookmarks per document |
| `reading_positions` | `{}` | Saved reading positions per document |
| `nav_history_size` | `50` | Within-session navigation history depth |
| `keybindings` | `{}` | Qt GUI shortcut remaps, `{default_shortcut: custom_shortcut}` |
| `batch_format` | `"markdown"` | Default output format for batch conversion: `markdown`, `text`, or `braille` |
| `watch_format` | `"markdown"` | Default output format for the `--watch` hot-folder: `markdown`, `text`, or `braille` |
| `watch_stable_seconds` | `2.0` | Hot-folder debounce: convert a file only after its size holds steady this long (so files still copying in are never read half-written) |
| `watch_poll_interval` | `0.5` | Hot-folder poll interval in seconds |
| `watch_move_processed` | `true` | Move each source into `<input>/processed/` after a successful hot-folder conversion (failures go to `<input>/failed/`) |

Default speed presets:

```toml
[speech.speed_presets]
skim = 350
normal = 265
study = 200
slow = 150
```

eSpeak-NG highlight timing offset (advanced): `espeak_highlight_offset_ms`
(default `120`; `latency_offset_ms` under `[speech]` in the file) nudges the in-process eSpeak highlight to compensate for
audio-output latency — raise it if highlights lead the speech, lower it toward
`0` if they lag.

Large-document pagination caveat: to keep highlight and difficult-word placement
exact, a document you have saved highlights on — or have the difficult-word
overlay (`qt_vocab_highlight`) enabled on — is rendered whole rather than
paginated, even when `qt_paginate_large_docs` is on.

---

See also: [Usage Guide](usage_guide.md) · [Features](features.md) ·
[Installation](installation.md) · [Architecture](architecture.md).
