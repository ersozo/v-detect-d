"""YOLO object detector (OpenVINO / ONNX Runtime, no torch).

This module ONLY runs inference.  It has no knowledge of streaming,
PLC, image saving, or UI drawing.  Input: numpy frame + ROI config.
Output: list of detection dicts.

Models are Ultralytics exports (``*_openvino_model`` folder or ``.onnx``,
made with ``scripts/prepare_models.py``).  Pre- and post-processing mirror
Ultralytics' predictor: centred letterbox (pad 114), RGB 0..1 NCHW input,
class-aware NMS for raw ``[1, 4+nc, N]`` outputs, or ``[1, N, 6]`` for
end-to-end (NMS-free) exports.
"""

import ast
import logging
import os
import sys
from typing import Callable, Optional

import cv2
import numpy as np

from config import MODELS_DIR, BUNDLED_MODELS_DIR
from model_paths import missing_model_message, model_candidates, model_kind

logger = logging.getLogger(__name__)

IOU_THRESHOLD = 0.5     # Ultralytics predict default
MAX_DET = 300
MAX_NMS = 30000
MAX_WH = 7680           # per-class box offset for class-aware NMS
PAD_VALUE = 114


def _short(e: Exception, limit: int = 160) -> str:
    msg = " ".join(str(e).split()) or type(e).__name__
    return msg if len(msg) <= limit else msg[: limit - 1] + "…"


# ----------------------------------------------------------------------
# Metadata (class names, input size)
# ----------------------------------------------------------------------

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


def _onnx_metadata(custom: dict) -> dict:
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
# Backends: each returns (run(nchw_float32) -> output array, input hw, metadata)
# ----------------------------------------------------------------------

def _static_hw(shape) -> tuple[int, int] | None:
    try:
        h, w = int(shape[2]), int(shape[3])
        return (h, w) if h > 0 and w > 0 else None
    except (TypeError, ValueError, IndexError):
        return None


def _open_openvino(path: str):
    import openvino as ov

    folder = os.path.dirname(path) if path.lower().endswith(".xml") else path
    xml = path if path.lower().endswith(".xml") else next(
        os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.endswith(".xml"))

    core = ov.Core()
    if sys.platform == "win32":
        # Same workarounds as Ultralytics: reduced-precision CPU kernels and
        # AMX INT8 kernels can fault on some Windows machines / VMs.
        core.set_property("CPU", {"INFERENCE_PRECISION_HINT": ov.Type.f32})
        os.environ.setdefault("ONEDNN_MAX_CPU_ISA", "AVX512_CORE_FP16")
    model = core.read_model(model=xml, weights=os.path.splitext(xml)[0] + ".bin")
    compiled = core.compile_model(model, "CPU", {"PERFORMANCE_HINT": "LATENCY"})
    request = compiled.create_infer_request()
    output = compiled.output(0)

    meta = {}
    meta_file = os.path.join(folder, "metadata.yaml")
    if os.path.isfile(meta_file):
        with open(meta_file, encoding="utf-8") as f:
            meta = parse_metadata_yaml(f.read())
    if "names" not in meta:
        try:  # labels in the IR itself (spaces became underscores)
            labels = model.get_rt_info(["model_info", "labels"]).astype(str).split()
            meta["names"] = {i: n.replace("_", " ") for i, n in enumerate(labels)}
        except Exception:
            pass

    def run(x: np.ndarray) -> np.ndarray:
        return request.infer([x])[output]

    shape = model.input().get_partial_shape()
    hw = _static_hw([d.get_length() if d.is_static else -1 for d in shape])
    return run, hw, meta


def _open_onnx(path: str):
    import onnxruntime as ort

    session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    inp = session.get_inputs()[0]
    half = inp.type == "tensor(float16)"
    meta = _onnx_metadata(session.get_modelmeta().custom_metadata_map)

    def run(x: np.ndarray) -> np.ndarray:
        return session.run(None, {inp.name: x.astype(np.float16) if half else x})[0]

    return run, _static_hw(inp.shape), meta


_BACKENDS: dict[str, Callable] = {"openvino": _open_openvino, "onnx": _open_onnx}


# ----------------------------------------------------------------------
# Pre / post-processing (pure numpy, unit-tested)
# ----------------------------------------------------------------------

def letterbox(img: np.ndarray, new_hw: tuple[int, int]):
    """Resize keeping aspect ratio and pad to *new_hw* (centred).

    Returns (padded image, (gain_x, gain_y), (pad_x, pad_y)).
    """
    h, w = img.shape[:2]
    r = min(new_hw[0] / h, new_hw[1] / w)
    new_w, new_h = max(round(w * r), 1), max(round(h * r), 1)
    dw, dh = (new_hw[1] - new_w) / 2, (new_hw[0] - new_h) / 2
    if (w, h) != (new_w, new_h):
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    top, bottom = round(dh - 0.1), round(dh + 0.1)
    left, right = round(dw - 0.1), round(dw + 0.1)
    img = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT,
                             value=(PAD_VALUE,) * 3)
    return img, (new_w / w, new_h / h), (left, top)


def to_input(img: np.ndarray) -> np.ndarray:
    """BGR uint8 HWC -> RGB float32 1x3xHxW in 0..1."""
    x = img[..., ::-1].transpose(2, 0, 1)[None]
    return np.ascontiguousarray(x, dtype=np.float32) / 255.0


def nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> np.ndarray:
    """Greedy NMS on xyxy boxes; returns kept indices, highest score first."""
    order = scores.argsort()[::-1]
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1).clip(0) * (y2 - y1).clip(0)
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        rest = order[1:]
        iw = (np.minimum(x2[i], x2[rest]) - np.maximum(x1[i], x1[rest])).clip(0)
        ih = (np.minimum(y2[i], y2[rest]) - np.maximum(y1[i], y1[rest])).clip(0)
        inter = iw * ih
        iou = inter / (areas[i] + areas[rest] - inter + 1e-7)
        order = rest[iou <= iou_threshold]
    return np.asarray(keep, dtype=int)


def postprocess(pred: np.ndarray, conf: float, iou: float = IOU_THRESHOLD,
                end2end: bool | None = None) -> np.ndarray:
    """Model output -> (K, 6) [x1, y1, x2, y2, conf, cls] in letterbox pixels.

    Raw exports give [1, 4+nc, N] (cx, cy, w, h, class scores); end-to-end
    exports give [1, N, 6] (x1, y1, x2, y2, conf, cls).  *end2end* comes from
    the model metadata; when unknown it is guessed from the shape.
    """
    pred = np.asarray(pred, dtype=np.float32)
    if pred.ndim == 3:
        pred = pred[0]
    if pred.ndim != 2:
        raise ValueError(f"Unexpected model output shape {pred.shape}")

    if end2end is None:
        end2end = pred.shape[1] == 6 and pred.shape[0] != 6
    if end2end:   # already NMS'd
        out = pred[pred[:, 4] > conf]
        return out[np.argsort(-out[:, 4])][:MAX_DET]

    x = pred.T   # [4+nc, N] -> [N, 4+nc]
    cls_scores = x[:, 4:]
    cls = cls_scores.argmax(1)
    score = cls_scores[np.arange(len(x)), cls]
    keep = score > conf
    x, cls, score = x[keep], cls[keep], score[keep]
    if not len(x):
        return np.zeros((0, 6), dtype=np.float32)
    if len(x) > MAX_NMS:
        top = np.argsort(-score)[:MAX_NMS]
        x, cls, score = x[top], cls[top], score[top]

    cx, cy, w, h = x[:, 0], x[:, 1], x[:, 2], x[:, 3]
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
    i = nms(boxes + (cls * MAX_WH)[:, None], score, iou)[:MAX_DET]
    return np.concatenate([boxes[i], score[i, None], cls[i, None].astype(np.float32)], axis=1)


def scale_back(dets: np.ndarray, gain, pad, orig_hw) -> np.ndarray:
    """Letterbox pixels -> original image pixels (clipped)."""
    out = dets.copy()
    out[:, [0, 2]] = ((out[:, [0, 2]] - pad[0]) / gain[0]).clip(0, orig_hw[1])
    out[:, [1, 3]] = ((out[:, [1, 3]] - pad[1]) / gain[1]).clip(0, orig_hw[0])
    return out


# ----------------------------------------------------------------------
# Detector
# ----------------------------------------------------------------------

class Detector:
    """Stateless-ish YOLO detector — call .detect() per frame."""

    def __init__(self, model_path: str = "n", confidence: float = 0.5):
        self.confidence = max(0.1, min(1.0, confidence))
        self._run: Callable[[np.ndarray], np.ndarray] | None = None
        self._input_hw: tuple[int, int] = (640, 640)
        self._names: dict[int, str] = {}
        self._end2end: bool | None = None
        # Short Turkish reason shown in the UI when the model failed to load
        self.error: str | None = None
        self.model_file: str | None = None
        self._load_model(model_path)

    def _load_model(self, model_input: str) -> None:
        candidates = model_candidates(model_input, MODELS_DIR, BUNDLED_MODELS_DIR)
        if not candidates:
            self.error = missing_model_message(model_input, MODELS_DIR, BUNDLED_MODELS_DIR)
            logger.error("No usable model for '%s' (looked in %s, %s)",
                         model_input, MODELS_DIR, BUNDLED_MODELS_DIR)
            return

        last_error = None
        for path in candidates:
            kind = model_kind(path)
            try:
                run, hw, meta = _BACKENDS[kind](path)
            except Exception as e:
                last_error = (path, e)
                logger.warning("Loading %s model %s failed: %s", kind, path, e)
                continue
            self._run = run
            meta_hw = tuple(meta.get("imgsz") or ())
            self._input_hw = hw or (meta_hw if len(meta_hw) == 2 else (640, 640))
            self._names = meta.get("names") or {}
            self._end2end = meta.get("end2end")
            self.model_file = path
            self.error = None
            logger.info("Loaded %s model: %s (input %sx%s, %d classes)", kind, path,
                        self._input_hw[1], self._input_hw[0], len(self._names))
            return

        path, e = last_error
        self.error = f"Model yüklenemedi ({os.path.basename(path.rstrip('/'))}): {_short(e)}"
        logger.error("CRITICAL error loading model %s: %s", path, e)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def predict(self, frame: np.ndarray) -> np.ndarray:
        """(K, 6) [x1, y1, x2, y2, conf, cls] in *frame* pixels."""
        img, gain, pad = letterbox(frame, self._input_hw)
        dets = postprocess(self._run(to_input(img)), self.confidence, end2end=self._end2end)
        return scale_back(dets, gain, pad, frame.shape[:2])

    def detect(
        self,
        frame: np.ndarray,
        roi_polygon: Optional[np.ndarray] = None,
        roi_bbox: Optional[dict] = None,
        detect_classes: list[int] = [0],
    ) -> list[dict]:
        """Run detection on *frame*.

        Returns a list of dicts, each with keys:
            x1, y1, x2, y2, confidence, in_roi, class_id
        """
        if self._run is None:
            return []

        detection_frame = frame
        offset_x, offset_y = 0, 0

        if roi_bbox is not None:
            h, w = frame.shape[:2]
            pad = 10
            x1 = max(0, int(roi_bbox["x"] - pad))
            y1 = max(0, int(roi_bbox["y"] - pad))
            x2 = min(w, int(roi_bbox["x2"] + pad))
            y2 = min(h, int(roi_bbox["y2"] + pad))
            detection_frame = frame[y1:y2, x1:x2]
            offset_x, offset_y = x1, y1

        if detection_frame.size == 0:
            return []

        detections: list[dict] = []
        for cx1, cy1, cx2, cy2, conf, cls in self.predict(detection_frame):
            cls_id = int(cls)
            if cls_id not in detect_classes:
                continue
            bx1 = int(cx1) + offset_x
            by1 = int(cy1) + offset_y
            bx2 = int(cx2) + offset_x
            by2 = int(cy2) + offset_y

            center_x = (bx1 + bx2) // 2
            center_y = (by1 + by2) // 2

            in_roi = True
            if roi_polygon is not None:
                in_roi = (
                    cv2.pointPolygonTest(
                        roi_polygon,
                        (float(center_x), float(center_y)),
                        False,
                    )
                    >= 0
                )

            detections.append(
                {
                    "x1": bx1,
                    "y1": by1,
                    "x2": bx2,
                    "y2": by2,
                    "confidence": float(conf),
                    "in_roi": in_roi,
                    "class_id": cls_id,
                }
            )

        return detections

    def is_ready(self) -> bool:
        """True if a model is loaded (detections are meaningful)."""
        return self._run is not None

    def set_confidence(self, confidence: float) -> None:
        self.confidence = max(0.1, min(1.0, confidence))

    def get_names(self) -> dict[int, str]:
        """Return the model's class-id -> name map."""
        if self._run is not None and self._names:
            return self._names
        return {0: "Person"}
