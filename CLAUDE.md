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

## macOS variant

Lives on the `macos-variant` branch. Two ways to run it, see `docs/MACOS.md`:
from source, strictly the same flow as Windows/Linux (`python
setup_desktop.py` → `python launcher.py`, or the double-click
`StemTube Desktop.command`), and the packaged app (next section).
Platform facts baked into the code:

- **Intel mac (incl. Hackintosh): torch/torchaudio pinned to 2.2.2** — the
  last release with macOS x86_64 wheels (`setup_desktop.py`). **Apple
  Silicon: pinned to 2.7.0**, the Linux engine's pin, for the same reason
  (from 2.8 torchaudio needs torchcodec + FFmpeg shared libs and Demucs dies
  at `load_track`). Built and validated on an M1 in January 2027 (see the
  Apple Silicon gotchas below).
- **madmom**: PyPI 0.16.1 doesn't build under PEP 517 on macOS either → git
  build with `--no-build-isolation` (same recipe as the Linux AppImage).
  Requires Xcode CLT (clang); setup checks for it.
- **ffmpeg**: `core/config.py` resolves `/opt/homebrew/bin` (arm64) and
  `/usr/local/bin` (Intel) explicitly, because Finder-launched apps don't
  have the brew prefixes in PATH — then `core/ffmpeg/bin/` (gitignored),
  where `setup_desktop.py` drops static ffmpeg/ffprobe builds on Intel.
- **Device**: CPU by default everywhere on macOS. MPS (M1+) is opt-in via
  `STEMTUBE_USE_MPS=1` (`core/stems_extractor.py: _pick_device`), with
  `PYTORCH_ENABLE_MPS_FALLBACK=1` set automatically; flip the default only
  after validation on real Apple Silicon hardware. MSST stays CUDA-only.
- **faster-whisper** is best-effort on Intel mac (pip may have to walk back
  to an older ctranslate2 with an x86_64-mac wheel); lyrics detection
  degrades gracefully when missing. Validated working in December 2026
  (faster-whisper 1.2.1, ctranslate2 4.9.1, onnxruntime 1.23.2).
- `app.py: configure_gpu_and_restart()` short-circuits on Darwin (no
  cuDNN/LD_LIBRARY_PATH logic, no re-exec).

### macOS distribution (app + engine) — `macos-installer/`

Same model as Windows (Tauri shell + backend zip) and Linux (.deb + AppImage):
- **`StemTube Desktop.app`** (`app/main.swift`, built by `build-app.sh` with
  `swiftc` only, universal, ad-hoc signed, shipped as a ~300 KB `.dmg`). No
  engine inside. It downloads the engine, starts `engine/run.sh` (which runs
  **`app.py` directly, like the Tauri shell — no Tk, `launcher.py` is the
  from-source path only**), opens the browser, and is the control window.
- **The engine** (`build-engine.sh` → `StemTube-engine-macos-<arch>.tar.gz`):
  python-build-standalone + `setup_desktop.py --no-venv --bundle-ffmpeg` +
  `git archive` of ONE commit, unpacked into
  `~/Library/Application Support/StemTube Desktop/engine/{python,app,run.sh,
  stemtube-engine.json}`. User data: `…/StemTube Desktop/data`
  (`STEMTUBE_DATA_DIR`). Logs: `~/Library/Logs/StemTube Desktop`.
- **Three update levels**: files → `core/updater.py` with
  `update/manifest-macos.json`; engine → `update/engine-macos.json`
  (`generation`, per-arch url/sha256/size/min_macos), read by the shell at
  every launch; shell → a "newer app" link driven by `app.version` there.
- Release and update procedures: `macos-installer/README.md`.

Rules that keep it correct:
- **An engine is exactly one commit.** `build-engine.sh` uses `git archive`;
  never build one from uncommitted changes. Its `stemtube-engine.json`
  (`commit`, `commit_time`) is the updater's starting point, and the updater's
  state file sits in the engine folder so it dies with a replaced engine.
- **The macOS manifest's base is the commit of the oldest engine in use**
  (`gen_manifest.py <engine_commit> HEAD --out update/manifest-macos.json
  --keep-also-from --engine-index update/engine-macos.json`). The updater
  refuses an install whose commit the manifest does not name: each engine
  entry of `engine-macos.json` carries its `commit`, and `--engine-index`
  turns an engine built between base and target into a starting point
  (and stops on one older than the base). Only commits between base and
  target are safe `also_from` entries; the tool checks that.
- **A git checkout is never patched** (no stamp → `_engine_info()` is None →
  updater off): it would be overwritten. Update it with `git pull`.
- **Bump `ENGINE_GENERATION`** (build-engine.sh + engine-macos.json) for
  anything that is not a file of the app tree: torch, Python, a compiled
  dependency, `run.sh`. Pure-Python additions go through `update/deps.json`.
- `src-tauri/` must not be in the engine tree: its presence is what switches
  `core/config.py` to development mode (user data inside the code tree).

**Gotchas learned building and testing it** (Intel Mac, December 2026):
- **pip splits `PIP_CONSTRAINT` on whitespace.** The engine lives under
  "Application Support/StemTube Desktop": a plain path made every pip call of
  the app fail ("Could not open constraint file: …/Application"). It is
  exported as a `file://` URL (`run.sh`, `setup_desktop.py:
  pin_mac_stack`). Always test the shell with `STEMTUBE_SUPPORT_DIR`
  pointing at a folder **with a space in its name**.
- **Ignored signals survive `exec`.** The shell ignores SIGTERM/SIGINT/SIGHUP
  (handled by dispatch sources) and SIGPIPE; spawned without
  `POSIX_SPAWN_SETSIGDEF` the engine inherited that and did not stop on quit
  (killed after the 3 s grace period).
- **pip caches the wheels it compiles.** tinysoundfont has no Intel-mac
  wheel; a copy compiled earlier on the build machine (deployment target =
  that machine's macOS) was reused and made the whole engine "macOS 15
  only". `--no-cache-dir` for what is compiled at engine build time.
- **Wheel tags are not the truth about the minimum macOS.** onnxruntime is
  tagged `macosx_13_0` and its binary says 13.4; pip also always takes the
  newest-OS wheel (scipy's macOS 14 "Accelerate" build on a macOS 15 builder).
  `engine_tools.py` swaps such wheels for the older-OS build of the same
  version and then measures `minos` on every Mach-O file (`otool -l`).
- **Bytecode caches are stripped from the engine** (they embed the build
  machine's paths, and are a third of the files): the first start after an
  engine install compiles what it imports (35 s instead of 7 s here).
- **`app.py` re-wraps stdout**, and that wrapper is not flushed by
  `os.execv`: the updater's last lines vanished from `engine.log` until
  `restart_now()` flushed first.
- **The updater restarts with `os.execv`: same PID.** The shell's child
  handle stays valid (unlike Windows, see `kill_stray_backends` in
  `main.rs`); engine processes orphaned by a crashed shell are swept at the
  next launch with `pkill -f <engine python path>`.
- **Seeing the window without screen-recording permission**:
  `STEMTUBE_SHELL_SNAPSHOT_DIR` makes the shell write a PNG of its window at
  each state change. With `STEMTUBE_ENGINE_INDEX_URL` (a local
  `python -m http.server`), `STEMTUBE_SUPPORT_DIR` and `STEMTUBE_NO_BROWSER=1`
  the whole install → run → update → quit cycle can be tested unattended; the
  updater side is served by `tools/serve_manifest.py`.
- A checkout and the packaged app both use port 5011 and do NOT share their
  library (checkout = dev mode, data in `core/`).
- **GitHub Actions is disabled for this repository by GitHub** (December
  2026): the Actions page says "currently disabled for this repository,
  reach out to GitHub Support", while `actions/permissions` in the API
  answers `enabled: true`. A pushed tag creates no run, no check suite and no
  error — look at the Actions page before waiting for a run. Consequences:
  `build-macos.yml` has never run, the Intel engine and the `.dmg` on the
  release were built on a Mac and uploaded with `gh release upload`. The
  Apple Silicon engine was built the same way on an M1 and published on
  1 January 2027 (commit `d987180`, generation 1, listed in
  `update/engine-macos.json`). The manifest was left at its target: an engine
  at least as recent as the target has nothing to take, and regenerating it
  for a target that changes no app file would make every installed Mac
  download all its files again. Do not route the build through another
  repository to get around the Actions problem; the owner has to ask GitHub
  Support.

**Gotchas learned building the engine on Apple Silicon** (MacBook Air M1,
8 GB, macOS 14.4, January 2027 — the first arm64 build; don't rediscover
them):
- **numpy must stay 1.26.x on Apple Silicon too.** torch 2.7.0 accepts
  NumPy 2, but madmom is compiled against 1.26 and nothing held numpy
  there: pip installed scipy/librosa releases that require NumPy 2, and the
  madmom install upgraded numpy under the extension it had just compiled
  (`numpy.dtype size changed, may indicate binary incompatibility` at
  import). `setup_desktop.py: pin_mac_stack()` now writes
  `arm-mac-constraints.txt` (torch 2.7.0, torchaudio 2.7.0, numpy 1.26.4),
  the Apple Silicon twin of `intel-mac-constraints.txt`; `build-engine.sh`
  and the engine's `run.sh` export whichever is there. Resulting stack:
  scipy 1.17.1, as on Windows.
- **The smoke test starts the real server: it must not change the engine.**
  The Friend edition upgrades yt-dlp in the background at every start; that
  pip run outlived the test server and rewrote `yt_dlp` while the build was
  cleaning and packing. The test server runs with `PIP_NO_INDEX=1`, and the
  test waits until no process of the engine is left.
- **Nothing generated on the build machine travels.** The Friend edition
  keeps `.secret_key`, `flask_session/` and `logs/` beside `app.py`: its
  first engine was packed with the build Mac's secret key, sessions and
  logs. `build-engine.sh` removes them and **fails** when the app tree holds
  anything but the commit plus `core/ffmpeg/bin/` and `core/deno/`. (This
  edition keeps them in the data folder and never had the problem; the
  check is there for both.)
- **The Apple Silicon engine needs macOS 14.0.** Measured floor: torch
  2.7.0's `libomp.dylib` (even in its `macosx_11_0` wheel), scipy,
  onnxruntime and PyAV are macOS 14 binaries, and `lower-floor` found no
  macOS 11 wheel of the last three (it does not try 12 or 13). An M1 still
  on macOS 11–13 cannot run this engine; the app says so (`min_macos`).
- **A bare Mac has no developer tools.** The first `git` or `clang` call,
  even over SSH, opens the "Command Line Tools" install dialog on the Mac's
  screen; someone has to accept it there.
- **Measured on the M1**: engine build 5 min (15 on the Intel i5), archive
  356 MB, 1.1 GB installed. Shell + engine served from the same Mac:
  installed in 5 s, interface up 12 s after the first start.
- **Validated end to end on that M1**: the shell installed the engine from
  a local index (`STEMTUBE_ENGINE_INDEX_URL`), then a 3-minute sung track
  went through htdemucs_6s on CPU, lyrics (faster-whisper beside torch in
  the server process: no OpenMP clash on Apple Silicon), madmom beats,
  chords, MIDI companions and the mixer artifacts in 4 min 40 s; the mixer
  loaded, and quitting left no process. Not exercised: MPS
  (`STEMTUBE_USE_MPS=1`), an update through `manifest-macos.json`.

**Gotchas learned validating the from-source variant on a real Intel Mac**
(Hackintosh i5-7400, 8 GB, macOS 15 — don't rediscover them):
- **Homebrew has no Intel bottles anymore** — `brew install ffmpeg` compiles
  ffmpeg and all its dependencies from source there. Setup downloads pinned,
  sha256-checked static builds from evermeet.cx instead (`FFMPEG_MAC_INTEL`).
  When bumping the version, update both URLs and both checksums.
- **numpy must stay 1.26.x on Intel** (torch 2.2.2 is a NumPy-1 build) while
  current scipy/librosa require NumPy 2. Setup exports `PIP_CONSTRAINT`
  (`venv/intel-mac-constraints.txt`: torch, torchaudio, numpy; as a
  `file://` URL, see above) so the resolver picks compatible releases. Never
  `pip install` into that venv without it.
- **Intel-mac wheels are disappearing** (llvmlite > 0.45, hence numba > 0.62,
  have none). Setup adds `--only-binary :all: --no-binary demucs` on Intel so
  pip walks back to the last release with a wheel instead of compiling an
  sdist (llvmlite needs LLVM). A new sdist-only pure-Python dependency must
  be added to that `--no-binary` list.
- **Two Intel OpenMP runtimes = dead server.** The torch 2.2.2 and
  ctranslate2 (faster-whisper) wheels each bundle `libiomp5.dylib`. The first
  song with vocals starts lyrics detection, both copies go live in the server
  process and it dies: `OMP: Error #15` or a segfault in `__kmp_suspend`
  (macOS shows "Python quit unexpectedly"). `setup_desktop.py:
  dedupe_intel_mac_openmp()` symlinks every copy to `torch/lib/libiomp5.dylib`
  (dyld then loads it once). A song without vocals never triggers it — always
  test with a sung/spoken track. Re-run the setup after touching
  faster-whisper/ctranslate2/torch in the venv.
- **PyAV 19 breaks faster-whisper (all platforms)**: it removed
  `av.open(metadata_errors=...)`, which faster-whisper <= 1.2.1 still passes
  (`TypeError` on every transcription). Setup pins `av<19`; drop the pin when
  faster-whisper catches up.
- **Safari (WebKit) and the SoundTouch worklet.** WebKit renders with a hard
  128-frame deadline and runs this worklet code 0.2 to 0.9 ms per WSOLA
  sequence depending on whether its JIT optimised it (it varies from one page
  load to the next). Every stem's node used to compute its sequence in the
  SAME quantum (they start together): clicks and a ~11 Hz flutter in Safari,
  nothing in Chrome (256+ frames per callback). `static/wasm/
  soundtouch-worklet.js` now has an opt-in `processorOptions.cushionQuanta`
  ("Burst scheduling" comment): one sequence per quantum, every node emitting
  the same N quanta later, amortised FIFO growth. `audio.js:
  _stCushionQuanta()` passes 16 on WebKit and 0 elsewhere (0 = the original
  code path, bit for bit). Rules: never make the SoundTouch node conditional
  (R2 `fdb3191`); never touch the worklet without running
  `tests/soundtouch_worklet_test.js` (jsc or node, no browser); a quantum
  budget problem cannot be seen in Chrome - test in WebKit.
- **Testing WebKit without Safari's UI**: Safari cannot be scripted without
  the user (no click, no automation by default), and a page that creates a
  second `AudioContext` outside a click hangs forever on `resume()`. A
  30-line WKWebView host compiled with `swiftc` (`mediaTypesRequiringUser
  ActionForPlayback = []`, non-persistent data store, a `WKUserScript` to
  drive the page) runs the real mixer unattended and silently (master gain
  ~0): compare `performance.now()` with `ctx.currentTime` (lost audio = clock
  drift) and timestamp a pass-through AudioWorklet's `process()` calls (late
  renders). Timing varies with machine load: always measure before AND after
  in the same session.
- **Slowed-down playback buffers the song inside the worklet**: source at
  normal rate into SoundTouch at tempo < 1 means the output FIFO grows for as
  long as playback or an A/B loop lasts (design of the hybrid tempo, all
  browsers). The original FIFO reallocated and copied that backlog at every
  sequence; the amortised mode does not, but the memory is still held.
- **madmom's `--no-build-isolation` build needs setuptools in the venv** —
  Python 3.12 venvs don't ship it (`No module named 'setuptools'`). Setup
  installs setuptools + wheel first.
- **python.org Python has no root certificates** until `Install
  Certificates.command` runs: urllib downloads (ffmpeg archive, Demucs
  weights via torch.hub) die with `CERTIFICATE_VERIFY_FAILED`. Setup runs it
  when the CA file is missing (`ensure_macos_ssl_certs`).
- **No Xcode CLT = no `git`, no `python3`**: on a virgin Mac those are stubs
  that pop the CLT install dialog. Don't call them from setup code paths that
  run before the clang check.
- `setup_desktop.py` now exits 1 and lists what failed instead of printing
  "Setup complete!" over pip errors (it used to hide a failed essentials
  batch and a failed madmom build).
- Running from the source tree is "dev mode": user data lives in `core/`, and
  the app rewrites the tracked `core/config.json` (absolute `ffmpeg_path`).
  Never commit that file from a machine that ran the app.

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
