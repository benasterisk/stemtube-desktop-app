#!/bin/bash
# Build "StemTube Desktop.app" (the small native shell) and its disk image.
#
#   macos-installer/build-app.sh
#
# Output (macos-installer/build/out/):
#   StemTube Desktop.app          universal (Intel + Apple Silicon), ~1 MB
#   StemTube-Desktop-macOS.dmg    what users download
#
# The app contains no Python and no engine: it downloads the engine for the
# Mac it runs on at first launch (see app/main.swift). One DMG serves every Mac.
#
# Needs only the Xcode Command Line Tools (swiftc, lipo, iconutil, codesign,
# hdiutil) — no Xcode project.
#
# Signing: ad-hoc by default (Gatekeeper then asks the user to confirm the
# first launch, see README.md). With an Apple Developer ID:
#   CODESIGN_IDENTITY="Developer ID Application: Name (TEAMID)" \
#   NOTARY_PROFILE="<notarytool keychain profile>" macos-installer/build-app.sh

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
BUILD="$HERE/build"
OUT="$BUILD/out"
WORK="$BUILD/app"
APP="$OUT/StemTube Desktop.app"
DMG="$OUT/StemTube-Desktop-macOS.dmg"
MIN_MACOS="11.0"

VERSION="$(sed -n 's/^APP_VERSION *= *"\([^"]*\)".*/\1/p' "$REPO/core/config.py")"
BUILD_NUMBER="$(git -C "$REPO" rev-list --count HEAD 2>/dev/null || echo 1)"
[ -n "$VERSION" ] || { echo "APP_VERSION not found in core/config.py" >&2; exit 1; }

step() { printf '\n==> %s\n' "$*"; }

rm -rf "$WORK" "$APP" "$DMG"
mkdir -p "$WORK" "$OUT" "$APP/Contents/MacOS" "$APP/Contents/Resources"

step "Compiling the shell (universal) — version $VERSION ($BUILD_NUMBER)"
for arch in x86_64 arm64; do
    swiftc -O -target "$arch-apple-macos$MIN_MACOS" \
        -o "$WORK/shell-$arch" "$HERE/app/main.swift"
done
lipo -create "$WORK/shell-x86_64" "$WORK/shell-arm64" -output "$APP/Contents/MacOS/StemTube Desktop"
lipo -info "$APP/Contents/MacOS/StemTube Desktop"

step "Icon"
ICON_SRC="$REPO/src-tauri/icons/icon.png"
ICONSET="$WORK/StemTube.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256; do
    sips -z "$size" "$size" "$ICON_SRC" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    double=$((size * 2))
    sips -z "$double" "$double" "$ICON_SRC" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
sips -z 512 512 "$ICON_SRC" --out "$ICONSET/icon_512x512.png" >/dev/null
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/StemTube.icns"

step "Bundle"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD_NUMBER/" \
    "$HERE/app/Info.plist" > "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"

step "Signature"
if [ -n "${CODESIGN_IDENTITY:-}" ]; then
    codesign --force --options runtime --timestamp --sign "$CODESIGN_IDENTITY" "$APP"
else
    codesign --force --sign - "$APP"
fi
codesign --verify --strict "$APP"
codesign -dv "$APP" 2>&1 | grep -E "^(Identifier|Signature|TeamIdentifier)" || true

step "Disk image"
STAGE="$WORK/dmg"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -quiet -volname "StemTube Desktop" -srcfolder "$STAGE" \
    -fs HFS+ -format UDZO -ov "$DMG"
if [ -n "${CODESIGN_IDENTITY:-}" ]; then
    codesign --force --sign "$CODESIGN_IDENTITY" "$DMG"
    if [ -n "${NOTARY_PROFILE:-}" ]; then
        xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
        xcrun stapler staple "$DMG"
    fi
fi
( cd "$OUT" && shasum -a 256 "$(basename "$DMG")" > "$(basename "$DMG").sha256" )

step "Done"
ls -lh "$DMG" | awk '{print $5 "  " $9 " " $10}'
cat "$DMG.sha256"
