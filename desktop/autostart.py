"""Start V-Detect automatically (full screen) when the user logs in.

Usable from the packaged app (``VDetect --install-autostart`` /
``--remove-autostart``) and from development (``scripts/setup_startup.py``).
The entry always points at the *real* executable: the AppImage file, the
frozen exe, or ``python desktop/main.py`` in development.
"""

import ntpath
import os
import shlex
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_SCRIPT = os.path.join(ROOT, "desktop", "main.py")
ARGS = ["--fullscreen"]

LINUX_DESKTOP_NAME = "vdetect.desktop"
WINDOWS_LINK_NAME = "V-Detect.lnk"


def launch_command(exec_path: str | None = None) -> list[str]:
    """argv that starts the app full screen."""
    if exec_path:
        return [exec_path] + ARGS
    if os.environ.get("APPIMAGE"):           # running inside an AppImage
        return [os.environ["APPIMAGE"]] + ARGS
    if getattr(sys, "frozen", False):        # PyInstaller exe
        return [sys.executable] + ARGS
    return [sys.executable, MAIN_SCRIPT] + ARGS


def working_dir(argv: list[str]) -> str:
    """Project root in development, else the executable's folder."""
    if len(argv) > 1 and argv[1].endswith(".py"):
        return ROOT
    if "\\" in argv[0]:                      # Windows path (also when tested elsewhere)
        return ntpath.dirname(argv[0])
    return os.path.dirname(os.path.abspath(argv[0]))


# --- Linux (XDG autostart) ---------------------------------------------------

def _desktop_exec(argv: list[str]) -> str:
    # Desktop Entry spec: quote args containing reserved characters
    def q(a):
        if any(c in a for c in ' \t\n"\'\\><~|&;$*?#()`'):
            return '"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$") + '"'
        return a
    return " ".join(q(a) for a in argv)


def linux_entry(argv: list[str]) -> str:
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=V-Detect",
        "Comment=AI-Powered Object Detection Application",
        f"Exec={_desktop_exec(argv)}",
        f"Path={working_dir(argv)}",
        "Icon=vdetect",
        "Terminal=false",
        "X-GNOME-Autostart-enabled=true",
        "",
    ])


def linux_autostart_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "autostart", LINUX_DESKTOP_NAME)


def install_linux(exec_path: str | None = None) -> str:
    path = linux_autostart_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(linux_entry(launch_command(exec_path)))
    os.chmod(path, 0o644)
    return path


# --- Windows (Startup folder shortcut) ----------------------------------------

def windows_startup_dir() -> str:
    return os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")


def windows_shortcut_script(link: str, argv: list[str]) -> str:
    """PowerShell that creates the .lnk via WScript.Shell (no extra packages)."""
    def ps(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"
    target, args = argv[0], subprocess.list2cmdline(argv[1:])
    workdir = working_dir(argv)
    return "; ".join([
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({ps(link)})",
        f"$s.TargetPath = {ps(target)}",
        f"$s.Arguments = {ps(args)}",
        f"$s.WorkingDirectory = {ps(workdir)}",
        f"$s.IconLocation = {ps(target)}",
        "$s.Save()",
    ])


def install_windows(exec_path: str | None = None) -> str:
    link = os.path.join(windows_startup_dir(), WINDOWS_LINK_NAME)
    script = windows_shortcut_script(link, launch_command(exec_path))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                   check=True, capture_output=True)
    return link


# --- Public API ---------------------------------------------------------------

def install(exec_path: str | None = None) -> str:
    if sys.platform == "win32":
        return install_windows(exec_path)
    if sys.platform.startswith("linux"):
        return install_linux(exec_path)
    raise RuntimeError(f"Otomatik başlatma bu platformda desteklenmiyor: {sys.platform}")


def remove() -> str | None:
    if sys.platform == "win32":
        path = os.path.join(windows_startup_dir(), WINDOWS_LINK_NAME)
    elif sys.platform.startswith("linux"):
        path = linux_autostart_path()
    else:
        return None
    if os.path.exists(path):
        os.remove(path)
        return path
    return None


def describe(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)
