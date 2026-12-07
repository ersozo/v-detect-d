"""Convert YOLO .pt models to the formats the app loads (OpenVINO / ONNX).

The app itself has no PyTorch, so every model must be converted here, on a
development machine with the dev requirements installed
(``pip install -r requirements-dev.txt``).  Official sizes are downloaded
into data/models; custom .pt files are exported next to the .pt file:

    python scripts/prepare_models.py                 # yolo26n
    python scripts/prepare_models.py n s             # yolo26n + yolo26s
    python scripts/prepare_models.py path/to/best.pt # custom model
    python scripts/prepare_models.py best.pt --format both

Default format: OpenVINO on Windows, ONNX on Linux / macOS (what the frozen
app prefers there, see backend/model_paths.py).  Copy the resulting
``best_openvino_model`` folder (or ``best.onnx``) into the app's model
folder and enter "best" in the camera's "Özel Model" field; the .pt file is
not needed on the target machine.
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


def _mark_complete(target: str) -> None:
    marker = os.path.join(target, ".export_complete") if os.path.isdir(target) else target + ".export_complete"
    with open(marker, "w") as f:
        f.write("ok\n")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("models", nargs="*", default=["n"],
                    help="sizes (n s m l x) and/or paths to custom .pt files")
    ap.add_argument("--format", choices=["openvino", "onnx", "both"],
                    default="openvino" if sys.platform == "win32" else "onnx")
    args = ap.parse_args(argv)

    try:
        from ultralytics import YOLO
    except ImportError:
        print("ERROR: ultralytics is not installed. Run: pip install -r requirements-dev.txt")
        return 1
    from model_paths import is_usable

    formats = ["openvino", "onnx"] if args.format == "both" else [args.format]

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

        for fmt in formats:
            target = _target(pt, fmt)
            if is_usable(target):
                print(f"{target}: already exported")
                continue
            print(f"Exporting {pt} -> {fmt} ...")
            try:
                YOLO(pt).export(format=fmt, half=True)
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
