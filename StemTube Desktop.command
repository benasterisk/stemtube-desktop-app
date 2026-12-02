#!/bin/bash
# StemTube Desktop — macOS double-click launcher (unpackaged / run-from-source).
# Counterpart of "StemTube Desktop.bat" on Windows.
#
# First time: open Terminal in this folder and run
#     python3 setup_desktop.py
# then double-click this file (or run it from a terminal).

cd "$(dirname "$0")" || exit 1

if [ ! -x "venv/bin/python" ]; then
    echo "[StemTube] No venv found — run:  python3 setup_desktop.py"
    read -r -p "Press Enter to close..."
    exit 1
fi

# Make Homebrew tools (ffmpeg) visible when launched from Finder,
# whose PATH does not include the brew prefixes.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

exec "venv/bin/python" launcher.py "$@"
