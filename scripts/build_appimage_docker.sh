#!/bin/bash
# scripts/build_appimage_docker.sh - Build the AppImage inside Ubuntu 22.04
#
# The result runs on Ubuntu 22.04 and newer, whatever this machine runs.
# Needs only Docker (x86_64 host); no Python, FUSE or system libraries here.
# Exported models must already be in data/models (scripts/prepare_models.py,
# or copy the .onnx files from another machine).
#
#   bash scripts/build_appimage_docker.sh

set -e

cd "$(dirname "$0")/.."
IMAGE="vdetect-appimage-build:22.04"

if ! command -v docker &> /dev/null; then
    echo "[!] Docker not found. Ubuntu: sudo apt install -y docker.io"
    echo "    then: sudo usermod -aG docker \$USER  (log out and in)"
    exit 1
fi

echo "[*] Preparing the build image (first run: several minutes)..."
docker build --platform linux/amd64 -t "$IMAGE" -f scripts/appimage.Dockerfile .

echo "[*] Building the AppImage in the container..."
# Own user: files in build/, dist/ and the AppImage stay yours, not root's.
docker run --rm --platform linux/amd64 \
    --user "$(id -u):$(id -g)" \
    -v "$(pwd)":/src -w /src \
    "$IMAGE" bash scripts/build_appimage.sh
