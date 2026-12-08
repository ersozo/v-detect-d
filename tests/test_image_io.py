"""Unicode-safe image writing (Windows cv2.imwrite fails on non-ASCII paths)."""

import os
import re

import cv2
import numpy as np
import pytest

import image_io
from image_io import VideoWriter, imwrite, recover_staged_videos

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


# ----------------------------------------------------------------------
# VideoWriter
# ----------------------------------------------------------------------

FOURCC = cv2.VideoWriter_fourcc(*"MJPG")
SIZE = (64, 48)


def _record(writer, n=5):
    assert writer.isOpened()
    for i in range(n):
        writer.write(np.full((SIZE[1], SIZE[0], 3), i * 40, np.uint8))
    writer.release()
    if writer.mover:
        writer.mover.join(10)


def _frames(path):
    data = np.fromfile(path, np.uint8)
    assert data.size > 0 and data[:4].tobytes() == b"RIFF"
    return data.tobytes().count(b"\xff\xd8\xff")  # MJPG: one JPEG per frame


@pytest.fixture
def turkish_dir(tmp_path):
    d = tmp_path / "Gövde Hattı" / "training" / "session_1"
    d.mkdir(parents=True)
    return d


@pytest.fixture
def ascii_only_cv2(monkeypatch):
    """Windows-like OpenCV: a non-ASCII path silently fails to open."""
    real = cv2.VideoWriter
    opened = []

    def fake(path, *a):
        opened.append(path)
        return real(path if path.isascii() else "/nonexistent/x.avi", *a)

    monkeypatch.setattr(image_io.cv2, "VideoWriter", fake)
    return opened


def test_video_non_ascii_path_native(turkish_dir):
    path = str(turkish_dir / "rec_1.avi")
    w = VideoWriter(path, FOURCC, 10, SIZE, ascii_only=False)
    _record(w)
    assert w.target == path and _frames(path) == 5


def test_video_via_short_path(turkish_dir, tmp_path, monkeypatch, ascii_only_cv2):
    short = tmp_path / "GOVDEH~1"
    short.symlink_to(turkish_dir, target_is_directory=True)  # stands in for the 8.3 name
    monkeypatch.setattr(image_io, "_short_path", lambda folder: str(short))
    path = str(turkish_dir / "rec_2.avi")
    w = VideoWriter(path, FOURCC, 10, SIZE, ascii_only=True)
    assert w.target == str(short / "rec_2.avi") and w.staged is None
    _record(w)
    assert _frames(path) == 5


def test_video_staged_and_moved(turkish_dir, tmp_path, monkeypatch, ascii_only_cv2):
    stage_root = tmp_path / "tmp"
    stage_root.mkdir()
    monkeypatch.setattr(image_io, "_short_path", lambda folder: None)  # 8.3 names disabled
    monkeypatch.setattr(image_io.tempfile, "gettempdir", lambda: str(stage_root))
    monkeypatch.delenv("ProgramData", raising=False)
    path = str(turkish_dir / "rec_3.avi")
    w = VideoWriter(path, FOURCC, 10, SIZE, ascii_only=True)
    assert w.target.isascii() and w.target.startswith(str(stage_root))
    assert open(w.target + image_io.STAGING_SUFFIX, encoding="utf-8").read() == path
    _record(w)
    assert _frames(path) == 5
    assert os.listdir(stage_root / "vdetect-video") == []        # file and sidecar gone


def test_staged_video_recovered_on_start(turkish_dir, tmp_path, monkeypatch):
    stage = tmp_path / "tmp" / "vdetect-video"
    stage.mkdir(parents=True)
    monkeypatch.setattr(image_io.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.delenv("ProgramData", raising=False)
    dst = turkish_dir / "rec_4.avi"
    (stage / "ab12_rec_4.avi").write_bytes(b"RIFF....")                    # process was killed
    (stage / "ab12_rec_4.avi.target").write_text(str(dst), encoding="utf-8")
    (stage / "gone.avi.target").write_text(str(dst), encoding="utf-8")     # orphan sidecar
    assert recover_staged_videos() == 1
    assert dst.read_bytes() == b"RIFF...." and os.listdir(stage) == []


def test_video_open_failure_cleans_staging(tmp_path, monkeypatch):
    stage_root = tmp_path / "tmp"
    stage_root.mkdir()
    monkeypatch.setattr(image_io, "_short_path", lambda folder: None)
    monkeypatch.setattr(image_io.tempfile, "gettempdir", lambda: str(stage_root))
    monkeypatch.delenv("ProgramData", raising=False)
    real = cv2.VideoWriter
    monkeypatch.setattr(image_io.cv2, "VideoWriter",                   # e.g. codec missing
                        lambda *a: real("/nonexistent/x.avi", *a[1:]))
    w = VideoWriter(str(tmp_path / "Şube" / "rec.avi"), FOURCC, 10, SIZE, ascii_only=True)
    assert not w.isOpened() and w.staged is None
    assert os.listdir(stage_root / "vdetect-video") == []


def test_app_code_does_not_use_cv2_videowriter():
    """cv2.VideoWriter breaks on Turkish paths on Windows; use image_io.VideoWriter."""
    bad = []
    for top in ("backend", "desktop"):
        for dirpath, _, files in os.walk(os.path.join(ROOT, top)):
            for f in files:
                if f.endswith(".py") and f != "image_io.py":
                    p = os.path.join(dirpath, f)
                    with open(p, encoding="utf-8") as fh:
                        if re.search(r"cv2\.VideoWriter\(", fh.read()):
                            bad.append(os.path.relpath(p, ROOT))
    assert not bad, bad
