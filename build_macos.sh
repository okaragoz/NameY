#!/usr/bin/env bash
#
# Build a standalone NameY.app for macOS (Apple Silicon).
#
# Usage:
#     ./build_macos.sh
#
# The finished app lands in:  dist/NameY.app
#
set -euo pipefail

cd "$(dirname "$0")"

echo "==> Creating a clean build environment"
python3 -m venv .buildenv
# shellcheck disable=SC1091
source .buildenv/bin/activate

echo "==> Installing dependencies"
pip install --upgrade pip
pip install -r requirements.txt
pip install pyinstaller

# Build a macOS .icns from icon.png so the app has a proper Dock icon.
ICON_ARG=""
if [ -f icon.png ] && command -v iconutil >/dev/null 2>&1; then
    echo "==> Generating app icon"
    rm -rf NameY.iconset icon.icns
    mkdir NameY.iconset
    for size in 16 32 128 256 512; do
        sips -z $size $size       icon.png --out "NameY.iconset/icon_${size}x${size}.png"   >/dev/null
        sips -z $((size*2)) $((size*2)) icon.png --out "NameY.iconset/icon_${size}x${size}@2x.png" >/dev/null
    done
    iconutil -c icns NameY.iconset -o icon.icns
    rm -rf NameY.iconset
    ICON_ARG="--icon icon.icns"
fi

echo "==> Building NameY.app with PyInstaller"
# shellcheck disable=SC2086
pyinstaller --noconfirm --clean --windowed \
    --name NameY \
    --osx-bundle-identifier com.namey.app \
    --add-data "icon.png:." \
    $ICON_ARG \
    run.py

deactivate

echo
echo "Done. Your app is here:  dist/NameY.app"
echo "Drag it into /Applications to install it."
