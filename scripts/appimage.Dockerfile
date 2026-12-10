# AppImage build environment: Ubuntu 22.04, so the AppImage runs on 22.04 and
# every newer release (an AppImage only runs on the glibc it was built against
# or newer). Used by scripts/build_appimage_docker.sh; the build context holds
# only requirements.txt (see .dockerignore).
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Python 3.10, build tools, and the libraries Qt / OpenCV load, so PyInstaller
# bundles them instead of requiring them on every target machine.
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python3-pip libpython3.10 \
        file wget ca-certificates binutils \
        libgl1 libegl1 libglib2.0-0 libfontconfig1 libfreetype6 libdbus-1-3 \
        libxkbcommon0 libxkbcommon-x11-0 \
        libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
        libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xfixes0 \
        libxcb-xinerama0 libxcb-xkb1 libx11-xcb1 \
    && rm -rf /var/lib/apt/lists/*

# Runtime requirements + PyInstaller only (no PyTorch: models are exported
# beforehand and found in the mounted data/models).
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r /tmp/requirements.txt "pyinstaller>=6.4.0"

ENV VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    HOME=/tmp
