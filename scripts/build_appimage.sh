#!/bin/bash
# scripts/build_appimage.sh - Automates AppImage creation for Ubuntu

set -e

# 1. Project Root Check
if [ ! -f "vdetect.spec" ]; then
    echo "[!] Run this script from the project root: ./scripts/build_appimage.sh"
    exit 1
fi

PROJECT_ROOT=$(pwd)
DIST_DIR="$PROJECT_ROOT/dist/VDetect"
APPDIR="$PROJECT_ROOT/build/AppDir"
SCRIPTS_DIR="$PROJECT_ROOT/scripts"

# 2. Prerequisites Check
# echo "[*] Checking system dependencies..."
# REQUIRED_TOOLS=("python3" "pip" "wget" "convert")
# for tool in "${REQUIRED_TOOLS[@]}"; do
#     if ! command -v "$tool" &> /dev/null; then
#         echo "[!] Error: '$tool' is not installed."
#         if [ "$tool" == "convert" ]; then
#              echo "    Try: sudo apt install -y imagemagick"
#         elif [ "$tool" == "python3" ]; then
#              echo "    Try: sudo apt install -y python3"
#         fi
#         exit 1
#     fi
# done

# 3. Virtual Environment Detection
# An already active environment wins (the Docker build's /opt/venv: the
# mounted project's .venv belongs to the host and cannot run there).
if [ -n "$VIRTUAL_ENV" ]; then
    echo "[*] Using active virtual environment: $VIRTUAL_ENV"
elif [ -d ".venv" ]; then
    echo "[*] Using existing virtual environment: .venv"
    source .venv/bin/activate
# elif [ -d ".venv_linux" ]; then
#     echo "[*] Using existing virtual environment: .venv_linux"
#     source .venv_linux/bin/activate
# else
#     echo "[*] No existing virtual environment found. Creating .venv_linux..."
#     python3 -m venv .venv_linux
#     source .venv_linux/bin/activate
#     echo "[*] Updating pip and installing requirements..."
#     pip install --upgrade pip
#     pip install -r requirements.txt
#     pip install pyinstaller
fi

# Ensure PyInstaller is in the environment
if ! command -v pyinstaller &> /dev/null; then
    echo "[*] PyInstaller not found in environment. Installing..."
    pip install pyinstaller
fi

# Models are not in git (data/ is ignored); bundle them for offline targets
if [ ! -d "data/models" ] || [ -z "$(ls -A data/models 2>/dev/null)" ]; then
    echo "[!] data/models is empty: no models will be bundled."
    echo "    Run 'python scripts/prepare_models.py' first for offline installs."
fi

# 4. Build with PyInstaller
echo "[*] Cleaning old builds..."
rm -rf build/ dist/
echo "[*] Running PyInstaller..."
pyinstaller --clean --noconfirm vdetect.spec

if [ ! -d "$DIST_DIR" ]; then
    echo "[!] PyInstaller build failed. Check logs."
    exit 1
fi

# 5. Prepare AppDir
echo "[*] Preparing AppDir structure..."
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
mkdir -p "$APPDIR/usr/share/icons/hicolor/256x256/apps"

# Copy PyInstaller bundle to AppDir
cp -r "$DIST_DIR"/* "$APPDIR/usr/bin/"

# 6. Icons & Desktop File
echo "[*] Handling icon and desktop file..."
# 256x256 PNG kept in git next to icon.ico (no ImageMagick: some builds of
# ImageMagick 7 cannot decode .ico). linuxdeploy names the icon after the file,
# which must match Icon=vdetect in vdetect.desktop.
ICON_SRC="desktop/ui/assets/icon.png"
if [ ! -f "$ICON_SRC" ]; then
    echo "[!] $ICON_SRC not found."
    exit 1
fi
cp "$ICON_SRC" "$PROJECT_ROOT/vdetect.png"

# 7. Download LinuxDeploy
echo "[*] Setting up linuxdeploy..."
if [ ! -f "linuxdeploy-x86_64.AppImage" ]; then
    wget -q https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-x86_64.AppImage
    chmod +x linuxdeploy-x86_64.AppImage
fi

# 8. Final Build
echo "[*] Running linuxdeploy to generate AppImage..."

# We set VERSION environment variable for linuxdeploy
export VERSION=$(grep "VERSION =" backend/version.py | cut -d '"' -f 2 | head -n 1)
if [ -z "$VERSION" ]; then VERSION="2.0.0"; fi

OUTPUT_NAME="V-Detect-${VERSION}-x86_64.AppImage"
rm -f "$OUTPUT_NAME"

# APPIMAGE_EXTRACT_AND_RUN: run linuxdeploy (itself an AppImage) without FUSE.
# LDAI_OUTPUT (OUTPUT for older appimage plugins): fixed output file name.
APPIMAGE_EXTRACT_AND_RUN=1 LDAI_OUTPUT="$OUTPUT_NAME" OUTPUT="$OUTPUT_NAME" \
./linuxdeploy-x86_64.AppImage \
    --appdir "$APPDIR" \
    --executable "$APPDIR/usr/bin/VDetect" \
    --desktop-file "$SCRIPTS_DIR/vdetect.desktop" \
    --icon-file "$PROJECT_ROOT/vdetect.png" \
    --output appimage

if [ ! -f "$OUTPUT_NAME" ]; then
    echo "[!] linuxdeploy did not produce $OUTPUT_NAME. Check the output above."
    exit 1
fi
chmod +x "$OUTPUT_NAME"

echo ""
echo "[OK] Build complete!"
ls -lh "$OUTPUT_NAME"
# The AppImage runtime is static (libfuse built in) and only needs a fusermount
# binary, which Ubuntu desktops ship (fuse3). Not checked in the Docker build:
# the AppImage runs on the host, not in the container.
if [ ! -f /.dockerenv ] && ! command -v fusermount3 &> /dev/null && ! command -v fusermount &> /dev/null; then
    echo "[!] fusermount not found: the AppImage will not start on this machine."
    echo "    sudo apt install -y fuse3   (or run it with --appimage-extract-and-run)"
fi
