# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Edition: StemTube Desktop (Standard, local files only)

- `edition.py`: `EDITION="standard"`, `HAS_LICENSE=False`
- **No YouTube** — no search, no download, no cookies, no `yt-dlp` dependency
- No licensing / no trial — free desktop app
- Single-user auto-login, LAN-trusted (binds `0.0.0.0` by default)

## Configuration at a glance

| Setting | Value |
|---------|-------|
| Sources | Local file uploads only (MP3/WAV/FLAC/M4A/AAC/OGG/WMA/MP4/AVI/MKV/MOV/WEBM) |
| Licensing | Disabled |
| Beat detection | Madmom (CNN + CRF + downbeat tracking) |
| Chord detection | BTC Transformer on the harmonic stems **after extraction**, snapped to the madmom beat grid and decoded with a Viterbi pass (`core/chord_refiner.py`); the key is estimated from the chords. No chords at import. |
| Auto-login | Yes (single desktop user) |
| Blueprints | 10 (`downloads` kept as a DB-only library blueprint — no yt-dlp) |

## Key modules

| File | Purpose |
|------|---------|
| `edition.py` | `EDITION="standard"`, `HAS_LICENSE=False` |
| `core/audio_analysis.py` | Standalone BPM + key detection (STFT + autocorrelation) |
| `core/stems_extractor.py` | Demucs stem separation |
| `core/madmom_chord_detector.py` | Beat/chord detection with compiled-mode path fix |
| `core/btc_chord_detector.py` | BTC Transformer (170 chord vocabulary) — the only chord engine; `detect_segments()` returns raw `(start, end, label)` with "N" kept; returns no beats |
| `core/chord_refiner.py` | Chords + key after extraction. `update_song_chords(video_id, stems_paths=None, fallback_audio=None)` reads stems, beat grid and BPM from the DB and writes ONLY `chords_data`, `detected_key`, `analysis_confidence`. `analyze_stems()` → `refine()`: harmonic stems mixed with ffmpeg → BTC → grid prepared internally (half-tempo gaps subdivided, stored grid untouched) → snap → Viterbi on triads → thirds settled with the key → richest agreeing label → key from the chords. Runs in `extensions.py` after the beat grid ("Detecting chords..."), on `POST /api/extractions/<id>/chords/regenerate`, after `/beats/regenerate`, and in `utils/analysis/reanalyze_all_chords.py` (backfill, ~5-10 s per song on CPU) |
| `core/audio_analysis.py` (key) | Import-time key is **provisional**: 16384-point STFT restricted to 65–2100 Hz + Krumhansl-Kessler correlation (the old 2048-point/loudest-pitch-class method named nearly every song "F major"); replaced by the chord-based key after extraction |
| `core/live_chart.py` / `core/live_chart_pdf.py` | Live chart, the default of `chart.pdf` (`layout=live`, "PDF" button): the whole song on one A4 page, one cell per bar, parts named from the chord repetition and the stem activity, chords cleaned bar by bar; PDF text in French. Same code as the server edition |
| `core/stem_activity.py` | Per beat, how loud each stem is against its own loud passages, cached in `<stems_dir>/analysis/activity.json`; `sung_flags`, `solo_spans`. Read by the live chart and by `chord_refiner._reread_solos` (chords under a solo read without the soloing stem) |
| `core/chord_chart.py` / `core/chord_chart_pdf.py` | Detailed chart (`chart.pdf?layout=full`, "PDF détaillé" button). Paper chord chart: bars (one cell per beat) under each lyric line, from the stored grid/chords/lyrics, first page = musician's summary (form + chord loop per part, parts found as bar loops); rendered to PDF with reportlab (`GET /api/extractions/<id>/chart.pdf?detail=simple|detailed&transpose=N`) |
| `routes/files.py` | Local file upload endpoint |
| `routes/downloads.py` | Library listing + extraction status (DB only) |
| `routes/extractions.py` | Stem extraction jobs |
| `routes/library.py` | User library management |

## Auto remix and MIDI companion tracks

| Path | Purpose |
|------|---------|
| `core/automix/engine.py` | `remix(stem_paths, out_dir, style, dereverb=None, ...)`: cleaning, per-stem tone and dynamics, style balance, stereo, master; writes stems that sum to the mix. `dsp.py` holds the numpy/scipy blocks, `styles.py` the eight styles and the stem-name to family map, `neutral_reference.json` the target spectra |
| `core/automix/job.py` | Duplicates a library song: new `video_id` (`autoremix_...`), folder named after the new title, analysis columns copied, the source's `drums_full` copied so the mixer's beat snapping matches, MIDI tracks carried over |
| `core/automix/dereverb.py` | Optional vocal de-reverb (anvuew `dereverb_room`, GPL-3.0 weights downloaded to `<user data>/models/dereverb/`), reuses `core.msst` |
| `routes/automix.py`, `static/js/app-automix.js` | `/api/automix` (+ `/styles`, `/status/<id>`), Socket.IO `automix_progress/complete/error`, wand button and dialog in the library |
| `core/midi/transcribe.py` | Stem to notes: `basic_pitch.py` (ONNX port of Spotify Basic Pitch) for pitched stems, attack detection for drums |
| `core/midi/simplify.py` | "Simplified" mode: block chords from the song's `chords_data` and beat grid |
| `core/midi/synths.py` | numba synth engines: analog, fm, wavetable, pluck, organ, drum machine. `soundfont.py` plays GeneralUser GS through tinysoundfont (bank downloaded to `<user data>/models/soundfonts/`, player installed on first need with `--no-deps`). `instruments.py` is the per-stem catalogue (English labels, translated by `static/js/i18n.js`) |
| `core/midi/tracks.py` | The sidecar `<stems_dir>/midi/` (`tracks.json`, `<stem>.mid`, `<stem>.simple.mid`, `<stem>.mp3`, `song.mid`): `build` (`keep_notes=True` renders again without transcribing), `build_for_video`, `update`, `notes_of`, `set_notes`, `describe`, `carry_over` |
| `core/midi/seat.py` | Seats a render in the mix: `bleed_shares`, `targets` (level from a mix model, not from the stem), `process` (family EQ + room), `finish` (level, limiter), `even_velocities` |
| `routes/midi.py`, `static/js/poc/midi.js`, `midi-editor.js` | `/api/midi/<extraction_id>/tracks|track|notes|generate|file/<name>`; lanes as piano rolls, per-track popover, swap button, presets, piano-roll editor |
| `core/retime/warp.py` | `beat_map` (recording time to a regular grid), `splice_plan` + `warp` (WSOLA, same splice points for every stem), `map_notes`, `map_times` |
| `core/retime/job.py`, `routes/retime.py` | `/api/retime/<extraction_id>`: the "(Recalé)" copy of a song (warped stems, pre-rendered `metronome_*.wav` so the mixer does not snap the grid back on the drums, MIDI carried over through `carry_over(notes_map=...)`, timed analysis columns moved) |

MIDI tracks are named `<stem>_midi` in the mixer only: they are added to the meta
payload on every request (`routes/poc_mixer.py: meta`), never to `stems_paths`
and never to the mixer cache signature. Anything iterating `stems_paths`
therefore never sees them.

## Mixer engine: tempo, heard position, chord grid

Same rules as the server edition (`static/js/poc/audio.js`, `static/js/mixer/chord-display.js`).

- **SoundTouch's `tempo` parameter stays at 1.0, always** (`computeParams`). The source is
  read at the tempo ratio (`playbackRate`), slower or faster, and SoundTouch only restores
  the pitch (`pitch = musical pitch / playbackRate`; the metronome gets `1 / playbackRate`).
  A worklet node receives and emits 128 frames per quantum: a time-stretch has nowhere to
  put the difference (the former slow-down path piled it up in the node: clicks after
  ~20 s, a jump on every tempo change, a silent end of song).
- **WebKit gets `processorOptions.cushionQuanta = 16`** (`_stCushionQuanta()`), 0 elsewhere =
  the original worklet path. Never edit `static/wasm/soundtouch-worklet.js` without running
  `node tests/soundtouch_worklet_test.js`; a deadline problem cannot be seen in Chrome.
- **`pos()` is what the sources are READING** and drives transport, loop and recording;
  **`heardPos()` is what is being HEARD** (`pos()` minus `heardDelay()`: the SoundTouch
  node's ~4,850 samples, the WebKit cushion, the device's output latency). Anything that
  must coincide with the music on screen - chords, lyrics, the beat pulse, the Stage
  window - reads `heardPos()`.
- **Chord grid**: cell `i + pad` is the i-th REAL beat of `beat_times` (`_realToGridTime` /
  `_gridToRealTime`); never subtract `beat_offset` seconds from the clock. `pad` puts the
  first downbeat on a bar line, and `_barPhaseFromChords` moves the bar lines when the
  chords clearly change on another beat.
- **Songs without a drum kit** (guitar and voice): the extractor drops a silent drums
  stem, so nothing in `routes/poc_mixer.py` may REQUIRE one (it used to refuse the whole
  preparation: "no drums stem"). `_length_ref` (the kit, else any stem) gives the
  metronome, the count-in, the metronome sounds and the export their length;
  `_rhythm_refs` says what the grid is aligned on: the kit with `groove.snap`, otherwise
  the accompaniment (every stem but the voices) with `groove.follow`, which moves the
  grid as a whole. Snapping each beat to a guitar attack makes the click stumble.
- **Bars and time signature**: the chord grid draws bars of `max(beat_positions)` beats
  (`_barLength`, 3 for a waltz) and the mixer header shows it as `N/4` (`poc/main.js`).
  The detection only tells three beats from four: the lower figure is always 4.
- **A failed extraction stays visible**: the `extraction_error` event carries `video_id`
  (the library lists songs, not extractions), the page shows a message and reloads the
  list, and `GET /api/downloads` repeats the last failure of the song as
  `extraction_error` (`last_extraction_error` in `extensions.py`, in memory) until the
  song is extracted again.

## In-app updater: what an update brings

`static/update-notes.json` tells the user, in words, what each delivery brings. Entries are
newest first: `{"id": next whole number, "date": "YYYY-MM-DD", "fr": {"title", "items": [...]},
"en": {...}}`. The file ships with the code like any other, so an install always holds the
notes of the code it runs.

- **Every delivery adds an entry**, committed with the change and before the manifest is
  generated. `tools/gen_manifest.py` copies the entries into the manifest (`notes`) and
  refuses to replace a manifest when the notes have no newer id than at the previous target
  (`--no-notes` only for an update nobody can notice). Write for the person who uses the app:
  what changes for them, no file or function names.
- `core/updater.py`: `load_notes()` reads the file on disk; `get_status()` returns `notes`
  (the latest 5) and `unseen_notes` (ids above the state key `notes_seen`). An install that
  took an update and has no mark is shown the recent entries once; a fresh install is shown
  none, and marks the entries it came with as read when it takes its first update.
- `static/js/update-notes.js` (loaded by `index.html`): the window shown when the app opens
  with unread entries (closing it posts `/api/admin/update-notes-seen`), the list in
  Settings > Updates, the summary under "Check for updates". Each entry may carry its
  text in other interface languages under `"texts": {"de": {...}, ...}` (`fr` and `en` stay on the
  entry): the app language picks one, English
  when it is missing.

## Interface languages

The interface is written in English and shown in 20 languages (the ones of the
website): English, French, Spanish, German, Portuguese (Brazil), Italian, Dutch,
Swedish, Polish, Russian, Ukrainian, Turkish, Arabic, Hindi, Chinese (simplified),
Japanese, Korean, Thai, Vietnamese, Indonesian.

- `static/js/i18n.js` is the first script of every template. It watches the page
  (MutationObserver) and replaces each English text by its entry in
  `static/i18n/<code>.json`, keyed by the English text as the page holds it: text
  nodes, `title` / `placeholder` / `aria-label`..., the messages of `alert()` and
  `confirm()`. The rest of the code knows nothing about it: **keep writing the
  interface in English**, in the templates, the scripts and the server messages.
- The language: `localStorage.stemtube_lang` (the list in Settings, any
  `<select data-lang-picker>`), else the browser's, else English. `?lang=xx` forces
  one for a page. `window.StemTubeI18n`: `lang`, `setLanguage(code)`, `t(text, ...values)`.
- Keys: a plain text; a text with run-time values written `{0}`, `{1}`... (matched as
  a pattern, so `"Error: {0}"` also translates the message it carries); a block that
  mixes text with `<strong>`, `<a>`... as ONE key with `<1>...</1>` tags. A
  translation may pick a form from a number: `{0|note|notes}`.
- Never translated: what belongs to the user (song titles, lyrics, chord symbols,
  user names): the `KEEP` selectors of `i18n.js`, or `translate="no"` on the element.
  A new place that shows user content must be covered by one of the two.
- Code must not read a text back from the page to decide something
  (`el.textContent === 'Yes'`): the page holds the translation. Use a class or a
  `data-` attribute.
- `python tools/i18n.py` lists the texts of the code that have no translation
  (`tools/i18n-ignore.txt`: those left as they are on purpose), `check` verifies the
  placeholders and tags of every dictionary, `stamp` writes a new `DICT_VERSION` in
  `i18n.js` (browsers keep a dictionary in localStorage until it changes: stamp after
  every edit of a dictionary). A screen opened with
  `localStorage.stemtube_i18n_debug = "1"` lists what it shows without a translation
  in `StemTubeI18n.missing`.
- A new text: write it in English, add its key to the 19 dictionaries (same key,
  one translation each), run `check` then `stamp`. A text without an entry simply
  stays in English.
- A pattern key needs fixed text that pins it: `{0} items` would also rewrite any
  untranslated text ending in " items". Give the sentence a part of its own
  (`Total: {0} items`) and write one whole sentence per case in the code instead
  of gluing fragments. A value captured by a pattern is only translated when it
  holds a space: a one-word state ("done") shown inside a sentence needs
  `StemTubeI18n.translate()` in the code (as the server edition does in its mobile stem loader).
- Not translated: the PDF charts (French), the names given to generated copies
  ("Retimed", "Pre-mix"...), the launcher window and the installers.

## Madmom Compiled-Mode Fix

When running as a compiled executable (PyInstaller/Nuitka), madmom cannot find its model files because `os.path.dirname(__file__)` resolves incorrectly. The fix in `core/madmom_chord_detector.py` detects frozen mode and patches `madmom.models.MODEL_PATH` at import time. Build scripts (`nuitka_build.py`, `stemtube-backend.spec`) include `madmom/models/` in the dist.

## Quick Start

```bash
python setup_desktop.py
source venv/bin/activate      # venv\Scripts\activate on Windows
python launcher.py
```

## Linux distribution (AppImage)

Mirrors the Windows model. What the user installs depends on the distro
(`linux-installer/`):
- **Ubuntu/Debian → a `.deb` package** (`linux-installer/deb/`), the real `.exe`
  equivalent: double-click to install → **StemTube Desktop** apps-menu entry +
  a `stemtube` command. First launch opens a GTK window (zenity), detects the
  GPU, downloads the matching engine and runs it with
  `--appimage-extract-and-run` → **no `libfuse2`, no root at run time**.
- **Other distros → the engine AppImage directly** (run with
  `--appimage-extract-and-run`).

**Why not a double-clickable installer AppImage?** On a desktop without
`libfuse2`, double-clicking an `.AppImage` fails ("no application installed for
AppImage bundles") — the file manager can't mount it, and the extract-and-run
fallback only applies from a shell. So the *installer* is a `.deb`; only the
*engine* is an AppImage (launched from the installed `stemtube` command, which
always passes `--appimage-extract-and-run`).

Two self-contained engine AppImages (CPU + GPU) back it, built by
`.github/workflows/build-appimage.yml` (or manually — same steps).
(`stemtube-linux-launcher.sh` is an older curl|bash launcher kept as a
headless/CLI fallback.) See `linux-installer/README.md` to build the `.deb`.

**Build recipe** (per variant):
1. Fetch a relocatable CPython 3.12 from `python-build-standalone` (astral-sh),
   pinned tag `20260807`, `install_only_stripped` archive, into `AppDir/usr/`.
2. `pip install torch torchaudio` from `whl/cpu` (CPU) or `whl/cu124` (GPU),
   then the rest of the deps. `demucs==4.0.1` (4.1.0 removed
   `demucs.separate.load_track`, still imported by `stems_extractor.py`).
3. Copy the app source into `AppDir/usr/src/stemtube`, bundle `ffmpeg`/`ffprobe`
   under `AppDir/usr/bin`, write `AppRun` (sets PATH, `STEMTUBE_DATA_DIR`,
   `FLASK_SECRET_KEY`, then `exec python launcher.py`).
4. Package with `appimagetool --runtime-file runtime-x86_64` (fetch the runtime
   up front — appimagetool's mid-build download fails on any network hiccup).
5. GPU AppImage exceeds GitHub's 2 GB asset limit → `split -b 1900M` into
   `.part0`/`.part1`; the launcher reassembles with `cat`.

**Gotchas learned building this** (don't rediscover them):
- **clang required** — `python-build-standalone`'s sysconfig invokes `clang`
  (not gcc) to compile C extensions; without it madmom fails with
  `No such file: 'clang'`. Install `clang` alongside `build-essential`.
- **madmom** — the `0.16.1` pip release doesn't build under PEP 517 (its
  isolated build env can't see Cython). Use the git build
  (`madmom @ git+https://github.com/CPJKU/madmom@main`, resolves to 0.17.dev0),
  which works and is fine with numpy 2.x.
- **Read-only APP_DIR** — a mounted AppImage is read-only squashfs. Never write
  next to the code (logs, sessions, secret key, bundled dirs); everything
  writable goes under `USER_DATA_DIR`. Test with the **real mounted AppImage**,
  not `APPIMAGE_EXTRACT_AND_RUN=1` (which hides the bug).
- **AVX** — official torch x86_64 wheels require AVX. Won't run in a VM that
  masks it. Test on bare metal, WSL2, or VirtualBox with `--cpu-profile host`.
- **Build on ubuntu-22.04** (glibc 2.35) so the AppImage runs on older distros;
  AppImages run on glibc ≥ their build glibc.
- **WSL2 is the best test env** — build + test CPU + test GPU with real CUDA.
  A process started via `wsl.exe -- bash -c '... &'` dies when the wsl.exe call
  returns; use `systemd-run --unit=X --setenv=HOME=/root ...` for long builds.
