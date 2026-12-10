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
if [ -d ".venv" ]; then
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
# ImageMagick 7 ships 'magick'; 6 (Ubuntu default) ships 'convert'
if command -v magick &> /dev/null; then
    IM="magick"
elif command -v convert &> /dev/null; then
    IM="convert"
else
    echo "[!] ImageMagick not found. Install it: sudo apt install -y imagemagick"
    exit 1
fi

if [ -f "desktop/ui/assets/icon.ico" ]; then
    echo "    Converting .ico to .png..."
    $IM "desktop/ui/assets/icon.ico[0]" "$PROJECT_ROOT/vdetect.png"
fi

if [ ! -f "vdetect.png" ]; then
    echo "[!] Warning: vdetect.png not found and conversion failed."
    echo "    Creating a dummy icon (this is not recommended for production)."
    $IM -size 256x256 xc:blue "$PROJECT_ROOT/vdetect.png"
fi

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

./linuxdeploy-x86_64.AppImage \
    --appdir "$APPDIR" \
    --executable "$APPDIR/usr/bin/VDetect" \
    --desktop-file "$SCRIPTS_DIR/vdetect.desktop" \
    --icon-file "$PROJECT_ROOT/vdetect.png" \
    --output appimage

echo ""
echo "[OK] Build complete!"
ls -lh *.AppImage
