"""Install/remove V-Detect autostart (full screen at login).

Development:
    python scripts/setup_startup.py                 # python desktop/main.py --fullscreen
    python scripts/setup_startup.py --exec /opt/V-Detect.AppImage
    python scripts/setup_startup.py --remove

Packaged app (no Python needed):
    VDetect.exe --install-autostart        |  ./V-Detect.AppImage --install-autostart
    VDetect.exe --remove-autostart         |  ./V-Detect.AppImage --remove-autostart
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from desktop import autostart  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exec", dest="exec_path", help="Executable to start (e.g. the AppImage path)")
    parser.add_argument("--remove", action="store_true", help="Remove the autostart entry")
    args = parser.parse_args()
    try:
        if args.remove:
            path = autostart.remove()
            print(f"Removed: {path}" if path else "No autostart entry found.")
        else:
            path = autostart.install(args.exec_path)
            print(f"Autostart entry created: {path}")
            print(f"Command: {autostart.describe(autostart.launch_command(args.exec_path))}")
    except Exception as e:
        print(f"Error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
