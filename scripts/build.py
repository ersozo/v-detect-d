"""Build the Windows distribution: PyInstaller bundle + (optional) Inno Setup installer.

Usage (from any directory, inside the project's virtual environment):

    python scripts/build.py
"""

import os
import glob
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INSTALLER = os.path.join("Output", "VDetect_Setup.exe")


def _registry_iscc() -> list[str]:
    """Inno Setup install folders recorded by its uninstaller (any location)."""
    try:
        import winreg
    except ImportError:
        return []
    found = []
    keys = [r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"]
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for key in keys:
            for name in ("Inno Setup 6_is1", "Inno Setup 7_is1", "Inno Setup 5_is1"):
                try:
                    with winreg.OpenKey(hive, key + "\\" + name) as k:
                        loc, _ = winreg.QueryValueEx(k, "InstallLocation")
                        found.append(os.path.join(loc, "ISCC.exe"))
                except OSError:
                    pass
    return found


def iscc_candidates(env=os.environ) -> list[str]:
    """Where ISCC.exe may be, most explicit first."""
    explicit = env.get("ISCC")
    if explicit and os.path.isdir(explicit):
        explicit = os.path.join(explicit, "ISCC.exe")
    cands = [explicit, shutil.which("iscc")] + _registry_iscc()
    # Per-machine installs and "install for me only" (%LOCALAPPDATA%\Programs)
    bases = [env.get("ProgramFiles(x86)"), env.get("ProgramFiles"),
             os.path.join(env["LOCALAPPDATA"], "Programs") if env.get("LOCALAPPDATA") else None,
             r"C:\Program Files (x86)", r"C:\Program Files"]
    for base in filter(None, bases):
        cands += sorted(glob.glob(os.path.join(base, "Inno Setup*", "ISCC.exe")), reverse=True)
    return [c for c in cands if c]


def find_iscc(env=os.environ) -> str | None:
    return next((p for p in iscc_candidates(env) if os.path.isfile(p)), None)


# Antivirus scanners lock the freshly written setup.exe while ISCC stamps its
# icon / version resources; the error is transient, so retry a few times.
AV_LOCK_MARKERS = ("EndUpdateResource", "BeginUpdateResource", "UpdateResource failed")
ISCC_ATTEMPTS = 4
ISCC_RETRY_DELAY_S = 10


def run_iscc(cmd: list[str], attempts: int = ISCC_ATTEMPTS, delay: float = ISCC_RETRY_DELAY_S,
             run=subprocess.run, sleep=time.sleep) -> bool:
    """Run ISCC, retrying only on the antivirus resource-lock error."""
    for attempt in range(1, attempts + 1):
        try:
            proc = run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        except OSError as e:
            print(f"Error starting ISCC: {e}")
            return False
        print(proc.stdout, end="")
        if proc.returncode == 0:
            return True
        if not any(m in proc.stdout for m in AV_LOCK_MARKERS):
            print(f"Error building installer (ISCC exit code {proc.returncode})")
            return False
        if attempt < attempts:
            print(f"\nAntivirus locked the installer file (attempt {attempt}/{attempts}); "
                  f"retrying in {delay:.0f} s...")
            sleep(delay)
    print("\nInstaller could not be written: antivirus keeps locking Output\\VDetect_Setup.exe.")
    print("Ask IT to exclude this project's Output folder from scanning, then run again:")
    print("  " + " ".join(f'"{a}"' if " " in a else a for a in cmd))
    return False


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
    if os.path.exists(INSTALLER):
        # Never leave an installer from an older build next to the new one
        print(f"Removing old {INSTALLER}...")
        os.remove(INSTALLER)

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

    iscc = find_iscc()
    iscc_cmd = ["ISCC.exe", f"/DMyAppVersion={version}", "vdetect_installer.iss"]
    if not iscc:
        print("\nInno Setup (ISCC.exe) not found; installer NOT built (Output/ has no installer).")
        print("Looked in: PATH, the registry, Program Files and %LOCALAPPDATA%\\Programs.")
        print("Install Inno Setup 6, or point to it and rebuild:")
        print('  set ISCC=C:\\path\\to\\ISCC.exe  &&  python scripts\\build.py')
        print("or build only the installer:")
        print("  " + " ".join(f'"{a}"' if " " in a else a for a in iscc_cmd))
        return 1

    iscc_cmd[0] = iscc
    print("\nBuilding installer:", " ".join(iscc_cmd))
    if not run_iscc(iscc_cmd):
        return 1
    if not os.path.isfile(INSTALLER):
        print(f"Error: ISCC finished but {INSTALLER} was not created")
        return 1
    print(f"Installer created: {INSTALLER} (v{version})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
