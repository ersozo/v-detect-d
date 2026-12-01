"""Turn pydantic validation errors into short Turkish messages for dialogs."""

from pydantic import ValidationError

FIELD_LABELS = {
    "name": "Adı",
    "ip": "IP Adresi",
    "port": "Port",
    "confidence": "Güven",
    "rack": "Rack",
    "slot": "Slot",
    "db_number": "DB Numarası",
    "lifebit_byte": "Lifebit Byte",
    "lifebit_bit": "Lifebit Bit",
    "detection_byte": "Tetik (Detection) Byte",
    "detection_bit": "Tetik (Detection) Bit",
    "fault_byte": "Kamera Arızası Byte",
    "fault_bit": "Kamera Arızası Bit",
    "byte_idx": "Byte",
    "bit_idx": "Bit",
    "fault_byte_idx": "Arıza Byte",
    "fault_bit_idx": "Arıza Bit",
}

_MSG = {
    "greater_than_equal": "en az {ge} olmalı",
    "less_than_equal": "en fazla {le} olmalı",
    "int_parsing": "tam sayı olmalı",
    "missing": "boş olamaz",
}


def format_validation_error(exc: Exception) -> str:
    if not isinstance(exc, ValidationError):
        return str(exc)
    lines = []
    for err in exc.errors():
        loc = [p for p in err.get("loc", ()) if isinstance(p, str)]
        field = FIELD_LABELS.get(loc[-1], loc[-1]) if loc else "Değer"
        template = _MSG.get(err.get("type"))
        if template:
            msg = template.format(**(err.get("ctx") or {}))
        else:
            msg = str(err.get("msg", "")).removeprefix("Value error, ")
        lines.append(f"{field}: {msg}")
    return "\n".join(lines)
