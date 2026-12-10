# Building V-Detect AppImage on Ubuntu

Follow these steps to create a portable AppImage of V-Detect from your Ubuntu system.

## 1. System Preparation
Open your terminal and install the necessary system dependencies:
```bash
sudo apt update
sudo apt install -y python3-venv python3-pip libgl1 libglib2.0-0 file libfuse2 wget imagemagick
```

> [!CAUTION]
> **Safety Warning:** On newer versions of Ubuntu (22.04+), **DO NOT** install the package named `fuse`. Only install `libfuse2`. Installing the `fuse` package can uninstall your desktop environment's file system components.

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
python scripts/prepare_models.py        # yolo26n; add sizes e.g. "n s"
python scripts/prepare_models.py data/models/best.pt data/models/rivet.pt   # custom models
```
Custom `.pt` files are converted only when passed as arguments; without
arguments only `yolo26n` is prepared.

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

### What the Script Does:
1.  **Detects Virtual Environment**: Activates `.venv` if present (create it and `pip install -r requirements-dev.txt` first).
2.  **Builds with PyInstaller**: Generates a Linux executable bundle in `dist/VDetect`.
3.  **Packages as AppImage**:
    - Downloads `linuxdeploy`.
    - Converts `desktop/ui/assets/icon.ico` to a PNG icon.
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

---
**Note:** If you are building on a very new version of Ubuntu (e.g., 24.04), the resulting AppImage may not run on older versions (e.g., 20.04) due to higher GLIBC versions. For maximum compatibility, build on the oldest Ubuntu version you intend to support (e.g., Ubuntu 20.04 or 22.04 LTS).
