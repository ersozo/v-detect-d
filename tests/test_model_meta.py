"""Reading class names from model files without loading the model."""

import os
import shutil

import pytest

import model_meta
from model_meta import onnx_custom_metadata, read_class_names

REAL_MODELS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "models")


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _ld(field: int, payload: bytes) -> bytes:
    return _varint(field << 3 | 2) + _varint(len(payload)) + payload


def _onnx_bytes(props: dict[str, str]) -> bytes:
    """Minimal ModelProto: ir_version, a fake graph, a fixed64, metadata_props."""
    body = _varint(1 << 3) + _varint(9)                       # ir_version = 9
    body += _ld(7, b"\x00" * 300)                              # 'graph', skipped
    body += _varint(99 << 3 | 1) + b"\x00" * 8                 # unknown fixed64
    for k, v in props.items():
        body += _ld(14, _ld(1, k.encode()) + _ld(2, v.encode()))
    return body


def _openvino(folder, xml="<net/>", meta=None):
    os.makedirs(folder)
    with open(os.path.join(folder, "m.xml"), "w") as f:
        f.write(xml)
    with open(os.path.join(folder, "m.bin"), "wb") as f:
        f.write(b"\0")
    if meta is not None:
        with open(os.path.join(folder, "metadata.yaml"), "w", encoding="utf-8") as f:
            f.write(meta)


def test_onnx_names(tmp_path):
    (tmp_path / "best.onnx").write_bytes(
        _onnx_bytes({"names": "{0: 'gövde', 1: 'vida'}", "imgsz": "[640, 640]"}))
    assert onnx_custom_metadata(str(tmp_path / "best.onnx"))["imgsz"] == "[640, 640]"
    assert read_class_names("best", str(tmp_path)) == {0: "gövde", 1: "vida"}


def test_openvino_metadata_yaml_and_xml_fallback(tmp_path):
    _openvino(tmp_path / "a_openvino_model", meta="names:\n  0: govde\n  1: 'pul'\n")
    assert read_class_names("a", str(tmp_path)) == {0: "govde", 1: "pul"}
    _openvino(tmp_path / "b_openvino_model",
              xml='<net><layers><layer id="0"/></layers><rt_info><model_info>'
                  '<labels value="person traffic_light"/></model_info></rt_info></net>')
    assert read_class_names("b", str(tmp_path)) == {0: "person", 1: "traffic light"}


def test_missing_or_unreadable(tmp_path):
    assert read_class_names("yok", str(tmp_path)) is None
    (tmp_path / "bad.onnx").write_bytes(b"x")
    assert read_class_names("bad", str(tmp_path)) is None
    _openvino(tmp_path / "c_openvino_model")                   # no names anywhere
    assert read_class_names("c", str(tmp_path)) is None


def test_cache_follows_file_changes(tmp_path):
    p = tmp_path / "mdl.onnx"
    p.write_bytes(_onnx_bytes({"names": "{0: 'a'}"}))
    assert read_class_names("mdl", str(tmp_path)) == {0: "a"}
    p.write_bytes(_onnx_bytes({"names": "{0: 'a', 1: 'b'}"}))
    os.utime(p, (1, 1))
    assert read_class_names("mdl", str(tmp_path)) == {0: "a", 1: "b"}
    # OpenVINO: replacing only metadata.yaml inside the folder
    _openvino(tmp_path / "ov_openvino_model", meta="names:\n  0: a\n")
    assert read_class_names("ov", str(tmp_path)) == {0: "a"}
    meta = tmp_path / "ov_openvino_model" / "metadata.yaml"
    meta.write_text("names:\n  0: b\n")
    os.utime(meta, (2e9, 2e9))
    assert read_class_names("ov", str(tmp_path)) == {0: "b"}


@pytest.mark.parametrize("name", ["yolo26n_openvino_model", "yolo26n.onnx"])
def test_real_model_matches_runtime(name, tmp_path):
    src = os.path.join(REAL_MODELS, name)
    if not os.path.exists(src):
        pytest.skip(f"{name} not exported (run scripts/prepare_models.py)")
    (shutil.copytree if os.path.isdir(src) else shutil.copy)(src, tmp_path / name)
    names = read_class_names(name, str(tmp_path))
    assert len(names) == 80 and names[0] == "person" and names[9] == "traffic light"
    if name.endswith(".onnx"):
        ort = pytest.importorskip("onnxruntime")
        s = ort.InferenceSession(str(tmp_path / name), providers=["CPUExecutionProvider"])
        assert onnx_custom_metadata(str(tmp_path / name)) == s.get_modelmeta().custom_metadata_map
    else:  # xml fallback gives the same names
        os.remove(tmp_path / name / "metadata.yaml")
        model_meta._cache.clear()
        assert read_class_names(name, str(tmp_path)) == names
