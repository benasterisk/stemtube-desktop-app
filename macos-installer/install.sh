#!/bin/bash
# StemTube Desktop for macOS — install from the Terminal in one line:
#
#   curl -fsSL https://raw.githubusercontent.com/benasterisk/stemtube-desktop-app/macos-variant/macos-installer/install.sh | bash
#
# Does what dragging the app out of the disk image does: downloads
# StemTube-Desktop-macOS.dmg, checks it, copies "StemTube Desktop.app" into
# /Applications (or ~/Applications when that is not writable) and opens it.
#
# Why it exists: the app is not signed with an Apple Developer ID yet, so a
# copy downloaded with a web browser is stopped by Gatekeeper until the user
# allows it in System Settings (see macos-installer/README.md). A file fetched
# by curl carries no quarantine flag and opens directly. Only use this if you
# trust where the app comes from — that is exactly what the prompt asks.

set -euo pipefail

BASE="${STEMTUBE_DOWNLOAD_BASE:-https://github.com/benasterisk/stemtube-desktop-releases/releases/latest/download}"
NAME="StemTube-Desktop-macOS.dmg"
APP="StemTube Desktop.app"

[ "$(uname -s)" = "Darwin" ] || { echo "This installer is for macOS." >&2; exit 1; }

WORK="$(mktemp -d)"
cleanup() {
    hdiutil detach "$WORK/mnt" -quiet 2>/dev/null || true
    rm -rf "$WORK"
}
trap cleanup EXIT

echo "Downloading StemTube Desktop…"
curl -fL --progress-bar -o "$WORK/$NAME" "$BASE/$NAME"
if curl -fsSL -o "$WORK/$NAME.sha256" "$BASE/$NAME.sha256"; then
    WANT="$(awk '{print $1}' "$WORK/$NAME.sha256")"
    GOT="$(shasum -a 256 "$WORK/$NAME" | awk '{print $1}')"
    [ "$WANT" = "$GOT" ] || { echo "The download is damaged (checksum mismatch). Try again." >&2; exit 1; }
fi

mkdir "$WORK/mnt"
hdiutil attach "$WORK/$NAME" -nobrowse -readonly -mountpoint "$WORK/mnt" -quiet

DEST="/Applications"
if [ ! -w "$DEST" ]; then
    DEST="$HOME/Applications"
    mkdir -p "$DEST"
fi
if pgrep -xq "StemTube Desktop"; then
    echo "Quitting the running StemTube Desktop…"
    pkill -x "StemTube Desktop" || true
    sleep 3
fi
rm -rf "$DEST/$APP"
ditto "$WORK/mnt/$APP" "$DEST/$APP"

echo "Installed: $DEST/$APP"
echo "Opening it — the first start downloads the StemTube engine (about 500 MB)."
open "$DEST/$APP"
