"""Download and/or pre-export YOLO models so the app does not have to.

Official sizes are downloaded into data/models; custom .pt files are
exported next to the .pt file (they stay where they are):

    python scripts/prepare_models.py                 # yolo26n
    python scripts/prepare_models.py n s             # yolo26n + yolo26s
    python scripts/prepare_models.py path/to/best.pt # custom model
    python scripts/prepare_models.py best.pt --format onnx

Default format: OpenVINO on Windows / macOS (development), ONNX on Linux
(the AppImage loads ONNX, see backend/detector.py).  Run on the same OS as
the target machine.  Copy the .pt together with its *_openvino_model
folder (or .onnx) into the app's model folder and enter "best.pt" in the
camera's "Özel Model" field.
"""

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(ROOT, "data", "models")
sys.path[:0] = [ROOT, os.path.join(ROOT, "backend")]
SIZES = ("n", "s", "m", "l", "x")


def _target(pt: str, fmt: str) -> str:
    base = os.path.splitext(pt)[0]
    return base + "_openvino_model" if fmt == "openvino" else base + ".onnx"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("models", nargs="*", default=["n"],
                    help="sizes (n s m l x) and/or paths to custom .pt files")
    ap.add_argument("--format", choices=["openvino", "onnx"],
                    default="onnx" if sys.platform.startswith("linux") else "openvino")
    args = ap.parse_args(argv)

    from ultralytics import YOLO
    from detector import _mark_complete, export_is_complete

    failed = 0
    for item in args.models:
        if item in SIZES:
            os.makedirs(MODELS_DIR, exist_ok=True)
            pt = os.path.join(MODELS_DIR, f"yolo26{item}.pt")
            if not os.path.exists(pt):
                print(f"Downloading {os.path.basename(pt)} ...")
                cwd = os.getcwd()
                os.chdir(MODELS_DIR)  # ultralytics downloads into the working directory
                try:
                    YOLO(os.path.basename(pt))
                finally:
                    os.chdir(cwd)
        else:
            pt = os.path.abspath(item if item.lower().endswith(".pt") else item + ".pt")
            if not os.path.exists(pt):
                print(f"ERROR: {pt} not found")
                failed += 1
                continue

        target = _target(pt, args.format)
        if export_is_complete(target):
            print(f"{target}: already exported")
            continue
        print(f"Exporting {pt} -> {args.format} ...")
        try:
            YOLO(pt).export(format=args.format, half=True)
        except Exception as e:
            print(f"ERROR: export of {pt} failed: {e}")
            failed += 1
            continue
        _mark_complete(target)
        print(f"{target}: done")

    if not failed:
        print("\nAll models ready.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
