"""Zone colours: palette, legacy migration and BGR conversion.

A zone's colour is purely visual (editor, video overlay, snapshots); alarm
logic never looks at it.  Kept dependency-free so both the UI and the
camera subprocess can import it.
"""

import re

# (hex, Turkish label) — order is the order shown in the zone editor.
# Blue is left out on purpose: the editor draws the in-progress polygon in blue.
ZONE_PALETTE = [
    ("#10B981", "Yeşil"),
    ("#EF4444", "Kırmızı"),
    ("#EAB308", "Sarı"),
    ("#F97316", "Turuncu"),
    ("#A855F7", "Mor"),
    ("#EC4899", "Pembe"),
    ("#06B6D4", "Turkuaz"),
    ("#84CC16", "Açık Yeşil"),
]

DEFAULT_ZONE_COLOR = ZONE_PALETTE[0][0]

# Zones saved before colours existed carried a "severity" that only picked
# green or red.  Includes the old Turkish keys the overlay used to accept.
_LEGACY_SEVERITY_COLORS = {
    "warning": "#10B981", "uyarı": "#10B981",
    "danger": "#EF4444", "alarm": "#EF4444",
}

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def zone_color(zone: dict) -> str:
    """The zone's colour as ``#RRGGBB`` (legacy severity mapped, else default)."""
    c = zone.get("color")
    if isinstance(c, str) and _HEX_RE.match(c):
        return c.upper()
    return _LEGACY_SEVERITY_COLORS.get(zone.get("severity"), DEFAULT_ZONE_COLOR)


def migrate_zone_color(zone: dict) -> None:
    """In place: set ``color`` and drop the obsolete ``severity`` key."""
    zone["color"] = zone_color(zone)
    zone.pop("severity", None)


def hex_to_bgr(hex_color: str) -> tuple[int, int, int]:
    """``#RRGGBB`` -> OpenCV BGR tuple."""
    h = hex_color.lstrip("#")
    return int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)


def next_free_color(zones: list[dict]) -> str:
    """First palette colour no zone uses yet (cycles when all are taken)."""
    used = {zone_color(z) for z in zones}
    for hex_color, _ in ZONE_PALETTE:
        if hex_color not in used:
            return hex_color
    return ZONE_PALETTE[len(zones) % len(ZONE_PALETTE)][0]
