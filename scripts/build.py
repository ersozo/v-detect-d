"""Build the Windows distribution: PyInstaller bundle + (optional) Inno Setup installer.

Usage (from any directory, inside the project's virtual environment):

    python scripts/build.py
"""

import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ISCC_CANDIDATES = [
    shutil.which("iscc"),
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
]


def read_version() -> str:
    with open(os.path.join(ROOT, "backend", "version.py"), encoding="utf-8") as f:
        m = re.search(r'VERSION\s*=\s*"([^"]+)"', f.read())
    return m.group(1) if m else "0.0.0"


def main() -> int:
    os.chdir(ROOT)
    version = read_version()
    print(f"Working directory: {ROOT}")
    print(f"Building V-Detect v{version} with PyInstaller...")

    if os.path.exists("dist"):
        print("Cleaning old 'dist' folder...")
        shutil.rmtree("dist")

    # Use the PyInstaller of the interpreter running this script (works for
    # any virtual environment location / OS).
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "vdetect.spec"]
    print("Executing:", " ".join(cmd))
    try:
        subprocess.check_call(cmd)
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"\nError building with PyInstaller: {e}")
        print("Is PyInstaller installed in this environment? (pip install -r requirements-dev.txt)")
        return 1
    print("\nPyInstaller build finished: dist/VDetect/")

    if sys.platform != "win32":
        return 0

    iscc = next((p for p in ISCC_CANDIDATES if p and os.path.exists(p)), None)
    iscc_cmd = ["ISCC.exe", f"/DMyAppVersion={version}", "vdetect_installer.iss"]
    if not iscc:
        print("\nInno Setup (ISCC.exe) not found; installer not built.")
        print("Install Inno Setup 6, then run:")
        print("  " + " ".join(f'"{a}"' if " " in a else a for a in iscc_cmd))
        return 0

    iscc_cmd[0] = iscc
    print("\nBuilding installer:", " ".join(iscc_cmd))
    try:
        subprocess.check_call(iscc_cmd)
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"Error building installer: {e}")
        return 1
    print("Installer created in 'Output/' (VDetect_Setup.exe)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
