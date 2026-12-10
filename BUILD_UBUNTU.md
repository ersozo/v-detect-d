# Building V-Detect AppImage on Ubuntu

Follow these steps to create a portable AppImage of V-Detect from your Ubuntu system.

## 1. System Preparation
Open your terminal and install the necessary system dependencies:
```bash
sudo apt update
sudo apt install -y python3-venv python3-pip libgl1 libglib2.0-0 file wget \
    libxkbcommon-x11-0 libxcb-image0 libxcb-icccm4 libxcb-keysyms1 libxcb-render-util0 libxcb-cursor0
```
The `libxcb-*` / `libxkbcommon-x11` packages are what Qt's X11 (xcb) plugin needs. If
they are missing, PyInstaller prints `WARNING: Library not found: could not resolve
'libxkbcommon-x11.so.0'` (and similar) and the AppImage depends on them being installed
on every target machine.

FUSE: neither the build nor the V-Detect AppImage needs `libfuse2`. The AppImage
uses the static runtime (libfuse built in) and only needs the `fusermount` command
from `fuse3`, which Ubuntu desktops (22.04+) ship. On a minimal install:
`sudo apt install -y fuse3`.

> [!CAUTION]
> **Safety Warning:** On Ubuntu 22.04+, **DO NOT** install the package named `fuse` (FUSE 2): it replaces `fuse3` and can uninstall your desktop environment's file system components.

## 2. Using the Build Script
I have provided an automation script in `scripts/build_appimage.sh`. 

### Granting Permissions
Make the script executable:
```bash
chmod +x scripts/build_appimage.sh
```

### Preparing Models (required)
`data/` is not stored in git and the app has no PyTorch, so models must be
exported before building (the build stops otherwise). Run once inside the
project's virtual environment (with `requirements-dev.txt` installed):
```bash
python scripts/prepare_models.py        # yolo26n + every .pt in data/models
python scripts/prepare_models.py n s    # only the given sizes / .pt paths
```
Put custom `.pt` files into `data/models/` first. Every export in `data/models/`
is bundled into the AppImage; the script lists them at the end, so delete the
ones you do not want to ship before building.

**No PyTorch on the build machine:** `.onnx` files are platform-independent.
Export them on another machine (e.g. a Mac with the dev requirements), copy
the `.onnx` files into `data/models/` here, and skip `prepare_models.py`.
Then `.venv` only needs `pip install -r requirements.txt` (the build script
installs PyInstaller itself).

### Running the Build
Run the script from the **project root**:
```bash
./scripts/build_appimage.sh
```

### Building in Docker (recommended for distribution)
An AppImage only runs on the Ubuntu release it was built on or newer. To get one
file that runs on **Ubuntu 22.04 and every newer release**, build inside an
Ubuntu 22.04 container. The host needs only Docker (x86_64); no Python, `.venv`,
FUSE or the libraries from section 1:
```bash
sudo apt install -y docker.io && sudo usermod -aG docker $USER   # once; log out and in
bash scripts/build_appimage_docker.sh
```
The models must already be in `data/models/` (see above). The first run prepares
the build image (several minutes, ~3-4 GB); later runs take as long as a normal
build. The AppImage lands in the project root as usual. The X11 libraries are
installed in the image, so they are bundled; target machines need nothing extra
(a minimal, non-desktop install needs `fuse3`).

### What the Script Does:
1.  **Detects Virtual Environment**: Activates `.venv` if present (create it and `pip install -r requirements-dev.txt` first).
2.  **Builds with PyInstaller**: Generates a Linux executable bundle in `dist/VDetect`.
3.  **Packages as AppImage**:
    - Downloads `linuxdeploy`.
    - Uses `desktop/ui/assets/icon.png` (256x256) as the AppImage icon.
    - Packages everything into a single `.AppImage` file.

## 3. Deployment
Once the process is finished, you will find a file like `V-Detect-2.0.0-x86_64.AppImage` in the root directory.

### To Run:
```bash
chmod +x V-Detect-2.0.0-x86_64.AppImage
./V-Detect-2.0.0-x86_64.AppImage
```

### Add to the Application Menu (with icon)
```bash
mkdir -p ~/Applications && mv V-Detect-2.0.0-x86_64.AppImage ~/Applications/
~/Applications/V-Detect-2.0.0-x86_64.AppImage --install-menu   # undo: --remove-menu
```
V-Detect then appears in the application menu (right-click → Add to Favorites to pin
it to the dock). Like autostart, the entry stores the AppImage's absolute path.

### Start Automatically at Login (full screen)
```bash
./V-Detect-2.0.0-x86_64.AppImage --install-autostart   # undo: --remove-autostart
```
The autostart entry stores the AppImage's absolute path, so keep the file where it was
when you ran the command (re-run it after moving the file).

> [!TIP]
> **Using uv?** The script automatically detects your `.venv` folder. Just make sure you are in the project root before running `./scripts/build_appimage.sh`.

## 4. Troubleshooting

**`qt.qpa.plugin: Could not load the Qt platform plugin "xcb"`** when starting the
AppImage on another machine: install the X11 libraries there:
```bash
sudo apt install -y libxkbcommon-x11-0 libxcb-image0 libxcb-icccm4 libxcb-keysyms1 libxcb-render-util0 libxcb-cursor0
```

**`No suitable fusermount binary found`** (or `Cannot mount AppImage`): that
machine has no `fusermount`; `sudo apt install -y fuse3`. Without installing anything, `./V-Detect-….AppImage --appimage-extract-and-run` also
starts it (slower: unpacks to /tmp on every start).

## 5. Changing the Icon
The icon lives in two files that must show the same image:

| File | Used by |
|---|---|
| `desktop/ui/assets/icon.ico` | Windows: `VDetect.exe`, installer, Start menu / desktop shortcuts |
| `desktop/ui/assets/icon.png` | Linux: AppImage icon, application menu (`--install-menu`) |

Replace `icon.ico` (multi-size, including 256x256), then regenerate the PNG from it
inside the project's virtual environment:
```bash
python -c "from PySide6.QtGui import QImageReader as R; r=R('desktop/ui/assets/icon.ico'); \
imgs=[(r.jumpToImage(i), r.read())[1] for i in range(r.imageCount())]; \
max(imgs, key=lambda m: m.width()).save('desktop/ui/assets/icon.png')"
```
The PNG must be square; 256x256 is the safe size for linuxdeploy. Rebuild, then on
Linux re-run `--install-menu` so the menu picks up the new icon (some desktops only
refresh it after logging out and in).

---
**Note:** If you are building on a very new version of Ubuntu (e.g., 24.04), the resulting AppImage may not run on older versions (e.g., 22.04) due to higher GLIBC versions. Build on the oldest Ubuntu version you intend to support, or use the Docker build above (Ubuntu 22.04).
