#!/bin/bash
# Build the self-contained macOS engine for the architecture of THIS Mac.
#
#   macos-installer/build-engine.sh [git-ref]      (default: HEAD)
#
# Output (macos-installer/build/out/):
#   StemTube-engine-macos-<arch>.tar.gz           the engine
#   StemTube-engine-macos-<arch>.tar.gz.sha256    its checksum
#
# The engine is the macOS counterpart of the Linux AppImage and of the Windows
# backend zip: a relocatable CPython (python-build-standalone) with every
# dependency, a static ffmpeg and the application source of ONE commit. The
# StemTube Desktop app (build-app.sh) downloads it on first launch; the in-app
# updater then patches engine/app/ file by file (update/manifest-macos.json).
#
# The source comes from `git archive <ref>`: uncommitted changes are NOT
# included, on purpose — the updater relies on "engine == that commit".
#
# Needs: Xcode Command Line Tools (madmom is compiled), git, network.
# An Intel engine must be built on an Intel Mac, an Apple Silicon engine on an
# Apple Silicon Mac (.github/workflows/build-macos.yml does both).

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
REF="${1:-HEAD}"

# Bump when the Python environment changes in a way the in-app updater cannot
# deliver (torch, a compiled dependency, Python itself). The app replaces an
# installed engine whose generation is lower than update/engine-macos.json's.
ENGINE_GENERATION=1

# Oldest macOS we try to stay compatible with. The real floor is measured at
# the end and written into stemtube-engine.json (min_macos).
MACOS_FLOOR="11.0"

# python-build-standalone (astral-sh) — same pin as the Linux engine.
PBS_TAG="20260807"
PBS_PY="3.12.13"

ARCH="$(uname -m)"
case "$ARCH" in
    x86_64) PBS_ARCH="x86_64"
            PBS_SHA256="127053f1736f721e391ddb46f07585d05756e15bb8d757d3bbc0519738998ba1" ;;
    arm64)  PBS_ARCH="aarch64"
            PBS_SHA256="25baa97c65b3f0aa90e21131b4f9e80aef8899e8144006db8a9d2c1ab9e807e3" ;;
    *) echo "Unsupported architecture: $ARCH" >&2; exit 1 ;;
esac
if [ "$ARCH" = "x86_64" ] && [ "$(sysctl -in sysctl.proc_translated 2>/dev/null)" = "1" ]; then
    echo "This shell runs under Rosetta: it would build an Intel engine on an" >&2
    echo "Apple Silicon Mac. Use a native terminal (arch -arm64 bash ...)." >&2
    exit 1
fi

BUILD="$HERE/build"
CACHE="$BUILD/cache"
OUT="$BUILD/out"
STAGE="$BUILD/engine-$ARCH"
ENGINE="$STAGE/engine"
PY="$ENGINE/python/bin/python3"
NAME="StemTube-engine-macos-$ARCH.tar.gz"

step() { printf '\n==> %s\n' "$*"; }

# ── 0. prerequisites ────────────────────────────────────────────────────────
xcode-select -p >/dev/null 2>&1 || {
    echo "Xcode Command Line Tools are required: xcode-select --install" >&2; exit 1; }
COMMIT="$(git -C "$REPO" rev-parse --short=7 "$REF")"
COMMIT_TIME="$(git -C "$REPO" show -s --format=%ct "$REF")"
step "Engine for macOS $ARCH from commit $COMMIT (generation $ENGINE_GENERATION)"
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]; then
    echo "note: the working tree has uncommitted changes; they are NOT in this engine."
fi

rm -rf "$STAGE"
mkdir -p "$CACHE" "$OUT" "$ENGINE/app"

# ── 1. relocatable CPython ──────────────────────────────────────────────────
step "CPython $PBS_PY (python-build-standalone $PBS_TAG)"
PBS_FILE="cpython-${PBS_PY}+${PBS_TAG}-${PBS_ARCH}-apple-darwin-install_only_stripped.tar.gz"
if [ ! -f "$CACHE/$PBS_FILE" ]; then
    curl -fL --retry 3 -o "$CACHE/$PBS_FILE.part" \
        "https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/${PBS_FILE//+/%2B}"
    mv "$CACHE/$PBS_FILE.part" "$CACHE/$PBS_FILE"
fi
GOT="$(shasum -a 256 "$CACHE/$PBS_FILE" | awk '{print $1}')"
[ "$GOT" = "$PBS_SHA256" ] || {
    echo "Checksum mismatch for $PBS_FILE: $GOT" >&2; rm -f "$CACHE/$PBS_FILE"; exit 1; }
tar -xzf "$CACHE/$PBS_FILE" -C "$ENGINE"          # -> engine/python/
"$PY" --version

# ── 2. application source of that commit ────────────────────────────────────
step "Application source ($COMMIT)"
git -C "$REPO" archive --format=tar "$REF" | tar -x -C "$ENGINE/app"
# Build-only material. src-tauri MUST go: its presence switches core/config.py
# to "development mode" (user data inside the code tree).
( cd "$ENGINE/app" && rm -rf .github src-tauri linux-installer macos-installer \
      tests dist node_modules ./*.bat ./*.iss ./build_*.py nuitka_build.py \
      ./*.spec ./*.command )

# ── 3. dependencies (one source of truth: setup_desktop.py) ─────────────────
step "Python dependencies (setup_desktop.py --no-venv)"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_WARN_SCRIPT_LOCATION=1
# Deployment target of what gets compiled here (madmom, tinysoundfont).
export MACOSX_DEPLOYMENT_TARGET="$MACOS_FLOOR"
( cd "$ENGINE/app" && "$PY" setup_desktop.py --no-venv --bundle-ffmpeg --skip-models )

# Same guard rails for the pip calls below (a file:// URL: pip splits
# PIP_CONSTRAINT on spaces). One file per architecture, written by
# setup_desktop.py (pin_mac_stack).
for CONSTRAINTS in "$ENGINE/python/intel-mac-constraints.txt" \
                   "$ENGINE/python/arm-mac-constraints.txt"; do
    if [ -f "$CONSTRAINTS" ]; then
        PIP_CONSTRAINT="$("$PY" -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).as_uri())' "$CONSTRAINTS")"
        export PIP_CONSTRAINT
    fi
done

# Sampled instruments of the MIDI tracks. The app installs this itself on first
# need (core/midi/soundfont.py), but there is no Intel-mac wheel: on a user's
# Mac that means compiling, i.e. needing Xcode tools. Ship it in the engine.
# --no-cache-dir: pip keeps the wheels it compiles, and one built earlier on
# this machine targets this machine's macOS version, not $MACOS_FLOOR.
step "tinysoundfont (MIDI instruments)"
"$PY" -m pip install --no-deps --no-cache-dir --quiet tinysoundfont \
    || echo "warning: tinysoundfont not installed — sampled MIDI instruments unavailable"

step "Prefer wheels built for older macOS versions"
"$PY" "$HERE/engine_tools.py" lower-floor --target "$MACOS_FLOOR"
# A reinstalled wheel may have brought its own OpenMP runtime back.
( cd "$ENGINE/app" && "$PY" -c 'import sys, setup_desktop as s
s.TARGET_PYTHON = sys.executable
s.dedupe_intel_mac_openmp()' )

# ── 4. entry point, identity, checks ────────────────────────────────────────
step "Entry point and engine stamp"
cp "$HERE/engine/run.sh" "$ENGINE/run.sh"
chmod +x "$ENGINE/run.sh"
"$PY" "$HERE/engine_tools.py" stamp "$ENGINE" \
    --generation "$ENGINE_GENERATION" --commit "$COMMIT" --commit-time "$COMMIT_TIME"

if [ "${SKIP_SMOKE:-0}" != "1" ]; then
    step "Smoke test"
    "$HERE/smoke-test.sh" "$ENGINE"
fi

# ── 5. clean what must not travel ───────────────────────────────────────────
step "Cleaning"
# Bytecode caches: a third of the tree's file count, and every .pyc records the
# build machine's absolute paths. Python rebuilds them on the user's Mac the
# first time each module is imported (the engine tree is writable).
find "$ENGINE" -name __pycache__ -type d -prune -exec rm -rf {} +
# Console scripts written by pip start with "#!<absolute build path>/python3":
# dead after relocation. Everything is started with `python -m` instead.
for f in "$ENGINE/python/bin/"*; do
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    if head -c 2 "$f" | grep -q '#!' && head -n 1 "$f" | grep -qF "$ENGINE"; then
        rm -f "$f"
    fi
done
# What the smoke test's server run leaves beside app.py: the Friend edition
# keeps its Flask secret key, its sessions and its logs there. Generated on
# the build machine, they must not travel — a secret key shared by every
# install least of all.
( cd "$ENGINE/app" && rm -rf .secret_key flask_session logs )
# Folders setup_desktop.py creates for a run-from-source checkout.
( cd "$ENGINE/app" && rmdir core/downloads core/models 2>/dev/null || true )
# The updater relies on "engine == that commit": besides what this build adds
# on purpose (static ffmpeg, Deno), the app tree holds nothing else.
EXTRA="$(cd "$ENGINE/app" && find . -type f | sed 's|^\./||' | LC_ALL=C sort \
    | LC_ALL=C comm -23 - <(git -C "$REPO" ls-tree -r -z --name-only "$REF" | tr '\0' '\n' | LC_ALL=C sort) \
    | grep -v -E '^core/(ffmpeg/bin|deno)/' || true)"
if [ -n "$EXTRA" ]; then
    echo "error: files in the engine's app tree that are not in commit $COMMIT:" >&2
    echo "$EXTRA" >&2
    echo "(left by the smoke test? remove them above, or allow them here)" >&2
    exit 1
fi
LEAKS="$(LC_ALL=C grep -rlF "$STAGE" "$ENGINE" 2>/dev/null | head -5 || true)"
if [ -n "$LEAKS" ]; then
    echo "warning: build path still present in:"; echo "$LEAKS"
fi

# ── 6. package ──────────────────────────────────────────────────────────────
step "Packaging $NAME"
rm -f "$OUT/$NAME" "$OUT/$NAME.sha256"
COPYFILE_DISABLE=1 tar -czf "$OUT/$NAME" -C "$STAGE" engine
( cd "$OUT" && shasum -a 256 "$NAME" > "$NAME.sha256" )
SIZE="$(stat -f %z "$OUT/$NAME")"
SHA="$(awk '{print $1}' "$OUT/$NAME.sha256")"
[ "$SIZE" -lt 2000000000 ] || echo "warning: over GitHub's 2 GB release asset limit"

step "Done"
du -sh "$ENGINE" | awk '{print "installed size: " $1}'
echo "archive:        $OUT/$NAME ($((SIZE / 1024 / 1024)) MB)"
echo "sha256:         $SHA"
echo
echo "Entry for update/engine-macos.json (\"engines\" section):"
echo "    \"$ARCH\": {"
echo "      \"commit\": \"$COMMIT\","
echo "      \"url\": \"https://github.com/benasterisk/stemtube-desktop-releases/releases/download/<tag>/$NAME\","
echo "      \"sha256\": \"$SHA\","
echo "      \"size\": $SIZE,"
echo "      \"min_macos\": \"$(sed -n 's/.*"min_macos": *"\([^"]*\)".*/\1/p' "$ENGINE/stemtube-engine.json")\""
echo "    }"
