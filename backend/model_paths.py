"""Resolve a camera's model setting to a file/folder on disk.

Kept free of heavy imports (no ultralytics/torch) so the UI can use it to
check the "Özel Model" field before saving.
"""

import os

SIZES = ("n", "s", "m", "l", "x")
# Optimized formats Ultralytics loads directly (no export needed)
_SUFFIX_KIND = (("_openvino_model", "openvino"), (".onnx", "onnx"), (".engine", "engine"), (".pt", "pt"))
# Tried, in order, when the user typed a name without an extension
_NO_EXT_CANDIDATES = (".pt", "_openvino_model", ".onnx", ".engine")


def model_kind(path: str) -> str | None:
    """'pt', 'openvino', 'onnx', 'engine' or None (unknown) from the name."""
    p = path.rstrip("/\\").lower()
    for suffix, kind in _SUFFIX_KIND:
        if p.endswith(suffix):
            return kind
    return None


def is_official(name: str) -> bool:
    """yolo26n.pt … yolo26x.pt: Ultralytics downloads these if missing."""
    return os.path.basename(name) in {f"yolo26{s}.pt" for s in SIZES}


def _locations(name: str, models_dir: str, bundled_dir: str | None) -> list[str]:
    if os.path.isabs(name):
        return [name]
    locs = [os.path.join(models_dir, name)]
    if bundled_dir:
        locs.append(os.path.join(bundled_dir, name))
    return locs


def resolve_model(model_input: str, models_dir: str, bundled_dir: str | None = None) -> tuple[str, bool]:
    """Return (path, exists) for a model setting.

    * "n".."x"             -> yolo26<size>.pt
    * "best" (no ext)      -> best.pt, best_openvino_model, best.onnx, best.engine
    * relative names are looked up in *models_dir*, then *bundled_dir*.
    If nothing exists, the first candidate under *models_dir* is returned.
    """
    name = (model_input or "").strip().strip('"').strip("'")
    if name in SIZES:
        name = f"yolo26{name}.pt"
    names = [name]
    if model_kind(name) is None:
        names = [name + ext for ext in _NO_EXT_CANDIDATES] + [name]
    for n in names:
        for loc in _locations(n, models_dir, bundled_dir):
            if os.path.exists(loc):
                return loc, True
    return _locations(names[0], models_dir, bundled_dir)[0], False
