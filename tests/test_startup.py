"""Spawned camera processes must not pull in Qt / app state (#14)."""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT = r"""
import runpy, sys
# This is what multiprocessing "spawn" does with the parent's main module
runpy.run_path(sys.argv[1], run_name="__mp_main__")
heavy = [m for m in ("PySide6", "qasync", "desktop.core.app_state", "sqlite3", "torch", "ultralytics")
         if m in sys.modules]
print("HEAVY:" + ",".join(heavy))
"""


def test_main_module_is_light_when_reimported():
    out = subprocess.run(
        [sys.executable, "-c", SCRIPT, os.path.join(ROOT, "desktop", "main.py")],
        capture_output=True, text=True, timeout=120,
    )
    assert out.returncode == 0, out.stderr
    line = [l for l in out.stdout.splitlines() if l.startswith("HEAVY:")][-1]
    assert line == "HEAVY:", f"heavy modules imported in spawned child: {line}"
