"""Screen capture, foreground app, and device metadata models."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


class ScreenCapture(BaseModel):
    """Structured screenshot payload returned by get_screen()."""

    image_base64: str = Field(description="Base64-encoded compressed screenshot image")
    mime_type: Literal["image/jpeg", "image/png", "image/webp"] = "image/jpeg"
    physical_width: int = Field(gt=0)
    physical_height: int = Field(gt=0)
    scaled_width: int = Field(gt=0)
    scaled_height: int = Field(gt=0)
    scale_x: float = Field(gt=0.0, description="scaled_width / physical_width")
    scale_y: float = Field(gt=0.0, description="scaled_height / physical_height")
    rotation: int = Field(default=0, description="Display rotation in degrees: 0, 90, 180, 270")
    dhash: str = Field(description="64-bit hex perceptual difference hash of the screen")
    capture_backend: str = Field(description="Capture backend used, e.g. root_silent, adb_screencap, mock")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ForegroundInfo(BaseModel):
    """Current foreground application package and activity."""

    package: str = Field(default="unknown")
    activity: str = Field(default="unknown")
    raw_component: str = Field(default="")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class DeviceInfo(BaseModel):
    """Read-only diagnostic summary of the connected Android device."""

    serial: str
    model: str = "unknown"
    android_version: str = "unknown"
    api_level: int = 0
    physical_width: int = 0
    physical_height: int = 0
    rotation: int = 0
    root_available: bool = False
    selinux_mode: str = "unknown"
