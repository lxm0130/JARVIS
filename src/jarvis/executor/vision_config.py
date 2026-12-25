"""Strictly validated Vision Engine settings and atomic phone-local persistence.

Never accepts file paths, executable commands, unknown fields, or a toggle to disable L1 fallback.
Persists exclusively to `.phone-vision.json` (mode 0o600) in the Termux state directory without
touching `.env` or any Bearer tokens / API keys.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

if TYPE_CHECKING:
    from jarvis.config import JarvisSettings

VisionMode = Literal["snapshot", "hybrid", "stream"]


class VisionEngineConfig(BaseModel):
    """Sanitized, strictly validated configuration for on-device Termux vision."""

    model_config = ConfigDict(extra="forbid")

    mode: VisionMode = "snapshot"
    stream_max_fps: int = Field(default=15, ge=1, le=60)
    screen_max_dim: int = Field(default=1280, ge=256, le=4096)
    screen_quality: int = Field(default=80, ge=30, le=95)
    keyframe_filter: bool = True
    keyframe_diff: int = Field(default=3, ge=0, le=64)
    idle_seconds: float = Field(default=10.0, ge=1.0, le=120.0)
    burst_seconds: float = Field(default=3.0, ge=0.1, le=30.0)

    @field_validator(
        "stream_max_fps",
        "screen_max_dim",
        "screen_quality",
        "keyframe_diff",
        "idle_seconds",
        "burst_seconds",
        mode="before",
    )
    @classmethod
    def _reject_bool_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean is not valid for numeric vision settings")
        return value

    @field_validator("keyframe_filter", mode="before")
    @classmethod
    def _require_strict_bool(cls, value: Any) -> Any:
        if not isinstance(value, bool):
            raise ValueError("keyframe_filter must be a boolean")
        return value

    @classmethod
    def from_settings(cls, settings: JarvisSettings) -> VisionEngineConfig:
        return cls(
            mode=settings.vision_mode,
            stream_max_fps=settings.stream_max_fps,
            screen_max_dim=settings.screen_max_dim,
            screen_quality=settings.screen_quality,
            keyframe_filter=settings.vision_keyframe_filter,
            keyframe_diff=settings.vision_keyframe_diff,
            idle_seconds=settings.vision_idle_seconds,
            burst_seconds=settings.vision_burst_seconds,
        )

    def apply_to_settings(self, settings: JarvisSettings) -> JarvisSettings:
        return settings.model_copy(
            update={
                "vision_mode": self.mode,
                "stream_max_fps": self.stream_max_fps,
                "screen_max_dim": self.screen_max_dim,
                "screen_quality": self.screen_quality,
                "vision_keyframe_filter": self.keyframe_filter,
                "vision_keyframe_diff": self.keyframe_diff,
                "vision_idle_seconds": self.idle_seconds,
                "vision_burst_seconds": self.burst_seconds,
            }
        )


RECOMMENDED_VISION_DEFAULTS = VisionEngineConfig(
    mode="hybrid",
    stream_max_fps=15,
    screen_max_dim=1280,
    screen_quality=80,
    keyframe_filter=True,
    keyframe_diff=3,
    idle_seconds=10.0,
    burst_seconds=3.0,
)


class PhoneVisionStore:
    """Atomic, strictly validated local JSON store for phone Vision Engine settings."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path(".phone-vision.json")

    def load(self) -> VisionEngineConfig | None:
        if not self.path.is_file():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            return VisionEngineConfig.model_validate(raw)
        except Exception:
            return None

    def save(self, config: VisionEngineConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(config.model_dump(), ensure_ascii=False, indent=2) + "\n"
        tmp = self.path.with_name(self.path.name + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(tmp, flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
