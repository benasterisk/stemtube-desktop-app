#!/usr/bin/env python3
"""
StemTube Desktop — Setup Script (Windows / Linux / macOS)
=========================================================
Automated setup for desktop deployment.
Creates venv, installs dependencies, downloads models, configures FFmpeg.

Usage:
    python setup_desktop.py              # Auto-detect GPU and install
    python setup_desktop.py --cpu-only   # Force CPU-only (smaller install)
    python setup_desktop.py --skip-models # Skip ML model pre-download

Requirements:
    - Python 3.12+ (python.org installer — NOT the Windows Store version,
      and on macOS NOT the Homebrew python unless python-tk is installed too)
    - Internet connection for downloading dependencies
    - ~4GB disk space (CPU) or ~8GB (GPU with models)

macOS notes:
    - Intel Macs (incl. Hackintosh): PyTorch dropped Intel-mac wheels after
      2.2.2, so torch/torchaudio are pinned to 2.2.2 there. Apple Silicon
      (M1+) gets the latest torch (with MPS support built in).
    - Xcode Command Line Tools are required (madmom is compiled from source):
      xcode-select --install
    - FFmpeg comes from Homebrew: brew install ffmpeg
"""

import os
import sys
import platform
import subprocess
import shutil
import argparse
import urllib.request
import zipfile
import tempfile
from pathlib import Path

# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------

VENV_DIR = "venv"
PYTHON_MIN_VERSION = (3, 12)
FFMPEG_WIN_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"

# Static Intel-mac builds (pinned + checksummed): Homebrew no longer ships
# x86_64 macOS bottles, so there is nothing quick to `brew install` there.
FFMPEG_MAC_INTEL = {
    "ffmpeg": ("https://evermeet.cx/ffmpeg/ffmpeg-9.1.zip",
               "9962f7b3c01af9ac89673c91df9ef998343a280ac0857c295e2d2a301820598a"),
    "ffprobe": ("https://evermeet.cx/ffmpeg/ffprobe-9.1.zip",
                "fe81b028c213d6387a5c6b315692b3ceddcd31eb6dae55bbcae257a862573918"),
}

# Static Apple Silicon builds (pinned + checksummed), only used for the
# self-contained engine (--bundle-ffmpeg): a Homebrew ffmpeg is dynamically
# linked to libraries that would not exist on the user's Mac.
FFMPEG_MAC_ARM = {
    "ffmpeg": ("https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1/ffmpeg.zip",
               "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1"),
    "ffprobe": ("https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1/ffprobe.zip",
                "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd"),
}

# Engine mode (macos-installer/build-engine.sh): --no-venv installs into the
# interpreter running this script (a relocatable python-build-standalone)
# instead of ./venv; --bundle-ffmpeg always fetches the static ffmpeg into
# core/ffmpeg/bin, whatever ffmpeg the build machine has.
TARGET_PYTHON = None
BUNDLE_FFMPEG = False

ESSENTIAL_PACKAGES = [
    "flask",
    "flask-login",
    "flask-session",
    "flask-socketio",
    "eventlet",
    "requests",
    "python-dotenv",
    "Pillow",
    "librosa",
    "soundfile",
    "scipy",
    "scikit-learn",
    "faster-whisper",
    "av<19",              # PyAV 19 removed av.open(metadata_errors=...), which
                          # faster-whisper (<= 1.2.1) still passes: every
                          # transcription dies with a TypeError
    "pychord",
    "mir_eval",           # Required by BTC chord detector
    "beautifulsoup4",
    "werkzeug",
    "reportlab",          # Chord chart PDF export (core/chord_chart_pdf.py)
    "psutil",             # System stats (routes/admin_api.py)
]
# msaf is intentionally omitted: it imports scipy.inf which was removed
# in SciPy 1.13+, breaking import. Structure detection falls back gracefully
# when msaf is missing.

PYTORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu"

IS_MAC = platform.system() == "Darwin"
# arm64 = Apple Silicon (M1..M4+); x86_64 = Intel Mac / Hackintosh
MAC_ARM = IS_MAC and platform.machine() == "arm64"
# Last torch/torchaudio release with macOS x86_64 (Intel) wheels.
MAC_INTEL_TORCH_PIN = ["torch==2.2.2", "torchaudio==2.2.2"]
# Apple Silicon: same pin as the Linux engine (.github/workflows/
# build-appimage.yml). From torch 2.8 on, torchaudio.load()/save() go through
# torchcodec, which needs FFmpeg *shared* libraries: Demucs then fails at
# load_track ("TorchCodec is required"). 2.7.0 still reads and writes audio
# through soundfile, has arm64 wheels and supports MPS.
MAC_ARM_TORCH_PIN = ["torch==2.7.0", "torchaudio==2.7.0"]
# torch 2.2.2 is built against NumPy 1.x: NumPy 2 breaks torch <-> numpy.
MAC_INTEL_NUMPY_PIN = "numpy==1.26.4"
# Apple Silicon: torch 2.7.0 accepts NumPy 2, but madmom is compiled here
# against NumPy 1.26 (see install_dependencies), the stack Windows, Linux and
# Intel Macs run on. Unpinned, pip first installs scipy / librosa releases
# that require NumPy 2, and the madmom install then upgrades numpy under the
# extension it has just compiled: "numpy.dtype size changed" at import.
MAC_ARM_NUMPY_PIN = "numpy==1.26.4"
# Projects are dropping macOS x86_64 wheels one by one (llvmlite after 0.45,
# so numba after 0.62). When the newest release only has an sdist, pip tries
# to compile it (llvmlite needs a full LLVM) and the whole batch fails. Restricting pip to wheels makes the resolver walk back to the
# last release that still ships an Intel-mac wheel. demucs 4.0.1 is the one
# pure-Python dependency published as sdist only.
INTEL_MAC_WHEELS_ONLY = ["--only-binary", ":all:", "--no-binary", "demucs"]

# Non-optional pip installs that failed, reported at the end of the setup.
FAILED_INSTALLS = []
# madmom 0.16.1 from PyPI does not build under PEP 517 (its isolated build
# env can't see Cython); the git build (0.17.dev0) works — same fix as the
# Linux AppImage build.
MADMOM_GIT = "madmom @ git+https://github.com/CPJKU/madmom@main"

# CUDA compatibility matrix (same as setup_dependencies.py)
CUDA_MATRIX = [
    {"min": (12, 4), "index": "https://download.pytorch.org/whl/cu124", "cudnn": "nvidia-cudnn-cu12"},
    {"min": (12, 0), "index": "https://download.pytorch.org/whl/cu121", "cudnn": "nvidia-cudnn-cu12"},
    {"min": (11, 8), "index": "https://download.pytorch.org/whl/cu118", "cudnn": "nvidia-cudnn-cu11"},
    {"min": (11, 0), "index": "https://download.pytorch.org/whl/cu117", "cudnn": "nvidia-cudnn-cu11"},
]


def log(msg, level="INFO"):
    prefix = {"INFO": "[+]", "WARN": "[!]", "ERROR": "[X]", "OK": "[v]"}
    print(f"{prefix.get(level, '[*]')} {msg}")


def check_python_version():
    """Verify Python version meets minimum requirements."""
    v = sys.version_info
    if (v.major, v.minor) < PYTHON_MIN_VERSION:
        log(f"Python {PYTHON_MIN_VERSION[0]}.{PYTHON_MIN_VERSION[1]}+ required, found {v.major}.{v.minor}", "ERROR")
        sys.exit(1)
    log(f"Python {v.major}.{v.minor}.{v.micro} OK")


def check_macos_prereqs():
    """Check macOS build prerequisites (compiler, ffmpeg, Rosetta trap)."""
    if not IS_MAC:
        return

    # Python running under Rosetta on Apple Silicon would pull Intel wheels
    # (torch 2.2.2, no MPS) — warn loudly.
    if not MAC_ARM:
        try:
            r = subprocess.run(["sysctl", "-in", "sysctl.proc_translated"],
                               capture_output=True, text=True, timeout=5)
            if r.stdout.strip() == "1":
                log("This Python runs under Rosetta on an Apple Silicon Mac!", "WARN")
                log("Install the arm64 python.org build to get MPS-capable PyTorch.", "WARN")
        except Exception:
            pass

    # Xcode Command Line Tools (clang) — required to compile madmom.
    # /usr/bin/clang always exists on macOS: without the CLT it is a stub that
    # pops the install dialog, so `which clang` proves nothing — ask xcode-select.
    try:
        has_clt = subprocess.run(["xcode-select", "-p"], capture_output=True,
                                 timeout=10).returncode == 0
    except Exception:
        has_clt = bool(shutil.which("clang"))
    if not has_clt:
        log("Xcode Command Line Tools not found (clang missing).", "ERROR")
        log("Run:  xcode-select --install   then re-run this setup.", "WARN")
        sys.exit(1)
    log("Xcode Command Line Tools found (clang)", "OK")

    # FFmpeg — PATH plus the two Homebrew prefixes (arm64 / Intel).
    for cand in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                 os.path.join("core", "ffmpeg", "bin", "ffmpeg")):
        if cand and os.path.exists(cand):
            log(f"FFmpeg found: {cand}", "OK")
            break
    else:
        if MAC_ARM:
            log("FFmpeg not found — install it with:  brew install ffmpeg", "WARN")
        else:
            log("FFmpeg not found — a static build will be downloaded into core/ffmpeg/bin")

    arch = "Apple Silicon (arm64)" if MAC_ARM else "Intel (x86_64)"
    log(f"macOS detected — {arch}")

    ensure_macos_ssl_certs()


def ensure_macos_ssl_certs():
    """python.org's macOS Python ships WITHOUT root certificates: until its
    "Install Certificates.command" has been run, every HTTPS download made
    with urllib (the FFmpeg archive below, the Demucs weights through
    torch.hub) fails with CERTIFICATE_VERIFY_FAILED. The venv shares the
    framework's OpenSSL directory, so fixing the base interpreter fixes both.
    """
    import ssl
    cafile = ssl.get_default_verify_paths().openssl_cafile
    if os.path.exists(cafile):  # also False for a dangling symlink
        return
    if "Python.framework" not in os.path.realpath(sys.base_prefix):
        return  # Homebrew / conda / standalone builds bring their own CA bundle
    script = f"/Applications/Python {sys.version_info.major}.{sys.version_info.minor}/Install Certificates.command"
    if not os.path.exists(script):
        log(f"No root certificates ({cafile} missing) and '{script}' not found — "
            "model downloads may fail with CERTIFICATE_VERIFY_FAILED", "WARN")
        return
    log("Installing root certificates for python.org Python (Install Certificates.command)...")
    r = subprocess.run([script], capture_output=True, text=True)
    if r.returncode == 0 and os.path.exists(cafile):
        log("Root certificates installed", "OK")
    else:
        log(f"Certificate install failed — run it by hand:  open '{script}'", "WARN")


def detect_gpu():
    """Detect NVIDIA GPU and CUDA version."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0:
            gpu_info = result.stdout.strip()
            log(f"NVIDIA GPU detected: {gpu_info}")

            # Get CUDA version
            cuda_result = subprocess.run(
                ["nvidia-smi"],
                capture_output=True, text=True, timeout=10
            )
            import re
            match = re.search(r'CUDA Version:\s+([\d.]+)', cuda_result.stdout)
            if match:
                version_str = match.group(1)
                parts = version_str.split('.')
                return (int(parts[0]), int(parts[1]))
            return (11, 8)  # fallback
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    log("No NVIDIA GPU detected — will install CPU-only PyTorch")
    return None


def get_cuda_config(cuda_version):
    """Get PyTorch index URL and cuDNN package for detected CUDA version."""
    for entry in CUDA_MATRIX:
        if cuda_version >= entry["min"]:
            log(f"CUDA {cuda_version[0]}.{cuda_version[1]} → PyTorch index: {entry['index']}")
            return entry
    return None


def create_venv():
    """Create Python virtual environment."""
    if TARGET_PYTHON:
        log(f"Engine mode: installing into {TARGET_PYTHON} (no venv)")
        return
    if os.path.exists(VENV_DIR):
        log(f"Virtual environment '{VENV_DIR}' already exists — reusing")
        return

    log("Creating virtual environment...")
    subprocess.run([sys.executable, "-m", "venv", VENV_DIR], check=True)
    log("Virtual environment created", "OK")


def get_pip():
    """Get the pip executable path in the venv."""
    if platform.system() == "Windows":
        return os.path.join(VENV_DIR, "Scripts", "pip.exe")
    return os.path.join(VENV_DIR, "bin", "pip")


def get_python():
    """Get the python executable path in the venv (or the --no-venv target)."""
    if TARGET_PYTHON:
        return TARGET_PYTHON
    if platform.system() == "Windows":
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python")


def pip_cmd():
    """The pip command line prefix for the environment being filled.

    `python -m pip` in engine mode: the pip *script* of a relocatable Python
    carries the absolute path of the folder it was unpacked in.
    """
    if TARGET_PYTHON:
        return [TARGET_PYTHON, "-m", "pip"]
    return [get_pip()]


def site_packages_dir():
    """Absolute site-packages path of the environment being filled, or None."""
    if TARGET_PYTHON:
        import sysconfig
        return sysconfig.get_paths()["purelib"]
    import glob
    site = glob.glob(os.path.join(VENV_DIR, "lib", "python3.*", "site-packages"))
    return os.path.abspath(site[0]) if site else None


def pip_install(packages, extra_args=None, optional=False, wheels_only=True):
    """Install packages via pip.

    optional: a failure is not recorded in FAILED_INSTALLS (best-effort deps).
    wheels_only: on Intel Macs, add INTEL_MAC_WHEELS_ONLY (see there); pass
    False for a deliberate source build (madmom from git).
    """
    extra = list(extra_args or [])
    if wheels_only and IS_MAC and not MAC_ARM:
        extra += INTEL_MAC_WHEELS_ONLY
    cmd = pip_cmd() + ["install"] + extra + packages
    log(f"Installing: {', '.join(packages)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        log(f"pip install failed: {result.stderr[-500:]}", "ERROR")
        if not optional:
            FAILED_INSTALLS.append(", ".join(packages))
        return False
    return True


def pin_mac_stack():
    """macOS: make every pip call in this setup honour the pinned torch / numpy stack.

    Intel: torch 2.2.2 is built against NumPy 1.x and cannot talk to NumPy 2
    ("Numpy is not available"), while current scipy / librosa releases
    *require* NumPy 2. Installing them unconstrained and downgrading numpy
    afterwards leaves a broken mix. A constraints file exported through
    PIP_CONSTRAINT lets pip's resolver pick the newest scipy / librosa / ...
    that still support numpy 1.26, and stops any dependency from upgrading
    torch.

    Apple Silicon: same mechanism, for madmom (see MAC_ARM_NUMPY_PIN) and to
    keep torch on its pin.
    """
    if not IS_MAC:
        return
    if MAC_ARM:
        name, label = "arm-mac-constraints.txt", "Apple Silicon"
        pins = MAC_ARM_TORCH_PIN + [MAC_ARM_NUMPY_PIN]
    else:
        name, label = "intel-mac-constraints.txt", "Intel Mac"
        pins = MAC_INTEL_TORCH_PIN + [MAC_INTEL_NUMPY_PIN]
    # Engine mode: beside the interpreter, where the engine's run.sh looks for
    # it (sys.prefix moves with the engine, the file name does not).
    base = sys.prefix if TARGET_PYTHON else VENV_DIR
    path = os.path.abspath(os.path.join(base, name))
    with open(path, "w") as f:
        f.write("\n".join(pins) + "\n")
    # As a file:// URL: pip splits PIP_CONSTRAINT on whitespace, so a plain
    # path with a space in it ("~/My Projects/...") is read as two files.
    import pathlib
    os.environ["PIP_CONSTRAINT"] = pathlib.Path(path).as_uri()
    log(f"{label}: pip constrained to {', '.join(pins)}")


def dedupe_intel_mac_openmp():
    """Intel Mac: leave ONE Intel OpenMP runtime (libiomp5.dylib) in the venv.

    The torch 2.2.2 wheels and the ctranslate2 wheel (faster-whisper's engine)
    each bundle their own copy. The server process loads both as soon as
    lyrics detection starts, and two live copies of libiomp5 kill it: "OMP:
    Error #15 ... libiomp5.dylib already initialized" (abort), or a plain
    segfault in __kmp_suspend ("Python quit unexpectedly"). Every copy but
    torch's is replaced by a symlink to it: dyld recognises the same file and
    loads the runtime once. Idempotent; re-run the setup after upgrading
    faster-whisper / ctranslate2 by hand.
    """
    if not IS_MAC or MAC_ARM:
        return
    site = site_packages_dir()
    if not site:
        return
    canonical = os.path.join(site, "torch", "lib", "libiomp5.dylib")
    if not os.path.isfile(canonical):
        return
    replaced = 0
    # os.walk, not glob: the copies sit in hidden ".dylibs" folders, which
    # glob's "**" skips.
    dups = [os.path.join(root, "libiomp5.dylib")
            for root, _dirs, files in os.walk(site) if "libiomp5.dylib" in files]
    for dup in dups:
        if os.path.islink(dup) or os.path.samefile(dup, canonical):
            continue
        os.remove(dup)
        os.symlink(os.path.relpath(canonical, os.path.dirname(dup)), dup)
        replaced += 1
        log(f"OpenMP: {os.path.relpath(dup, site)} -> torch/lib/libiomp5.dylib")
    if replaced:
        log("Single OpenMP runtime enforced (torch + faster-whisper can share a process)", "OK")


def install_pytorch(cuda_version=None, cpu_only=False):
    """Install PyTorch with appropriate GPU/CPU support."""
    if IS_MAC:
        # macOS wheels live on PyPI (no index-url). No CUDA on macOS.
        if MAC_ARM:
            # Apple Silicon: MPS support included; pinned, see MAC_ARM_TORCH_PIN.
            log("Installing PyTorch 2.7.0 (macOS arm64 — CPU + MPS)...")
            pip_install(MAC_ARM_TORCH_PIN)
        else:
            # Intel Mac / Hackintosh: last release with x86_64 mac wheels.
            log("Installing PyTorch 2.2.2 (last release with Intel-mac wheels)...")
            pip_install(MAC_INTEL_TORCH_PIN)
        return

    if cpu_only or cuda_version is None:
        log("Installing PyTorch (CPU-only)...")
        pip_install(
            ["torch", "torchaudio"],
            ["--index-url", PYTORCH_CPU_INDEX]
        )
    else:
        config = get_cuda_config(cuda_version)
        if config:
            log(f"Installing PyTorch (GPU, CUDA {cuda_version[0]}.{cuda_version[1]})...")
            pip_install(
                ["torch", "torchaudio"],
                ["--index-url", config["index"]]
            )
            pip_install([config["cudnn"]])
        else:
            log(f"CUDA {cuda_version} not in compatibility matrix — falling back to CPU", "WARN")
            pip_install(
                ["torch", "torchaudio"],
                ["--index-url", PYTORCH_CPU_INDEX]
            )


def _install_madmom_windows():
    """Install madmom on Windows using MSVC Build Tools with rc.exe workaround."""
    import glob as _glob

    # Find vcvarsall.bat
    vcvarsall_patterns = [
        r"C:\Program Files (x86)\Microsoft Visual Studio\*\*\VC\Auxiliary\Build\vcvarsall.bat",
        r"C:\Program Files\Microsoft Visual Studio\*\*\VC\Auxiliary\Build\vcvarsall.bat",
    ]
    vcvarsall = None
    for pat in vcvarsall_patterns:
        found = _glob.glob(pat)
        if found:
            vcvarsall = found[0]
            break
    if not vcvarsall:
        log("MSVC Build Tools not found — cannot compile madmom", "ERROR")
        log("Install via: winget install Microsoft.VisualStudio.2022.BuildTools", "WARN")
        return

    # Find rc.exe (Windows SDK resource compiler)
    rc_patterns = [r"C:\Program Files (x86)\Windows Kits\10\bin\*\x64\rc.exe"]
    rc_dir = None
    for pat in rc_patterns:
        found = _glob.glob(pat)
        if found:
            rc_dir = os.path.dirname(found[-1])  # Use latest version
            break

    # Copy rc.exe to venv\Scripts so link.exe can find it via PATH
    if rc_dir:
        for f in ["rc.exe", "rcdll.dll"]:
            src = os.path.join(rc_dir, f)
            dst = os.path.join(VENV_DIR, "Scripts", f)
            if os.path.exists(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)

    # Build via batch file to inherit MSVC environment
    bat_path = os.path.join(os.path.dirname(__file__), "_build_madmom.bat")
    pip_exe = os.path.abspath(get_pip())
    with open(bat_path, "w") as f:
        f.write(f'@echo off\n')
        f.write(f'call "{vcvarsall}" x64\n')
        f.write(f'set DISTUTILS_USE_SDK=1\n')
        f.write(f'set MSSdk=1\n')
        f.write(f'"{pip_exe}" install --no-build-isolation madmom\n')

    result = subprocess.run(["cmd", "/C", bat_path], capture_output=True, text=True)
    os.remove(bat_path)

    if result.returncode == 0:
        log("madmom installed successfully", "OK")
    else:
        log(f"madmom build failed: {result.stderr[-300:]}", "ERROR")


def install_dependencies():
    """Install all Python dependencies."""
    log("Upgrading pip...")
    subprocess.run(pip_cmd() + ["install", "--upgrade", "pip"], capture_output=True)

    essentials = list(ESSENTIAL_PACKAGES)
    if IS_MAC and not MAC_ARM:
        # ctranslate2 (faster-whisper's engine) dropped Intel-mac wheels in
        # recent releases; install it best-effort on its own so a failure
        # doesn't sink the whole essentials batch. Lyrics detection degrades
        # gracefully when faster-whisper is missing.
        essentials.remove("faster-whisper")
        essentials.remove("av<19")

    log("Installing essential packages...")
    pip_install(essentials)

    if IS_MAC and not MAC_ARM:
        log("Installing faster-whisper (best-effort on Intel mac)...")
        if not pip_install(["faster-whisper", "av<19"], optional=True):
            log("faster-whisper unavailable on this platform — lyrics detection disabled", "WARN")

    # Install demucs separately (needs torch first).
    # 4.0.1 is the newest PyPI release; 4.1.0 (git-only) removed
    # demucs.separate.load_track, still imported by stems_extractor.py.
    log("Installing demucs...")
    pip_install(["demucs==4.0.1"])

    # Install Cython + madmom (needs specific numpy)
    log("Installing madmom dependencies...")
    pip_install(["Cython"])
    pip_install(["numpy==1.26.4"])  # madmom requires numpy <2.0

    # madmom requires C compilation; on Windows, needs MSVC + rc.exe workaround
    if platform.system() == "Windows":
        log("Installing madmom (Windows — requires MSVC Build Tools)...")
        _install_madmom_windows()
    elif IS_MAC:
        # PyPI madmom 0.16.1 fails under PEP 517 (isolated build env can't
        # see Cython); build the git version against the numpy/Cython we
        # just installed — same recipe as the Linux AppImage build.
        # --no-build-isolation builds with the venv's own packages, and a
        # Python 3.12 venv has no setuptools: install it (and wheel) first.
        log("Installing madmom (macOS — git build, compiled with clang)...")
        pip_install(["setuptools", "wheel"])
        if not pip_install([MADMOM_GIT], ["--no-build-isolation"], wheels_only=False):
            log("madmom build failed — check that Xcode CLT are installed", "ERROR")
    else:
        pip_install(["madmom"])

    # Patch madmom for numpy compatibility
    try:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        subprocess.run([get_python(), "patch_madmom.py"], capture_output=True, text=True, env=env)
        log("madmom patched for numpy compatibility", "OK")
    except Exception:
        log("madmom patch skipped (non-critical)", "WARN")


def _download_ffmpeg_mac(bin_dir):
    """macOS: fetch static ffmpeg/ffprobe builds into core/ffmpeg/bin.

    Intel: Homebrew stopped building Intel bottles, so `brew install ffmpeg`
    now compiles ffmpeg and its dependencies from source (hours on an old i5).
    evermeet.cx is the Intel static build ffmpeg.org's download page links to.
    Apple Silicon: only for the self-contained engine (see FFMPEG_MAC_ARM).
    core/config.py picks core/ffmpeg/bin up and prepends it to PATH.
    """
    import hashlib
    os.makedirs(bin_dir, exist_ok=True)
    builds = FFMPEG_MAC_ARM if MAC_ARM else FFMPEG_MAC_INTEL
    arch = "Apple Silicon" if MAC_ARM else "Intel Mac"
    for tool, (url, sha256) in builds.items():
        dest = os.path.join(bin_dir, tool)
        if os.path.exists(dest):
            log(f"Bundled {tool} already installed: {dest}", "OK")
            continue
        log(f"Downloading static {tool} for {arch}...")
        tmp_zip = os.path.join(tempfile.gettempdir(), f"stemtube-{tool}.zip")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "StemTube-Setup"})
            with urllib.request.urlopen(req, timeout=120) as r, open(tmp_zip, "wb") as f:
                shutil.copyfileobj(r, f)
            with open(tmp_zip, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            if digest != sha256:
                raise RuntimeError(f"checksum mismatch ({digest})")
            with zipfile.ZipFile(tmp_zip) as z:
                # the binary sits at the root of the archive, or one folder down
                member = next(n for n in z.namelist()
                              if os.path.basename(n) == tool and not n.endswith("/"))
                with z.open(member) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
            os.chmod(dest, 0o755)
            log(f"{tool} installed: {dest}", "OK")
        except Exception as e:
            log(f"{tool} download failed: {e}", "ERROR")
            log(f"Get the static build from {url.rsplit('/', 1)[0]}/ and "
                f"put ffmpeg + ffprobe in {bin_dir}", "WARN")
            if BUNDLE_FFMPEG:
                FAILED_INSTALLS.append(f"static {tool}")
        finally:
            if os.path.exists(tmp_zip):
                os.remove(tmp_zip)


def setup_ffmpeg():
    """Download and setup FFmpeg (Windows, Intel Mac) or locate the system one."""
    ffmpeg_dir = os.path.join("core", "ffmpeg")
    ffmpeg_exe = os.path.join(ffmpeg_dir, "bin", "ffmpeg.exe")

    if os.path.exists(ffmpeg_exe):
        log("FFmpeg already installed", "OK")
        return

    if IS_MAC and BUNDLE_FFMPEG:
        # Engine mode: the engine must not depend on the build machine's ffmpeg.
        _download_ffmpeg_mac(os.path.join(ffmpeg_dir, "bin"))
        return

    if platform.system() != "Windows":
        # On Linux/macOS, ffmpeg is typically installed via package manager
        candidates = [shutil.which("ffmpeg")]
        if IS_MAC:
            candidates += ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"]
        for cand in candidates:
            if cand and os.path.exists(cand):
                log(f"System FFmpeg found: {cand}", "OK")
                return
        if IS_MAC and not MAC_ARM:
            _download_ffmpeg_mac(os.path.join(ffmpeg_dir, "bin"))
            return
        hint = "brew install ffmpeg" if IS_MAC else "sudo apt install ffmpeg"
        log(f"FFmpeg not found — install via: {hint}", "WARN")
        return

    log("Downloading FFmpeg for Windows...")
    try:
        tmp_zip = os.path.join(tempfile.gettempdir(), "ffmpeg.zip")
        urllib.request.urlretrieve(FFMPEG_WIN_URL, tmp_zip)

        log("Extracting FFmpeg...")
        with zipfile.ZipFile(tmp_zip, 'r') as z:
            # Find the inner directory name
            names = z.namelist()
            inner_dir = names[0].split('/')[0]

            z.extractall(tempfile.gettempdir())

            # Move to core/ffmpeg/
            extracted = os.path.join(tempfile.gettempdir(), inner_dir)
            if os.path.exists(ffmpeg_dir):
                shutil.rmtree(ffmpeg_dir)
            shutil.move(extracted, ffmpeg_dir)

        os.remove(tmp_zip)
        log("FFmpeg installed", "OK")

    except Exception as e:
        log(f"FFmpeg download failed: {e}", "ERROR")
        log("Download manually from https://ffmpeg.org/download.html", "WARN")


def download_chord_library():
    """Clone guitar chord diagram database."""
    chord_path = os.path.join("static", "js", "datas", "guitar-chords-db-json")
    if os.path.exists(chord_path) and os.listdir(chord_path):
        log("Guitar chord library already present", "OK")
        return

    log("Downloading guitar chord library...")
    try:
        subprocess.run(
            ["git", "clone", "--depth", "1",
             "https://github.com/szaza/guitar-chords-db-json.git",
             chord_path],
            capture_output=True, text=True, check=True
        )
        log("Guitar chord library installed", "OK")
    except Exception as e:
        log(f"Chord library download failed: {e}", "WARN")


def predownload_models():
    """Pre-download ML models so first run is faster."""
    log("Pre-downloading ML models (this may take several minutes)...")

    # Demucs model. Intel Macs are CPU-only, often with 8 GB of RAM: fetch the
    # default 4-stem model there rather than the heavier 6-stem one.
    demucs_model = "htdemucs" if (IS_MAC and not MAC_ARM) else "htdemucs_6s"
    log(f"Downloading Demucs model ({demucs_model})...")
    r = subprocess.run(
        [get_python(), "-c",
         f"from demucs.pretrained import get_model; get_model('{demucs_model}'); print('Demucs model ready')"],
        capture_output=True, text=True
    )
    if r.returncode != 0:
        log(f"Demucs model download failed: {r.stderr[-300:]}", "WARN")

    # faster-whisper model
    log("Downloading faster-whisper model (medium)...")
    subprocess.run(
        [get_python(), "-c",
         "from faster_whisper import WhisperModel; m = WhisperModel('medium', device='cpu', compute_type='int8'); print('Whisper model ready')"],
        capture_output=True, text=True
    )

    log("ML models pre-downloaded", "OK")


def main():
    parser = argparse.ArgumentParser(description='StemTube Desktop Setup')
    parser.add_argument('--cpu-only', action='store_true', help='Force CPU-only installation')
    parser.add_argument('--skip-models', action='store_true', help='Skip ML model downloads')
    parser.add_argument('--no-venv', action='store_true',
                        help='Install into the Python running this script instead of ./venv '
                             '(self-contained engine build, see macos-installer/)')
    parser.add_argument('--bundle-ffmpeg', action='store_true',
                        help='macOS: always download the static ffmpeg into core/ffmpeg/bin')
    args = parser.parse_args()

    global TARGET_PYTHON, BUNDLE_FFMPEG
    if args.no_venv:
        TARGET_PYTHON = sys.executable
    BUNDLE_FFMPEG = args.bundle_ffmpeg

    print("=" * 60)
    print("  StemTube Desktop — Setup")
    print("=" * 60)
    print()

    check_python_version()
    check_macos_prereqs()

    # GPU detection (CUDA — not applicable on macOS)
    cuda_version = None
    if not args.cpu_only and not IS_MAC:
        cuda_version = detect_gpu()

    create_venv()
    pin_mac_stack()
    install_pytorch(cuda_version, cpu_only=args.cpu_only)
    install_dependencies()
    dedupe_intel_mac_openmp()
    setup_ffmpeg()
    download_chord_library()

    if not args.skip_models:
        predownload_models()

    # Create necessary directories
    os.makedirs("core/downloads", exist_ok=True)
    os.makedirs("core/models", exist_ok=True)
    os.makedirs("logs", exist_ok=True)
    os.makedirs("flask_session", exist_ok=True)

    if FAILED_INSTALLS:
        print()
        print("=" * 60)
        print("  Setup finished WITH ERRORS — the app will not work correctly.")
        print("=" * 60)
        for pkgs in FAILED_INSTALLS:
            log(f"Not installed: {pkgs}", "ERROR")
        log("Fix the errors above (scroll up), then run this setup again.", "WARN")
        sys.exit(1)

    print()
    print("=" * 60)
    print("  Setup complete!")
    print("=" * 60)
    print()
    if TARGET_PYTHON:
        print(f"  Dependencies installed into {TARGET_PYTHON}")
        print()
        return
    print("  To launch StemTube Desktop:")
    print()
    if platform.system() == "Windows":
        print("    venv\\Scripts\\activate")
        print("    python launcher.py")
    else:
        print("    source venv/bin/activate")
        print("    python launcher.py")
    print()
    print("  Or run without native window (opens in browser):")
    print("    python launcher.py --no-window")
    print()


if __name__ == '__main__':
    main()
