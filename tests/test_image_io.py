"""Unicode-safe image writing (Windows cv2.imwrite fails on non-ASCII paths)."""

import os
import re

import cv2
import numpy as np

from image_io import imwrite

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_imwrite_non_ascii_path(tmp_path):
    folder = tmp_path / "Gövde Hattı şğü" / "detections"
    folder.mkdir(parents=True)
    path = str(folder / "1700000000.jpg")
    img = np.full((20, 30, 3), 200, np.uint8)
    assert imwrite(path, img)
    back = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    assert back.shape == img.shape


def test_imwrite_reports_failure(tmp_path):
    assert not imwrite(str(tmp_path / "yok" / "x.jpg"), np.zeros((5, 5, 3), np.uint8))
    assert not imwrite(str(tmp_path / "x.jpg"), np.zeros((0, 0, 3), np.uint8))


def test_app_code_does_not_use_cv2_imwrite():
    """cv2.imwrite/imread break on Turkish paths on Windows; use image_io."""
    bad = []
    for top in ("backend", "desktop"):
        for dirpath, _, files in os.walk(os.path.join(ROOT, top)):
            for f in files:
                if f.endswith(".py"):
                    p = os.path.join(dirpath, f)
                    with open(p, encoding="utf-8") as fh:
                        if re.search(r"cv2\.(imwrite|imread)\(", fh.read()):
                            bad.append(os.path.relpath(p, ROOT))
    assert not bad, bad
