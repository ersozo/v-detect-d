"""Convert YOLO .pt models to the formats the app loads (OpenVINO / ONNX).

The app itself has no PyTorch, so every model must be converted here, on a
development machine with the dev requirements installed
(``pip install -r requirements-dev.txt``).  Official sizes are downloaded
into data/models; custom .pt files are exported next to the .pt file:

    python scripts/prepare_models.py                 # yolo26n + every .pt in data/models
    python scripts/prepare_models.py n s             # only yolo26n + yolo26s
    python scripts/prepare_models.py path/to/best.pt # custom model
    python scripts/prepare_models.py best.pt --format both

Default format: OpenVINO on Windows, ONNX on Linux / macOS (what the frozen
app prefers there, see backend/model_paths.py).  Copy the resulting
``best_openvino_model`` folder (or ``best.onnx``) into the app's model
folder and enter "best" in the camera's "Özel Model" field; the .pt file is
not needed on the target machine.

Every export in data/models is bundled into the installer / AppImage, so
delete the exports you do not want to ship before building (the list is
printed at the end).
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


def default_models(models_dir: str = MODELS_DIR) -> list[str]:
    """No arguments: yolo26n plus every .pt in *models_dir* (official ones by size)."""
    items = ["n"]
    names = sorted(os.listdir(models_dir)) if os.path.isdir(models_dir) else []
    for f in names:
        if not f.lower().endswith(".pt"):
            continue
        stem = f[:-3]
        size = stem[len("yolo26"):] if stem.startswith("yolo26") else None
        item = size if size in SIZES else os.path.join(models_dir, f)
        if item not in items:
            items.append(item)
    return items


def bundled_exports(models_dir: str = MODELS_DIR) -> list[str]:
    """The exports vdetect.spec bundles (same filter)."""
    if not os.path.isdir(models_dir):
        return []
    return sorted(f for f in os.listdir(models_dir) if f.endswith(("_openvino_model", ".onnx")))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("models", nargs="*",
                    help="sizes (n s m l x) and/or paths to custom .pt files "
                         "(default: yolo26n + every .pt in data/models)")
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
    models = args.models or default_models()

    failed = 0
    for item in models:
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
    exports = bundled_exports()
    if exports:
        print("\nBundled into the installer / AppImage (delete what you do not want to ship):")
        for f in exports:
            print(f"  data/models/{f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
