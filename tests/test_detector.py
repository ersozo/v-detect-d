"""Torch-free detector: pre/post-processing, metadata, model loading."""

import os
import shutil
import subprocess
import sys

import cv2
import numpy as np
import pytest

import detector
from detector import letterbox, nms, parse_metadata_yaml, postprocess, scale_back

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_MODELS = os.path.join(ROOT, "data", "models")


def test_letterbox_centres_and_scales():
    img = np.zeros((480, 640, 3), np.uint8)
    out, gain, pad = letterbox(img, (640, 640))
    assert out.shape == (640, 640, 3)
    assert gain == (1.0, 1.0) and pad == (0, 80)
    assert out[0, 0, 0] == 114 and out[320, 320, 0] == 0


def test_scale_back_inverts_letterbox():
    img = np.zeros((720, 1280, 3), np.uint8)
    _, gain, pad = letterbox(img, (640, 640))
    # A box at (100,200)-(300,400) in the original lands here in letterbox pixels
    lb = np.array([[100 * gain[0] + pad[0], 200 * gain[1] + pad[1],
                    300 * gain[0] + pad[0], 400 * gain[1] + pad[1], 0.9, 0]], np.float32)
    np.testing.assert_allclose(scale_back(lb, gain, pad, (720, 1280))[0, :4], [100, 200, 300, 400], atol=1e-3)


def test_nms_suppresses_overlaps():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], np.float32)
    scores = np.array([0.9, 0.8, 0.7], np.float32)
    assert list(nms(boxes, scores, 0.5)) == [0, 2]


def _raw(boxes_cxcywh, cls_scores):
    """Build a raw [1, 4+nc, N] output."""
    return np.concatenate([np.asarray(boxes_cxcywh, np.float32),
                           np.asarray(cls_scores, np.float32)], axis=1).T[None]


def test_postprocess_raw_is_class_aware():
    # Two identical boxes of different classes both survive; a duplicate of class 0 does not
    out = postprocess(_raw(
        [[50, 50, 20, 20], [50, 50, 20, 20], [51, 51, 20, 20], [200, 200, 10, 10]],
        [[0.9, 0.0], [0.0, 0.8], [0.85, 0.0], [0.1, 0.2]],
    ), conf=0.25)
    assert sorted(out[:, 5].tolist()) == [0.0, 1.0]
    np.testing.assert_allclose(out[out[:, 5] == 0][0, :5], [40, 40, 60, 60, 0.9])


def test_postprocess_end2end():
    pred = np.array([[[1, 2, 3, 4, 0.9, 5], [1, 2, 3, 4, 0.1, 5]] + [[0] * 6] * 298], np.float32)
    out = postprocess(pred, conf=0.25)
    assert out.shape == (1, 6) and out[0, 5] == 5


def test_parse_metadata_yaml():
    meta = parse_metadata_yaml(
        "description: x\nimgsz:\n- 480\n- 640\nnames:\n  0: person\n  1: \"traffic light\"\n"
        "  2: 'it''s'\nargs:\n  batch: 1\nend2end: false\n")
    assert meta == {"imgsz": [480, 640], "names": {0: "person", 1: "traffic light", 2: "it's"},
                    "end2end": False}


def test_missing_and_pt_only_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(detector, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(detector, "BUNDLED_MODELS_DIR", None)
    d = detector.Detector("yok")
    assert not d.is_ready() and "bulunamadı" in d.error and d.detect(np.zeros((10, 10, 3), np.uint8)) == []
    (tmp_path / "best.pt").write_bytes(b"x")
    d = detector.Detector("best.pt")
    assert not d.is_ready() and "PyTorch" in d.error and "prepare_models.py best.pt" in d.error


def test_broken_export_reports_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(detector, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(detector, "BUNDLED_MODELS_DIR", None)
    (tmp_path / "bad.onnx").write_bytes(b"not a model")
    d = detector.Detector("bad")
    assert not d.is_ready() and d.error.startswith("Model yüklenemedi (bad.onnx)")


@pytest.mark.parametrize("name", ["yolo26n_openvino_model", "yolo26n.onnx"])
def test_real_model_loads_and_detects(name, tmp_path, monkeypatch):
    src = os.path.join(REAL_MODELS, name)
    if not os.path.exists(src):
        pytest.skip(f"{name} not exported (run scripts/prepare_models.py)")
    (shutil.copytree if os.path.isdir(src) else shutil.copy)(src, tmp_path / name)
    monkeypatch.setattr(detector, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(detector, "BUNDLED_MODELS_DIR", None)
    d = detector.Detector(name)
    assert d.is_ready(), d.error
    assert d.get_names()[0] == "person" and d.get_names()[9] == "traffic light"
    frame = np.full((480, 640, 3), 90, np.uint8)
    assert isinstance(d.detect(frame, detect_classes=list(range(80))), list)


GOLDEN = r"""
import json, sys
import numpy as np, cv2
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/backend"]
from ultralytics import YOLO
img = cv2.imread(sys.argv[3])
r = YOLO(sys.argv[2], task="detect")(img, conf=0.25, verbose=False)[0]
print(json.dumps(np.concatenate([r.boxes.xyxy.numpy(), r.boxes.conf.numpy()[:, None],
                                 r.boxes.cls.numpy()[:, None]], 1).tolist()))
"""


@pytest.mark.parametrize("name", ["yolo26n_openvino_model", "yolo26n.onnx"])
def test_matches_ultralytics(name, tmp_path, monkeypatch):
    """Same boxes as Ultralytics on its sample images (dev machines only)."""
    pytest.importorskip("ultralytics")
    import ultralytics
    src = os.path.join(REAL_MODELS, name)
    if not os.path.exists(src):
        pytest.skip(f"{name} not exported")
    assets = os.path.join(os.path.dirname(ultralytics.__file__), "assets")
    monkeypatch.setattr(detector, "MODELS_DIR", REAL_MODELS)
    monkeypatch.setattr(detector, "BUNDLED_MODELS_DIR", None)
    d = detector.Detector(name, confidence=0.25)
    assert d.is_ready(), d.error
    for img_name in ("bus.jpg", "zidane.jpg"):
        path = os.path.join(assets, img_name)
        # Separate process: Ultralytics patches cv2/torch state we don't want here
        out = subprocess.run([sys.executable, "-c", GOLDEN, ROOT, src, path],
                             capture_output=True, text=True, timeout=300)
        assert out.returncode == 0, out.stderr[-2000:]
        ref = np.array(__import__("json").loads(out.stdout.strip().splitlines()[-1]), np.float32).reshape(-1, 6)
        ours = d.predict(cv2.imread(path))
        assert len(ours) == len(ref), (img_name, ours, ref)
        ref, ours = ref[np.lexsort(ref[:, :2].T)], ours[np.lexsort(ours[:, :2].T)]
        np.testing.assert_array_equal(ours[:, 5], ref[:, 5])
        np.testing.assert_allclose(ours[:, :4], ref[:, :4], atol=2.0)
        np.testing.assert_allclose(ours[:, 4], ref[:, 4], atol=0.02)
