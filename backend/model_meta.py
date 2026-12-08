"""Model metadata (class names, input size) without loading the model.

The detector uses the parsers here after loading a model; the UI uses
:func:`read_class_names` to list a model's classes in the camera and alarm
rule forms.  No openvino / onnxruntime import: reading the names of an
OpenVINO export or an ONNX file takes milliseconds.
"""

import ast
import logging
import mmap
import os
import xml.etree.ElementTree as ET

from model_paths import model_candidates, model_kind

logger = logging.getLogger(__name__)


def _scalar(text: str):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        inner = text[1:-1]
        return inner.replace("''", "'") if text[0] == "'" else inner
    return text


def parse_metadata_yaml(text: str) -> dict:
    """Read 'names', 'imgsz' and 'end2end' from an Ultralytics metadata.yaml.

    A tiny reader for the flat layout Ultralytics writes, so PyYAML is not
    needed at runtime.
    """
    meta: dict = {}
    section = None
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indented = raw[0] in " \t-"
        line = raw.strip()
        if not indented:
            key, _, value = line.partition(":")
            section = key.strip()
            value = value.strip()
            if section == "end2end":
                meta["end2end"] = value.lower() == "true"
            elif section == "imgsz" and value.startswith("["):
                meta["imgsz"] = [int(v) for v in value.strip("[]").split(",") if v.strip()]
            elif section == "names" and value.startswith("{"):
                meta["names"] = {int(k): str(v) for k, v in ast.literal_eval(value).items()}
            continue
        if section == "names":
            key, _, value = line.partition(":")
            if key.strip().isdigit():
                meta.setdefault("names", {})[int(key)] = str(_scalar(value))
        elif section == "imgsz" and line.startswith("-"):
            meta.setdefault("imgsz", []).append(int(line[1:].strip()))
    return meta


def onnx_metadata(custom: dict) -> dict:
    """Ultralytics metadata from an ONNX model's custom metadata map."""
    meta: dict = {}
    try:
        if "names" in custom:
            meta["names"] = {int(k): str(v) for k, v in ast.literal_eval(custom["names"]).items()}
        if "imgsz" in custom:
            meta["imgsz"] = [int(v) for v in ast.literal_eval(custom["imgsz"])]
        if "end2end" in custom:
            meta["end2end"] = str(custom["end2end"]).lower() == "true"
    except (ValueError, SyntaxError) as e:
        logger.warning("Could not read ONNX metadata: %s", e)
    return meta


# ----------------------------------------------------------------------
# Reading names straight from the files
# ----------------------------------------------------------------------

def _varint(buf, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7


def _proto_fields(buf, start: int, end: int):
    """Yield (field number, wire type, value) of one protobuf message.

    Length-delimited values are returned as (offset, length) so a large
    field (the ONNX graph) is skipped without being copied.
    """
    pos = start
    while pos < end:
        key, pos = _varint(buf, pos)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 1:
            value, pos = None, pos + 8
        elif wire == 2:
            length, pos = _varint(buf, pos)
            value, pos = (pos, length), pos + length
        elif wire == 5:
            value, pos = None, pos + 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        yield field, wire, value


def onnx_custom_metadata(path: str) -> dict[str, str]:
    """ModelProto.metadata_props (field 14) of an ONNX file, without onnx/onnxruntime."""
    props: dict[str, str] = {}
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        for field, wire, value in _proto_fields(buf, 0, len(buf)):
            if field != 14 or wire != 2:
                continue
            off, length = value
            entry = {}
            for f2, w2, v2 in _proto_fields(buf, off, off + length):
                if f2 in (1, 2) and w2 == 2:
                    entry[f2] = bytes(buf[v2[0]:v2[0] + v2[1]]).decode("utf-8", "replace")
            if 1 in entry:
                props[entry[1]] = entry.get(2, "")
    return props


def _openvino_names(path: str) -> dict[int, str] | None:
    folder = os.path.dirname(path) if path.lower().endswith(".xml") else path
    meta_file = os.path.join(folder, "metadata.yaml")
    if os.path.isfile(meta_file):
        with open(meta_file, encoding="utf-8") as f:
            names = parse_metadata_yaml(f.read()).get("names")
        if names:
            return names
    # Labels in the IR's rt_info (spaces became underscores)
    xml = path if path.lower().endswith(".xml") else next(
        (os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.endswith(".xml")), None)
    if xml is None:
        return None
    for _, elem in ET.iterparse(xml, events=("end",)):
        if elem.tag == "labels" and elem.get("value"):
            return {i: n.replace("_", " ") for i, n in enumerate(elem.get("value").split())}
        if elem.tag == "layers":
            elem.clear()  # don't keep the whole graph in memory
    return None


_cache: dict[tuple, dict[int, str] | None] = {}


def _stamp(path: str) -> float:
    """Newest mtime of the model (for a folder: of any file in it, e.g. a
    replaced metadata.yaml), so the cache follows edits."""
    if not os.path.isdir(path):
        return os.path.getmtime(path)
    return max([os.path.getmtime(path)] + [
        os.path.getmtime(os.path.join(path, f)) for f in os.listdir(path)])


def read_class_names(model_input: str, models_dir: str, bundled_dir: str | None = None) -> dict[int, str] | None:
    """Class id -> name of the model a camera setting resolves to.

    *model_input* is what the camera stores ("n", "best", a full path...).
    Returns None if the model is missing or its names cannot be read; the
    UI then falls back to entering class IDs by hand.
    """
    for path in model_candidates(model_input, models_dir, bundled_dir):
        try:
            key = (path, _stamp(path))
        except OSError:
            continue
        if key not in _cache:
            try:
                if model_kind(path) == "onnx":
                    names = onnx_metadata(onnx_custom_metadata(path)).get("names")
                else:
                    names = _openvino_names(path)
            except Exception as e:  # corrupt / truncated file
                logger.warning("Could not read class names from %s: %s", path, e)
                names = None
            _cache[key] = names or None
        if _cache[key]:
            return _cache[key]
    return None
