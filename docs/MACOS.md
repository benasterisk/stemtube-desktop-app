# StemTube Desktop on macOS (unpackaged, run-from-source)

Status: **validation phase**. This is the exact counterpart of the Windows /
Linux run-from-source mode (`setup_desktop.py` + `launcher.py`). A packaged
`.app` will come after this variant is validated.

Two hardware targets:

| Target | PyTorch | Compute |
|--------|---------|---------|
| Intel Mac / Hackintosh (x86_64) | pinned **2.2.2** (last release with Intel-mac wheels) | CPU only |
| Apple Silicon (M1 and later, arm64) | latest | CPU by default; MPS opt-in (`STEMTUBE_USE_MPS=1`) |

## Prerequisites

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
  and exports it as `PIP_CONSTRAINT`, so pip picks the newest scipy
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
  here were 4 min 15 s for the same separation, with playback clicks in the
  mixer, because an external APFS hard disk kept the system daemon `apfsd`
  at 90 % of a core. Ejecting the disk fixed both.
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

- Latest torch from PyPI, MPS included. Make sure you run an **arm64**
  Python — `python3 -c "import platform; print(platform.machine())"` must
  print `arm64`, not `x86_64` (Rosetta). Setup warns if it detects Rosetta.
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

- The UI opens in the default browser — **Safari** on most Macs. The mixer
  is the same Web Audio engine as everywhere else (`static/js/poc/audio.js`,
  one SoundTouch AudioWorklet per stem, always in the chain so tempo/pitch
  changes apply live — do not make it conditional, see StemTube_R2
  `fdb3191`).
- **Playback clicks seen during validation (Intel Hackintosh, Safari 27)**
  had two machine-side causes, none in the engine: the output device was
  set to 96 kHz (an `AudioContext` follows the device rate, so twice the
  work per buffer — the same engine is clean on iOS, whose hardware runs at
  48 kHz), and `apfsd` was burning a core (see above). Set the output to
  48 kHz in *Audio MIDI Setup*, then quit and reopen Safari (a context keeps
  the rate it was created with). Final listening confirmation on a clean
  test file was still pending when this was written.

## Known limitations (this phase)

- No `.app` bundle, no code signing, no DMG — launch from Terminal or the
  `.command` file.
- `use_gpu_for_extraction` in the settings has no effect on Intel macs
  (there is nothing to accelerate with).
- **The in-app updater is disabled on macOS** (`core/updater.py`). Its
  manifest is generated from `main`, which does not contain the macOS code
  yet: on a fresh checkout it would overwrite `app.py`, `launcher.py`,
  `core/config.py` and `core/stems_extractor.py` with the Windows/Linux
  versions at the first launch. Update with `git pull` (then re-run
  `python3 setup_desktop.py` if dependencies changed). Re-enable it once
  the macOS variant is on `main` and in the manifests.
