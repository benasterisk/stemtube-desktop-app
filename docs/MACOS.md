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

1. **Python 3.12 from python.org** (the "macOS 64-bit universal2 installer").
   It ships with Tkinter, which the launcher's control window needs.
   Homebrew's python works too, but then also `brew install python-tk@3.12`.
2. **Xcode Command Line Tools** (madmom is compiled from source):
   ```bash
   xcode-select --install
   ```
3. **Homebrew + FFmpeg**:
   ```bash
   brew install ffmpeg
   ```
   The app finds `ffmpeg` in `/opt/homebrew/bin` (Apple Silicon) or
   `/usr/local/bin` (Intel) even when launched from Finder.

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
- **8 GB RAM**: stem separation runs on CPU and is memory-hungry.
  Prefer the `htdemucs` model (4 stems) over `htdemucs_6s`; close other
  applications during extraction. On a 4-core i5-7400 expect roughly
  3–5× the song duration for a separation.
- **faster-whisper (lyrics)** is installed best-effort: its engine
  (ctranslate2) no longer ships Intel-mac wheels in recent versions. If the
  install fails, everything else works — only lyrics detection is disabled.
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

## Known limitations (this phase)

- No `.app` bundle, no code signing, no DMG — launch from Terminal or the
  `.command` file.
- `use_gpu_for_extraction` in the settings has no effect on Intel macs
  (there is nothing to accelerate with).
- The in-app updater behaves exactly as on the other platforms.
