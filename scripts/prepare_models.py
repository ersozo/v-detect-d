"""Download and pre-export YOLO models into data/models before packaging.

The packaged app cannot export models inside its read-only bundle, and the
target machine may have no internet access.  Run this on the build machine
(same OS as the target) before `scripts/build.py` / `build_appimage.sh`:

    python scripts/prepare_models.py            # yolo26n
    python scripts/prepare_models.py n s        # yolo26n + yolo26s

Windows bundles use the OpenVINO format, Linux bundles ONNX (see
backend/detector.py).
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(ROOT, "data", "models")
sys.path[:0] = [ROOT, os.path.join(ROOT, "backend")]


def main(sizes: list[str]) -> int:
    os.makedirs(MODELS_DIR, exist_ok=True)
    os.chdir(MODELS_DIR)  # ultralytics downloads into the working directory

    from ultralytics import YOLO
    from detector import _mark_complete, export_is_complete

    fmt = "openvino" if sys.platform == "win32" else "onnx"
    for size in sizes:
        pt = os.path.join(MODELS_DIR, f"yolo26{size}.pt")
        if not os.path.exists(pt):
            print(f"Downloading {os.path.basename(pt)} ...")
            YOLO(os.path.basename(pt))  # downloads into MODELS_DIR
        target = pt[:-3] + ("_openvino_model" if fmt == "openvino" else ".onnx")
        if export_is_complete(target):
            print(f"{os.path.basename(target)}: already exported")
            continue
        print(f"Exporting {os.path.basename(pt)} -> {fmt} ...")
        YOLO(pt).export(format=fmt, half=True)
        _mark_complete(target)
        print(f"{os.path.basename(target)}: done")
    print(f"\nModels ready in {MODELS_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["n"]))
