# StemTube Desktop on macOS

Two ways to run it:

- **The packaged app** — what users install: a small `StemTube Desktop.app`
  that downloads a self-contained engine on first launch and keeps itself up
  to date. Nothing else to install. See [The packaged app](#the-packaged-app)
  below and `macos-installer/README.md`.
- **From source** — for development: the exact counterpart of the Windows /
  Linux run-from-source mode (`setup_desktop.py` + `launcher.py`). The rest of
  this page, from [Prerequisites](#prerequisites-from-source) on.

Status: validated end to end on an Intel Mac (December 2026), packaged app
included, and published for Intel. **The Apple Silicon engine was built and
tested on an M1 in January 2027 but is not published yet** (see
[Known limitations](#known-limitations)): until it is, the app says on such a
Mac that no engine is published and downloads nothing; run from source
meanwhile.

Two hardware targets:

| Target | PyTorch | Compute |
|--------|---------|---------|
| Intel Mac / Hackintosh (x86_64) | pinned **2.2.2** (last release with Intel-mac wheels) | CPU only |
| Apple Silicon (M1 and later, arm64) | pinned **2.7.0** (same pin as the Linux engine) | CPU by default; MPS opt-in (`STEMTUBE_USE_MPS=1`) |

## The packaged app

Download `StemTube-Desktop-macOS.dmg`, drag **StemTube Desktop** onto
**Applications**, open it. One disk image (about 300 KB) serves every Mac: the
app detects Intel or Apple Silicon and downloads the matching engine — Python
3.12, PyTorch, Demucs, ffmpeg and the application itself, about 470 MB on
Intel — then starts StemTube and opens the browser. The small window that
stays on screen reopens the page and quits StemTube; closing it stops the
engine.

- **Gatekeeper**: the app is not signed with an Apple Developer ID yet, so
  macOS blocks the first launch of a copy downloaded with a browser. On macOS
  15: click *Done*, then *System Settings → Privacy & Security → Open Anyway*.
  On macOS 13/14: right-click the app → *Open*. Or install from the Terminal,
  which avoids the prompt:
  ```bash
  curl -fsSL https://raw.githubusercontent.com/benasterisk/stemtube-desktop-app/macos-variant/macos-installer/install.sh | bash
  ```
- **Requirements**: macOS 13.4 or later on Intel, macOS 14.0 or later on Apple
  Silicon (the floor is measured on the engine's binaries at build time;
  onnxruntime sets it on Intel, torch, scipy, onnxruntime and PyAV on Apple
  Silicon), about 3 GB of disk.
- **Where things are**: engine in
  `~/Library/Application Support/StemTube Desktop/engine`, library and
  settings in `…/StemTube Desktop/data`, logs in
  `~/Library/Logs/StemTube Desktop` (menu *Help → Show Logs*).
- **Updates are automatic**, at two levels. Application files: the in-app
  updater, with a macOS manifest (`update/manifest-macos.json`); it runs at
  start, at most once a day, and from *Settings → Check now*. The engine
  itself (Python, PyTorch…): the app reads `update/engine-macos.json` at each
  launch and replaces the engine when a newer generation is published. The
  library and the settings are never touched.
- **If something goes wrong**: the window says what, with *Try again* and
  *Show logs*. *Help → Reinstall Engine…* downloads the engine again and keeps
  the library.
- **Measured on the validation Mac** (i5-7400, engine served from the same
  machine, so without the download time): verification + unpacking 16 s,
  first start 35 s (Python compiles its modules once), later starts 6–8 s,
  quit immediate. A file update with one new dependency: applied and
  restarted in about 4 s.

Everything from here on is about running from source.

## Prerequisites (from source)

1. **Python 3.12 from python.org** (the "macOS 64-bit universal2 installer";
   3.12.10 is the last 3.12 release with an installer).
   It ships with Tkinter, which the launcher's control window needs.
   Homebrew's python works too, but then also `brew install python-tk@3.12`.
   The python.org build has **no root certificates** until its
   `Install Certificates.command` has run; `setup_desktop.py` runs it for you
   when they are missing (otherwise every model download fails with
   `CERTIFICATE_VERIFY_FAILED`).
2. **Xcode Command Line Tools** (madmom is compiled from source):
   ```bash
   xcode-select --install
   ```
   On a Mac without them, merely typing `git` or `python3` pops the same
   install dialog. Wait for it to finish before running the setup.
3. **FFmpeg**
   - **Apple Silicon**: `brew install ffmpeg` (found in `/opt/homebrew/bin`
     even when the app is launched from Finder).
   - **Intel**: nothing to install. Homebrew no longer publishes Intel
     bottles, so `brew install ffmpeg` would compile ffmpeg and its dozen
     dependencies from source. `setup_desktop.py` downloads static
     `ffmpeg` + `ffprobe` builds (evermeet.cx, the Intel build linked from
     ffmpeg.org; pinned version, sha256-checked) into `core/ffmpeg/bin/`,
     and the app prepends that folder to its PATH. Homebrew is not needed
     at all on Intel. An ffmpeg already in PATH or `/usr/local/bin` still wins.

## Install and run

```bash
git clone https://github.com/benasterisk/stemtube-desktop-app.git
cd stemtube-desktop-app
python3 setup_desktop.py
```

Then either:

```bash
source venv/bin/activate
python launcher.py
```

or double-click **`StemTube Desktop.command`** in Finder (if Finder refuses
to run it: right-click → Open the first time, or
`chmod +x "StemTube Desktop.command"` if the executable bit was lost).

Everything else is identical to Windows/Linux: Flask server on
`http://127.0.0.1:5011`, UI in the default browser, small Tk control window
to quit cleanly.

## Intel Mac / Hackintosh notes

- **torch/torchaudio are pinned to 2.2.2** — PyTorch dropped macOS x86_64
  wheels after that release. Do not `pip install --upgrade torch` in the venv.
- **numpy is pinned to 1.26.4** — torch 2.2.2 is built against NumPy 1.x and
  breaks with NumPy 2, while current scipy/librosa *require* NumPy 2. The
  setup writes `venv/intel-mac-constraints.txt` (torch, torchaudio, numpy)
  and exports it as `PIP_CONSTRAINT` (as a `file://` URL: pip splits that
  variable on spaces, a plain path under "My Projects" breaks it), so pip
  picks the newest scipy
  (1.17.x), librosa (0.11.x)... that still support numpy 1.26. To add a
  package by hand later, keep the same guard rails:
  ```bash
  PIP_CONSTRAINT=venv/intel-mac-constraints.txt venv/bin/pip install --only-binary :all: <package>
  ```
- **Wheels only** — the Python ecosystem is dropping macOS x86_64 wheels one
  project at a time (llvmlite after 0.45, so numba after 0.62, as of
  December 2026). The setup passes `--only-binary :all:` on Intel so pip
  walks back to the last release that still has an Intel wheel instead of
  trying to compile the newest sdist (llvmlite would need a full LLVM).
  Only demucs (pure Python, sdist only) and madmom (git build) are built
  from source.
- **8 GB RAM, 4 cores**: stem separation runs on CPU only and PyTorch uses
  every core at ~100 % until it is done — the machine is sluggish and the
  mixer stutters meanwhile; that is expected, not a fault. Close other
  applications during an extraction.
  Measured on an i5-7400 (macOS 15, 90 s song, December 2026, nothing else
  running): `htdemucs` separation 2 min 26 s (1.6x the song), Demucs
  process peaking at 1.1–1.3 GB of RAM; then lyrics (Whisper tiny) 17 s,
  beat grid (madmom) 20 s, chords + key 2 s, mixer preparation ~25 s —
  3 min 32 s in all. MIDI tracks ~22 s on demand.
  `htdemucs_6s` (6 stems) also works on 8 GB: 2 min 48 s for the same song.
- **Anything else eating a core shows immediately**: the first measurements
  here were 4 min 15 s for the same separation, because an external APFS
  hard disk kept the system daemon `apfsd` at 90 % of a core. Ejecting the
  disk brought it back to 2 min 26 s.
- **The extraction dialog still preselects `htdemucs_6s`** (the shipped
  `core/config.json` default): pick `htdemucs` in the dialog, or set the
  default model in the settings panel once.
- **faster-whisper (lyrics)** is installed best-effort: if no release of
  its engine (ctranslate2) has an Intel-mac wheel anymore, the install
  fails and everything else still works — only lyrics detection is
  disabled. In December 2026 it installs and works (faster-whisper 1.2.1,
  ctranslate2 4.9.1).
- **One OpenMP runtime** — torch and ctranslate2 each ship their own
  `libiomp5.dylib`; loaded together they crash the app the first time
  lyrics are detected ("Python quit unexpectedly", or `OMP: Error #15` in
  the terminal). The setup replaces the duplicates with symlinks to torch's
  copy. If that crash ever comes back after a manual `pip install`, just
  re-run `python3 setup_desktop.py`.
- The **MSST** separation level stays unavailable (it is CUDA-only by design).

## Apple Silicon (M1–M4+) notes

- torch/torchaudio **2.7.0** from PyPI, MPS included. Pinned like the Linux
  engine: from 2.8 on, torchaudio reads and writes audio through torchcodec,
  which needs FFmpeg shared libraries, and Demucs fails at `load_track`.
  Make sure you run an **arm64**
  Python — `python3 -c "import platform; print(platform.machine())"` must
  print `arm64`, not `x86_64` (Rosetta). Setup warns if it detects Rosetta.
- **numpy is pinned to 1.26.4** here too: madmom is compiled against it, and
  without the pin pip upgrades numpy to 2.x under it (madmom then fails at
  import: "numpy.dtype size changed"). The setup writes
  `venv/arm-mac-constraints.txt` (torch, torchaudio, numpy) and exports it as
  `PIP_CONSTRAINT`, exactly as on Intel. To add a package by hand later:
  ```bash
  PIP_CONSTRAINT=venv/arm-mac-constraints.txt venv/bin/pip install <package>
  ```
- Extraction defaults to **CPU** (already fast on M-chips). To test GPU
  acceleration through Metal/MPS:
  ```bash
  STEMTUBE_USE_MPS=1 python launcher.py
  ```
  `PYTORCH_ENABLE_MPS_FALLBACK=1` is set automatically so the few Demucs ops
  without an MPS kernel fall back to CPU. If results sound wrong or the
  extraction fails, just relaunch without the variable — and report it.
  Once validated on real hardware, MPS can become the default.

## Browser and audio notes

The UI opens in the default browser — **Safari** on most Macs. The mixer is
the same Web Audio engine as everywhere else (`static/js/poc/audio.js`, one
SoundTouch AudioWorklet per stem, always in the chain so tempo/pitch changes
apply live — do not make it conditional, see StemTube_R2 `fdb3191`).

### Safari: clicks and a flutter in the mixer (fixed)

Symptom on the validation Mac (Safari 27, also reproduced on a StemTube_R2
server opened from that Safari): playback clicks and "quavers" about 11 times
a second; the plain MP3 of the same song plays clean; Chrome on the same Mac
is clean.

Cause, measured (not guessed):

- SoundTouch works in bursts: nothing for ~35 render quanta, then one whole
  WSOLA sequence in a single quantum. Nodes started together all hit that
  quantum together: N sequences to compute at once, every 94 ms.
- WebKit renders with a hard 128-frame deadline (2.7 ms at 48 kHz, 1.3 ms at
  96 kHz). Chromium renders 256 frames or more per callback.
- WebKit's speed on this worklet code is erratic: 0.2 ms per sequence when
  its JIT has optimised it, 0.8–0.9 ms when it has not — for the same code,
  from one page load to the next. At 0.8 ms, 4 stems already miss the
  deadline at every sequence.
- Slowed down, it got much worse: the SoundTouch FIFOs moved their whole
  content at every put and reallocated at the exact size every time the
  content grew — and at tempo < 1 the output FIFO holds a backlog that grows
  for as long as the song plays.

Fix (`static/wasm/soundtouch-worklet.js`, opt-in through
`processorOptions.cushionQuanta`, which `audio.js` sets to 16 on WebKit and
0 elsewhere):

- only one node computes its sequence per quantum; the others wait a few
  quanta on a small output cushion. Every node starts emitting 16 quanta
  later (43 ms at 48 kHz) — the same for all stems and the metronome, so
  they stay sample-aligned;
- FIFO buffers of those nodes move only when it is cheap and grow by half;
- the SoundTouch maths are untouched: same samples, in the same order.
  With the option at 0 (Chrome, Edge, Firefox, WebView2) the code path is
  the original one, bit for bit.

Measured in a WebKit host on the validation Mac, real mixer, 9 tracks
(4 stems + 4 MIDI lanes + metronome), audio lost over 10–12 s of playback:

| Playback | Before | After |
|----------|--------|-------|
| normal tempo | 564 ms | under 10 ms |
| tempo 0.8 | 1170 ms | 6–33 ms |
| tempo 0.8, pitch +2 | 1701 ms | 14–19 ms |
| tempo 1.2 | 469 ms | 1–10 ms |

(Lost audio = how far the audio clock fell behind the wall clock; a few
milliseconds is the noise of that measurement. Without any SoundTouch node
the same page loses nothing.)

`tests/soundtouch_worklet_test.js` proves the equivalence without a browser
(same samples, nodes aligned, one sequence per quantum, live tempo/pitch
changes included); run it after any change to the worklet:

```bash
/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc \
    tests/soundtouch_worklet_test.js -- static/wasm/soundtouch-worklet.js
```

The measurements above were taken in a WKWebView host (the same engine);
the result was then confirmed by ear in Safari 27 on the validation Mac
(2026-12-03): clicks and flutter gone.

What it costs on WebKit: sound starts 43 ms later after Play or a seek, and
the playhead leads the sound by that much more than on other browsers.

### Things on the machine that make any Web Audio page worse

- **Output device at 96 kHz**: an `AudioContext` follows the device rate, so
  every deadline is twice as short. 48 kHz in *Audio MIDI Setup* is enough
  (the stems are 44.1 kHz MP3s); quit and reopen Safari afterwards, a
  context keeps the rate it was created with. Do not force another rate
  from the page: with a context rate different from the device, WebKit
  resamples and renders irregularly (measured).
- **A system daemon burning a core**: `apfsd` at 90 % because of an external
  APFS disk, then `bluetoothd` at 97 %, were both seen during validation.
  Check *Activity Monitor* before blaming the app.

### Known limit of the tempo design (all browsers)

Slowed down, the source keeps feeding SoundTouch at normal speed while the
output is consumed slower: the unplayed audio accumulates in the node's
output FIFO for as long as playback (or an A/B loop) goes on. Memory grows
with the time spent slowed down; a seek or a stop/play empties it.

## Known limitations

- **The app is not signed with an Apple Developer ID** (ad-hoc signature):
  Gatekeeper asks the user to allow the first launch, see
  [The packaged app](#the-packaged-app). `macos-installer/build-app.sh` is
  ready for a certificate (`CODESIGN_IDENTITY`, `NOTARY_PROFILE`).
- **The Apple Silicon engine is not published yet.** It was built and tested
  on an M1 in January 2027 (`macos-installer/build-engine.sh`, 5 minutes;
  torch 2.7.0, static arm64 ffmpeg; needs macOS 14.0 or later). The CI
  workflow (`.github/workflows/build-macos.yml`) still cannot build it — the
  repository's Actions page says *"GitHub Actions is currently disabled for
  this repository. Please reach out to GitHub Support for assistance"* (the
  repository setting itself is on; only GitHub can lift it), and the pushed
  tag `macos-v2.3.0` triggered nothing. To publish that engine: run
  `macos-installer/build-engine.sh` on an Apple Silicon Mac, then follow
  *Publishing a release* in `macos-installer/README.md`.
- `use_gpu_for_extraction` in the settings has no effect on Intel macs
  (there is nothing to accelerate with).
- **A git checkout is never updated by the in-app updater** (`core/updater.py`
  only patches the packaged engine, which knows the commit it was built
  from; a checkout would have its files overwritten). Update a checkout with
  `git pull`, then re-run `python3 setup_desktop.py` if dependencies changed.
- **A checkout and the packaged app do not share their library**: from source,
  user data lives in the checkout (`core/`, "development mode"); the app keeps
  it in `~/Library/Application Support/StemTube Desktop/data`. Both use port
  5011, so only one can run at a time.
