#!/bin/bash
# Check that a macOS engine tree works, without the app shell.
#
#   macos-installer/smoke-test.sh <engine_dir> [--full]
#
#   default  imports of every heavy dependency in ONE process (torch and
#            faster-whisper together: the duplicate-OpenMP crash), the bundled
#            ffmpeg, then the real server on its port with a throw-away data
#            folder.
#   --full   also separates a 6-second test tone with Demucs (htdemucs), the
#            way the app does it. Downloads the model (~80 MB) on first use.
#
# Exit code 0 only if everything passed.

set -euo pipefail

ENGINE="$(cd "${1:?usage: smoke-test.sh <engine_dir> [--full]}" && pwd)"
FULL="${2:-}"
PY="$ENGINE/python/bin/python3"
APP="$ENGINE/app"
PORT=5011

# Leave no bytecode behind: the build strips it right after this test.
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
unset PYTHONPATH PYTHONHOME
export PATH="$APP/core/ffmpeg/bin:$ENGINE/python/bin:/usr/bin:/bin:/usr/sbin:/sbin"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/stemtube-smoke.XXXXXX")"
SERVER_PID=""
cleanup() {
    [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null || true
    rm -rf "$WORK"
}
trap cleanup EXIT

echo "-- engine stamp"
cat "$ENGINE/stemtube-engine.json"

echo "-- imports (single process)"
( cd "$APP" && "$PY" - <<'EOF'
import importlib, platform, sys

import torch, torchaudio
import numpy, scipy, librosa, soundfile, sklearn
import demucs, demucs.separate, flask, flask_socketio, reportlab, psutil, PIL
import mir_eval, pychord, bs4
from madmom.features.downbeats import RNNDownBeatProcessor
RNNDownBeatProcessor()

# After torch on purpose: two OpenMP runtimes in one process abort here.
import ctranslate2, faster_whisper
x = torch.randn(4, 44100)
spec = torch.stft(x, 1024, return_complex=True, window=torch.hann_window(1024))
assert spec.shape[0] == 4
ctranslate2.get_supported_compute_types("cpu")
assert numpy.asarray(x).shape == (4, 44100), "torch <-> numpy bridge broken"

try:
    import tinysoundfont  # noqa: F401
    tsf = "ok"
except Exception as e:
    tsf = f"MISSING ({e})"

mps = getattr(torch.backends, "mps", None)
print(f"python {platform.python_version()} {platform.machine()}  "
      f"torch {torch.__version__}  torchaudio {torchaudio.__version__}  "
      f"numpy {numpy.__version__}  scipy {scipy.__version__}")
print(f"faster-whisper {faster_whisper.__version__}  ctranslate2 {ctranslate2.__version__}  "
      f"tinysoundfont {tsf}  mps {bool(mps and mps.is_available())}")
EOF
)

echo "-- bundled ffmpeg"
"$APP/core/ffmpeg/bin/ffmpeg" -version | head -1
"$APP/core/ffmpeg/bin/ffprobe" -version | head -1

echo "-- server"
if lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; then
    echo "port $PORT is busy (StemTube already running?) — quit it and run again" >&2
    exit 1
fi
# _STEMTUBE_UPDATE_DONE: this is a test of the engine, not of the updater.
# PIP_NO_INDEX: the server must not change the engine it is testing. The
# Friend edition upgrades yt-dlp in the background at every start; during an
# engine build that pip run outlived the server and rewrote yt_dlp while the
# build was cleaning and packing the tree.
STEMTUBE_DATA_DIR="$WORK/data" _STEMTUBE_UPDATE_DONE=1 PIP_NO_INDEX=1 \
    "$ENGINE/run.sh" >"$WORK/server.log" 2>&1 &
SERVER_PID=$!
CODE=000
for _ in $(seq 1 180); do
    kill -0 "$SERVER_PID" 2>/dev/null || break
    CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "http://127.0.0.1:$PORT/" || true)"
    [ "$CODE" != "000" ] && break
    /bin/sleep 1
done
if [ "$CODE" = "000" ]; then
    echo "server did not answer; last lines of its log:" >&2
    tail -n 40 "$WORK/server.log" >&2
    exit 1
fi
echo "http://127.0.0.1:$PORT/ -> HTTP $CODE"
[ -d "$WORK/data" ] || { echo "user data did not go to STEMTUBE_DATA_DIR" >&2; exit 1; }
kill "$SERVER_PID" 2>/dev/null || true
wait "$SERVER_PID" 2>/dev/null || true
SERVER_PID=""
# Nothing the server started may outlive it: the caller packs this tree.
for _ in $(seq 1 30); do
    pgrep -f "$ENGINE/python/" >/dev/null 2>&1 || break
    /bin/sleep 1
done
if pgrep -f "$ENGINE/python/" >/dev/null 2>&1; then
    echo "a process of the engine is still running after the server stopped:" >&2
    pgrep -lf "$ENGINE/python/" >&2
    exit 1
fi

if [ "$FULL" = "--full" ]; then
    echo "-- Demucs separation (htdemucs, 6 s test tone)"
    FFMPEG="$APP/core/ffmpeg/bin/ffmpeg"
    "$FFMPEG" -hide_banner -loglevel error -f lavfi \
        -i "sine=frequency=220:duration=6:sample_rate=44100" -ac 2 "$WORK/tone.wav"
    ( cd "$APP" && "$PY" core/wrap_demucs.py "$FFMPEG" --mp3 --mp3-bitrate 320 \
          -n htdemucs -o "$WORK/out" -d cpu "$WORK/tone.wav" ) >"$WORK/demucs.log" 2>&1 || {
        tail -n 40 "$WORK/demucs.log" >&2; exit 1; }
    for stem in vocals drums bass other; do
        f="$WORK/out/htdemucs/tone/$stem.mp3"
        [ -s "$f" ] || { echo "missing stem: $stem" >&2; tail -n 20 "$WORK/demucs.log" >&2; exit 1; }
    done
    echo "4 stems written"
fi

echo "SMOKE TEST PASSED"
