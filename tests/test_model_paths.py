"""Resolving the camera's model setting to a file (custom models)."""

from model_paths import model_kind, resolve_model


def test_sizes_and_official(tmp_path):
    path, exists = resolve_model("s", str(tmp_path))
    assert path == str(tmp_path / "yolo26s.pt") and not exists


def test_name_without_extension(tmp_path):
    (tmp_path / "best.pt").write_bytes(b"x")
    assert resolve_model("best", str(tmp_path)) == (str(tmp_path / "best.pt"), True)
    # Only the converted folder present -> use it directly
    (tmp_path / "best.pt").unlink()
    (tmp_path / "best_openvino_model").mkdir()
    path, exists = resolve_model("best", str(tmp_path))
    assert exists and model_kind(path) == "openvino"


def test_bundled_fallback_and_missing(tmp_path):
    user, bundled = tmp_path / "u", tmp_path / "b"
    user.mkdir(); bundled.mkdir()
    (bundled / "m.onnx").write_bytes(b"x")
    assert resolve_model("m.onnx", str(user), str(bundled)) == (str(bundled / "m.onnx"), True)
    assert resolve_model(" 'yok' ", str(user), str(bundled)) == (str(user / "yok.pt"), False)


def test_model_kind():
    assert model_kind("a/best.pt") == "pt"
    assert model_kind("a/best_openvino_model/") == "openvino"
    assert model_kind("best.ENGINE") == "engine"
    assert model_kind("best.txt") is None
