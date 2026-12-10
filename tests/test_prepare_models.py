"""scripts/prepare_models.py: which models are converted, what gets bundled."""

import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("prepare_models", os.path.join(ROOT, "scripts", "prepare_models.py"))
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


def _touch(folder, *names):
    for n in names:
        (folder / n).write_bytes(b"x")


def test_default_converts_yolo26n_and_every_pt(tmp_path):
    _touch(tmp_path, "rivet.pt", "best.pt", "yolo26n.pt", "yolo26s.pt", "yolo26-custom.pt", "notes.txt")
    assert prepare.default_models(str(tmp_path)) == [
        "n",
        str(tmp_path / "best.pt"),
        str(tmp_path / "rivet.pt"),
        str(tmp_path / "yolo26-custom.pt"),
        "s",
    ]


def test_default_without_models_folder(tmp_path):
    assert prepare.default_models(str(tmp_path / "missing")) == ["n"]


def test_bundled_exports_match_spec_filter(tmp_path):
    _touch(tmp_path, "best.onnx", "best.onnx.export_complete", "best.pt")
    (tmp_path / "yolo26n_openvino_model").mkdir()
    assert prepare.bundled_exports(str(tmp_path)) == ["best.onnx", "yolo26n_openvino_model"]
