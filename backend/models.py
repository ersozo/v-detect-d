"""Pydantic models for the Safety Detection System."""

import urllib.parse
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class DataCollectionConfig(BaseModel):
    """Configuration for collecting raw frames or video for AI training."""
    enabled: bool = False
    mode: str = "frames"  # 'frames' or 'video'
    interval: int = 5     # Every Nth frame


class PLCBitAddress(BaseModel):
    """A single bit in a PLC data block (db_number None = PLC's default DB)."""
    plc_id: str
    db_number: Optional[int] = Field(default=None, ge=0)
    byte_idx: int = Field(ge=0)
    bit_idx: int = Field(ge=0, le=7)


class AlarmGate(BaseModel):
    """When the alarm rules are evaluated."""
    mode: str = "always"  # 'always' | 'anchor' | 'plc'
    zone_id: str = "*"
    class_id: int = Field(default=0, ge=0)
    min_count: int = Field(default=1, ge=1)
    plc: Optional[PLCBitAddress] = None

    @field_validator("mode")
    @classmethod
    def _mode(cls, v):
        if v not in ("always", "anchor", "plc"):
            raise ValueError(f"Geçersiz değerlendirme modu: {v}")
        return v


class AlarmRule(BaseModel):
    """Alarm condition: count of *class_id* in *zone_id* compared with *count*."""
    id: str
    zone_id: str = "*"  # '*' = all zones / whole frame
    class_id: int = Field(ge=0)
    op: str = "<"
    count: int = Field(default=1, ge=0)
    plc_output: Optional[PLCBitAddress] = None

    @field_validator("op")
    @classmethod
    def _op(cls, v):
        if v not in ("<", "<=", "==", "!=", ">=", ">"):
            raise ValueError(f"Geçersiz karşılaştırma: {v}")
        return v


class AlarmRuleSet(BaseModel):
    enabled: bool = False
    logic: str = "and"  # 'and' | 'or'
    hold_ms: int = Field(default=1000, ge=0, le=60000)
    gate: AlarmGate = Field(default_factory=AlarmGate)
    rules: list[AlarmRule] = []

    @field_validator("logic")
    @classmethod
    def _logic(cls, v):
        if v not in ("and", "or"):
            raise ValueError(f"Geçersiz kural mantığı: {v}")
        return v


class CameraConfig(BaseModel):
    id: str
    name: str
    ip: str
    username: str = "admin"
    password: str = ""
    port: int = 554
    stream_path: str = ""
    roi: Optional[list] = None
    zones: Optional[list[dict]] = None
    model_size: str = "n"
    detect_classes: list[int] = [0]
    custom_model: Optional[str] = None
    frame_skip: int = 0
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    blur_faces: bool = False
    enabled: bool = True
    crop_enabled: bool = False
    crop_x: int = 0
    crop_y: int = 0
    crop_w: int = 0
    crop_h: int = 0
    alarm_color: str = "#10B981"
    data_collection: Optional[DataCollectionConfig] = None
    plc_outputs: Optional[list["CameraPLCOutput"]] = None
    alarm_rules: Optional[AlarmRuleSet] = None

    def get_rtsp_url(self) -> str:
        # safe="": a "/" in the password would otherwise end the host part
        user = urllib.parse.quote(self.username, safe="") if self.username else ""
        pwd = urllib.parse.quote(self.password, safe="") if self.password else ""

        if user and pwd:
            auth = f"{user}:{pwd}@"
        elif user:
            auth = f"{user}@"
        else:
            auth = ""

        path = (
            self.stream_path
            if self.stream_path.startswith("/")
            else f"/{self.stream_path}" if self.stream_path else ""
        )
        return f"rtsp://{auth}{self.ip}:{self.port}{path}"


class ROIPoint(BaseModel):
    x: int
    y: int


class ROIZone(BaseModel):
    """Named ROI zone; ``color`` (#RRGGBB) is visual only."""
    name: str
    points: list[ROIPoint]
    color: str = "#10B981"


class ROIUpdate(BaseModel):
    camera_id: str
    points: list[ROIPoint]


class ZonesUpdate(BaseModel):
    camera_id: str
    zones: list[ROIZone]


class PLCCameraMapping(BaseModel):
    """Per-camera PLC address: maps a camera to a specific DB bit."""
    db_number: Optional[int] = None
    byte_idx: Optional[int] = None
    bit_idx: Optional[int] = None


class CameraPLCOutput(BaseModel):
    """Links a camera to a specific PLC and (optionally) its own bit addresses.

    ``byte_idx/bit_idx``: camera alarm bit.  ``fault_byte_idx/fault_bit_idx``:
    camera fault bit (same DB).  None = not used.
    """
    plc_id: str
    db_number: Optional[int] = Field(default=None, ge=0)
    byte_idx: Optional[int] = Field(default=None, ge=0)
    bit_idx: Optional[int] = Field(default=None, ge=0, le=7)
    fault_byte_idx: Optional[int] = Field(default=None, ge=0)
    fault_bit_idx: Optional[int] = Field(default=None, ge=0, le=7)


class PLCInstance(BaseModel):
    """Full configuration for a single Siemens S7 PLC."""
    id: str
    name: str
    enabled: bool = False
    ip: str = "192.168.0.1"
    rack: int = Field(default=0, ge=0, le=7)
    slot: int = Field(default=1, ge=0, le=31)
    db_number: int = Field(default=20, ge=1, le=65535)
    lifebit_byte: int = Field(default=0, ge=0)
    lifebit_bit: int = Field(default=0, ge=0, le=7)
    detection_byte: int = Field(default=0, ge=0)
    detection_bit: int = Field(default=1, ge=0, le=7)
    # Aggregate "camera fault" bit: 1 if any camera mapped to this PLC is
    # faulted (no images, model not loaded, trigger unreadable). None = unused.
    fault_byte: Optional[int] = Field(default=None, ge=0)
    fault_bit: Optional[int] = Field(default=None, ge=0, le=7)
    # Map of camera_id -> mapping for this specific PLC
    camera_mappings: dict[str, PLCCameraMapping] = {}


class AppSettings(BaseModel):
    """Application-wide settings (0 = limit off)."""
    retention_days: int = Field(default=90, ge=0, le=3650)
    max_disk_percent: int = Field(default=90, ge=0, le=99)


class PLCConfig(BaseModel):
    """Collection of PLC instances and global settings."""
    instances: dict[str, PLCInstance] = {}
    default_plc_id: Optional[str] = None
