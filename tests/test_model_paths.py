"""Resolving the camera's model setting to an exported model."""

import model_paths
from model_paths import missing_model_message, model_candidates, model_kind, orphan_pt, resolve_model


def _ov(folder):
    folder.mkdir()
    (folder / "m.xml").write_text("<xml/>")
    (folder / "m.bin").write_bytes(b"\0" * 8)


def test_sizes_map_to_exports(tmp_path):
    path, exists = resolve_model("s", str(tmp_path))
    assert not exists and path.endswith("yolo26s" + model_paths._EXPORT_SUFFIXES[0])
    (tmp_path / "yolo26s.onnx").write_bytes(b"x")
    assert resolve_model("s", str(tmp_path)) == (str(tmp_path / "yolo26s.onnx"), True)


def test_pt_setting_uses_export_next_to_it(tmp_path):
    (tmp_path / "best.pt").write_bytes(b"x")
    assert resolve_model("best.pt", str(tmp_path))[1] is False
    assert orphan_pt("best.pt", str(tmp_path)) == str(tmp_path / "best.pt")
    assert "PyTorch" in missing_model_message("best.pt", str(tmp_path))
    _ov(tmp_path / "best_openvino_model")
    for setting in ("best.pt", "best", "best_openvino_model"):
        path, exists = resolve_model(setting, str(tmp_path))
        assert exists and model_kind(path) == "openvino", setting
    assert orphan_pt("best.pt", str(tmp_path)) is None


def test_incomplete_export_skipped(tmp_path):
    (tmp_path / "mod_openvino_model").mkdir()
    (tmp_path / "mod_openvino_model" / "m.xml").write_text("<xml/>")   # .bin missing
    (tmp_path / "mod.onnx").write_bytes(b"")                           # empty
    assert model_candidates("mod", str(tmp_path)) == []


def test_both_exports_listed_for_fallback(tmp_path):
    _ov(tmp_path / "mod_openvino_model")
    (tmp_path / "mod.onnx").write_bytes(b"x")
    kinds = [model_kind(p) for p in model_candidates("mod", str(tmp_path))]
    assert sorted(kinds) == ["onnx", "openvino"]


def test_bundled_fallback_and_missing(tmp_path):
    user, bundled = tmp_path / "u", tmp_path / "b"
    user.mkdir(); bundled.mkdir()
    (bundled / "mod.onnx").write_bytes(b"x")
    assert resolve_model("mod.onnx", str(user), str(bundled)) == (str(bundled / "mod.onnx"), True)
    assert resolve_model("mod", str(user), str(bundled)) == (str(bundled / "mod.onnx"), True)
    assert resolve_model(" 'yok' ", str(user), str(bundled))[1] is False


def test_model_kind():
    assert model_kind("a/best.pt") == "pt"
    assert model_kind("a/best_openvino_model/") == "openvino"
    assert model_kind("best.ONNX") == "onnx"
    assert model_kind("best.engine") is None
