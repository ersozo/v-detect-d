"""Resolve a camera's model setting to an optimized model on disk.

Kept free of heavy imports (no openvino/onnxruntime) so the UI can use it to
check the "Özel Model" field before saving.

Only exported models are loaded: an OpenVINO folder (``best_openvino_model``)
or an ONNX file (``best.onnx``).  PyTorch ``.pt`` files cannot be loaded
without torch; a ``.pt`` setting (older configs) is mapped to the exports
next to it, so ``best.pt`` keeps working when ``best_openvino_model`` exists.
"""

import os
import sys

SIZES = ("n", "s", "m", "l", "x")
_SUFFIX_KIND = (("_openvino_model", "openvino"), (".onnx", "onnx"), (".pt", "pt"))

# Frozen Linux/macOS builds historically loaded ONNX (the OpenVINO IR frontend
# was not always bundled), so prefer it there when both exports exist.
PREFER_ONNX = bool(getattr(sys, "frozen", False)) and sys.platform != "win32"
_EXPORT_SUFFIXES = (".onnx", "_openvino_model") if PREFER_ONNX else ("_openvino_model", ".onnx")

CONVERT_HINT = "python scripts/prepare_models.py {pt}"


def model_kind(path: str) -> str | None:
    """'openvino', 'onnx', 'pt' or None (unknown) from the name."""
    p = path.rstrip("/\\").lower()
    for suffix, kind in _SUFFIX_KIND:
        if p.endswith(suffix):
            return kind
    return None


def is_usable(path: str) -> bool:
    """True if *path* is a complete export (an interrupted one is skipped)."""
    kind = model_kind(path)
    if kind == "onnx":
        return os.path.isfile(path) and os.path.getsize(path) > 0
    if kind == "openvino":
        if os.path.isfile(path) and path.lower().endswith(".xml"):
            path = os.path.dirname(path)
        if not os.path.isdir(path):
            return False
        files = os.listdir(path)
        return any(f.endswith(".xml") for f in files) and any(
            f.endswith(".bin") and os.path.getsize(os.path.join(path, f)) > 0 for f in files
        )
    return False


def _clean(model_input: str) -> str:
    name = (model_input or "").strip().strip('"').strip("'")
    return f"yolo26{name}" if name in SIZES else name


def _base(name: str) -> str | None:
    """'best', 'best.pt', 'dir/best' -> base without extension; None if it names an export."""
    kind = model_kind(name)
    if kind == "pt":
        return name[:-3]
    return name if kind is None else None


def _locations(name: str, models_dir: str, bundled_dir: str | None) -> list[str]:
    if os.path.isabs(name):
        return [name]
    locs = [os.path.join(models_dir, name)]
    if bundled_dir:
        locs.append(os.path.join(bundled_dir, name))
    return locs


def model_candidates(model_input: str, models_dir: str, bundled_dir: str | None = None) -> list[str]:
    """Usable exports for a setting, in load order (user folder before bundled).

    * "n".."x"                       -> yolo26<size>_openvino_model / .onnx
    * "best", "best.pt"              -> best_openvino_model / best.onnx
    * "best.onnx", "best_openvino_model" -> exactly that
    """
    name = _clean(model_input)
    if not name:
        return []
    base = _base(name)
    names = [base + s for s in _EXPORT_SUFFIXES] if base is not None else [name]
    found = []
    for n in names:
        for loc in _locations(n, models_dir, bundled_dir):
            if loc not in found and is_usable(loc):
                found.append(loc)
    return found


def resolve_model(model_input: str, models_dir: str, bundled_dir: str | None = None) -> tuple[str, bool]:
    """Return (path, exists): the first usable export, or the expected path under *models_dir*."""
    found = model_candidates(model_input, models_dir, bundled_dir)
    if found:
        return found[0], True
    name = _clean(model_input)
    base = _base(name)
    expected = base + _EXPORT_SUFFIXES[0] if base is not None else name
    return _locations(expected, models_dir, bundled_dir)[0], False


def orphan_pt(model_input: str, models_dir: str, bundled_dir: str | None = None) -> str | None:
    """Path of a .pt file for this setting when no export of it exists (needs converting)."""
    name = _clean(model_input)
    base = _base(name)
    if base is None or model_candidates(model_input, models_dir, bundled_dir):
        return None
    for loc in _locations(base + ".pt", models_dir, bundled_dir):
        if os.path.isfile(loc):
            return loc
    return None


def missing_model_message(model_input: str, models_dir: str, bundled_dir: str | None = None) -> str:
    """Short Turkish explanation for the UI when no usable export was found."""
    pt = orphan_pt(model_input, models_dir, bundled_dir)
    if pt:
        return (
            f"'{os.path.basename(pt)}' bir PyTorch modeli ve doğrudan yüklenemiyor. "
            f"Geliştirme bilgisayarında '{CONVERT_HINT.format(pt=os.path.basename(pt))}' ile "
            f"dönüştürüp oluşan _openvino_model klasörünü (veya .onnx dosyasını) "
            f"model klasörüne kopyalayın: {models_dir}"
        )
    return (
        f"Model bulunamadı: '{model_input}'. _openvino_model klasörünü veya .onnx dosyasını "
        f"model klasörüne koyun ya da tam yolunu yazın: {models_dir}"
    )
