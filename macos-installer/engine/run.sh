#!/bin/bash
# StemTube Desktop — macOS engine entry point (the AppRun of the macOS engine).
#
# Lives at the root of the engine tree:
#   engine/python/   relocatable CPython 3.12 with every dependency
#   engine/app/      the application (the tree the in-app updater patches)
#   engine/run.sh    this file
#
# Started by the StemTube Desktop app (macos-installer/app/main.swift), which
# owns the window, the browser and this process's lifetime. Can also be run
# by hand from a terminal to see the server log.

HERE="$(cd "$(dirname "$0")" && pwd)"

# Library, database and settings live beside the engine, never inside it:
# replacing the engine leaves them alone.
export STEMTUBE_DATA_DIR="${STEMTUBE_DATA_DIR:-$HOME/Library/Application Support/StemTube Desktop/data}"
mkdir -p "$STEMTUBE_DATA_DIR"

# Self-contained: bundled ffmpeg and Python first, then the system — never a
# Homebrew or user Python. An app started from Finder has no shell profile
# anyway; this makes a terminal launch behave the same.
export PATH="$HERE/app/core/ffmpeg/bin:$HERE/python/bin:/usr/bin:/bin:/usr/sbin:/sbin"
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1
export PYTHONUNBUFFERED=1
export PYTHONIOENCODING=utf-8
[ -n "${LANG:-}" ] || export LANG=en_US.UTF-8

# Every pip run by the app (updater, on-demand components) must keep the
# pinned stack — torch 2.2.2 / numpy 1.26 on Intel, torch 2.7.0 / numpy 1.26
# on Apple Silicon — see setup_desktop.py (pin_mac_stack).
# As a file:// URL: pip splits PIP_CONSTRAINT on spaces, and the engine lives
# under "Application Support/StemTube Desktop".
for CONSTRAINTS in "$HERE/python/intel-mac-constraints.txt" \
                   "$HERE/python/arm-mac-constraints.txt"; do
    if [ -f "$CONSTRAINTS" ]; then
        PIP_CONSTRAINT="$("$HERE/python/bin/python3" -c \
            'import pathlib, sys; print(pathlib.Path(sys.argv[1]).as_uri())' \
            "$CONSTRAINTS")"
        export PIP_CONSTRAINT
    fi
done

cd "$HERE/app" || exit 1
exec "$HERE/python/bin/python3" app.py "$@"
