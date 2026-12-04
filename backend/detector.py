"""YOLO object detector.

This module ONLY runs inference.  It has no knowledge of streaming,
PLC, image saving, or UI drawing.  Input: numpy frame + ROI config.
Output: list of detection dicts.
"""

import logging
import os
import shutil
import sys
import time
from typing import Optional

# Disable Ultralytics automatic requirements and version checks in production
os.environ["YOLO_CHECK"] = "False"
os.environ["YOLO_VERBOSE"] = "False"

import cv2
import numpy as np

# Forcefully stop Ultralytics from checking/installing requirements in AppImage
import ultralytics.utils.checks
def dummy_check(*args, **kwargs): return True
ultralytics.utils.checks.check_requirements = dummy_check

from ultralytics import YOLO
from config import MODELS_DIR, BUNDLED_MODELS_DIR
from model_paths import is_official, model_kind, resolve_model

logger = logging.getLogger(__name__)

EXPORT_LOCK_STALE_S = 30 * 60   # a lock older than this is from a crashed export
EXPORT_WAIT_S = 30 * 60
COMPLETE_MARKER = ".export_complete"


def _short(e: Exception, limit: int = 160) -> str:
    msg = " ".join(str(e).split()) or type(e).__name__
    return msg if len(msg) <= limit else msg[: limit - 1] + "…"


def _marker_path(export_path: str) -> str:
    if os.path.isdir(export_path) or not os.path.splitext(export_path)[1]:
        return os.path.join(export_path, COMPLETE_MARKER)
    return export_path + COMPLETE_MARKER


def export_is_complete(export_path: str) -> bool:
    """True if a previous export finished (not interrupted half-way)."""
    if not os.path.exists(export_path):
        return False
    if os.path.exists(_marker_path(export_path)):
        return True
    # Exports made before markers existed: accept if the payload is there
    if os.path.isdir(export_path):
        files = os.listdir(export_path)
        has_xml = any(f.endswith(".xml") for f in files)
        has_bin = any(f.endswith(".bin") and os.path.getsize(os.path.join(export_path, f)) > 0 for f in files)
        return has_xml and has_bin
    return os.path.getsize(export_path) > 0


def _mark_complete(export_path: str) -> None:
    try:
        with open(_marker_path(export_path), "w") as f:
            f.write("ok\n")
    except OSError as e:
        logger.warning("Could not write export marker for %s: %s", export_path, e)


class _ExportLock:
    """Cross-process lock so only one camera process exports a model.

    Uses an exclusively-created lock file (works on Windows and POSIX).
    Other processes wait until the export finishes, then just load it.
    """

    def __init__(self, path: str):
        self.path = path
        self.fd = None

    def __enter__(self):
        deadline = time.time() + EXPORT_WAIT_S
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > EXPORT_LOCK_STALE_S:
                        logger.warning("Removing stale export lock %s", self.path)
                        os.remove(self.path)
                        continue
                except OSError:
                    continue
                if time.time() > deadline:
                    raise TimeoutError(f"Timed out waiting for export lock {self.path}")
                time.sleep(1.0)
            except OSError as e:
                # e.g. read-only folder: proceed without locking
                logger.warning("Export lock unavailable (%s); continuing without it", e)
                return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
            try:
                os.remove(self.path)
            except OSError:
                pass


class Detector:
    """Stateless-ish YOLO26 detector — call .detect() per frame."""

    def __init__(self, model_path: str = "yolo26n.pt", confidence: float = 0.5):
        self.confidence = max(0.1, min(1.0, confidence))
        self._model: YOLO | None = None
        # Short Turkish reason shown in the UI when the model failed to load
        self.error: str | None = None
        self._load_model(model_path)

    # ------------------------------------------------------------------
    # Model loading (OpenVINO → PyTorch fallback)
    # ------------------------------------------------------------------

    def _load_model(self, model_input: str) -> None:
        import torch
        device = "cuda" if torch.cuda.is_available() else "cpu"

        # 1. Resolve the setting ("n", "best", "best.pt", a folder, an
        #    absolute path) to a file: user models first, then bundled.
        model_path, exists = resolve_model(model_input, MODELS_DIR, BUNDLED_MODELS_DIR)
        kind = model_kind(model_path)
        if not exists and not is_official(model_path):
            self.error = f"Model dosyası bulunamadı: '{model_input}' ({MODELS_DIR} klasörüne koyun)"
            logger.error("Model file not found for '%s' (looked in %s)", model_input, MODELS_DIR)
            return

        # Already optimized (OpenVINO folder / ONNX / TensorRT): load as is
        if kind in ("openvino", "onnx", "engine"):
            try:
                self._model = YOLO(model_path, task="detect")
                logger.info("Loaded %s model: %s", kind, model_path)
            except Exception as e:
                self.error = f"Model yüklenemedi ({os.path.basename(model_path)}): {_short(e)}"
                logger.error("CRITICAL error loading model %s: %s", model_path, e)
            return
        if kind != "pt":
            self.error = f"Desteklenmeyen model biçimi: '{model_input}' (.pt, .onnx, .engine veya _openvino_model klasörü olmalı)"
            logger.error("Unsupported model format: %s", model_path)
            return
        model_pt = model_path

        model_base = os.path.splitext(model_pt)[0]
        model_engine = f"{model_base}.engine"
        model_ov = f"{model_base}_openvino_model"

        # 1. Try TensorRT (Engine) if CUDA is available
        if device == "cuda":
            try:
                if not export_is_complete(model_engine):
                    with _ExportLock(f"{model_base}.engine.lock"):
                        if not export_is_complete(model_engine):
                            logger.info("Converting %s → TensorRT (.engine) …", model_pt)
                            YOLO(model_pt).export(format="engine", half=True, device=0)
                            _mark_complete(model_engine)

                self._model = YOLO(model_engine, task="detect")
                logger.info("Loaded TensorRT engine: %s (Device: %s)", model_engine, device)
                return
            except Exception as e:
                logger.warning("TensorRT failed (%s), falling back...", e)

        # 2. Try OpenVINO (CPU optimization)
        try:
            # On frozen Linux (AppImage), the 'ir' (XML) frontend often fails to bundle properly.
            # However, the 'onnx' frontend is usually available and provides similar performance.
            use_onnx = getattr(sys, 'frozen', False) and sys.platform != "win32"
            
            if use_onnx:
                model_ov = f"{model_base}.onnx"
                export_format = "onnx"
            else:
                model_ov = f"{model_base}_openvino_model"
                export_format = "openvino"

            is_bundled = BUNDLED_MODELS_DIR and model_pt.startswith(BUNDLED_MODELS_DIR)
            if is_bundled and getattr(sys, 'frozen', False):
                # Read-only bundle: use what was shipped, never export
                if not os.path.exists(model_ov):
                    logger.warning("Optimized model not found and cannot export in production.")
                    raise FileNotFoundError(f"Missing bundled model: {model_ov}")
            elif not export_is_complete(model_ov):
                # Several camera processes may start at once with the same
                # model: export once under a lock, the others wait and reuse.
                with _ExportLock(f"{model_base}.{export_format}.lock"):
                    if not export_is_complete(model_ov):
                        if os.path.exists(model_ov):
                            logger.warning("Removing incomplete export %s", model_ov)
                            if os.path.isdir(model_ov):
                                shutil.rmtree(model_ov, ignore_errors=True)
                            else:
                                os.remove(model_ov)
                        logger.info("Converting %s → %s …", model_pt, export_format)
                        YOLO(model_pt).export(format=export_format, half=True)
                        _mark_complete(model_ov)

            self._model = YOLO(model_ov, task="detect")
            logger.info("Loaded OpenVINO-compatible model: %s (Format: %s)", model_ov, export_format)
        except Exception as e:
            logger.warning("OpenVINO/ONNX loading failed (%s), falling back to PyTorch", e)
            try:
                # 3. Final fallback to PyTorch (.pt)
                if not os.path.exists(model_pt):
                    self.error = f"Model dosyası bulunamadı: {model_pt}"
                    logger.error("FATAL: AI Model file not found at %s", model_pt)
                    return

                self._model = YOLO(model_pt)
                logger.warning(
                    "Running on PyTorch (slower) because the OpenVINO/ONNX conversion "
                    "failed. Convert manually: yolo export model=\"%s\" format=%s half=True",
                    model_pt, export_format)
                logger.info("Loaded PyTorch model: %s (Device: %s)", model_pt, device)
            except Exception as e2:
                self.error = f"Model yüklenemedi ({os.path.basename(model_pt)}): {_short(e2)}"
                logger.error("CRITICAL error loading model %s: %s", model_pt, e2)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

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
        if self._model is None:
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

        results = self._model(
            detection_frame, conf=self.confidence, verbose=False
        )

        detections: list[dict] = []
        for result in results:
            if result.boxes is None:
                continue
            for box in result.boxes:
                cls_id = int(box.cls[0])
                if cls_id not in detect_classes:
                    continue

                cx1, cy1, cx2, cy2 = (
                    box.xyxy[0].cpu().numpy().astype(int)
                )
                conf = float(box.conf[0])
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
                        "confidence": conf,
                        "in_roi": in_roi,
                        "class_id": cls_id,
                    }
                )

        return detections

    def is_ready(self) -> bool:
        """True if a model is loaded (detections are meaningful)."""
        return self._model is not None

    def set_confidence(self, confidence: float) -> None:
        self.confidence = max(0.1, min(1.0, confidence))

    def get_names(self) -> dict[int, str]:
        """Return class names map from the underlying YOLO model."""
        if self._model is not None:
            return self._model.names
        return {0: "Person"}
