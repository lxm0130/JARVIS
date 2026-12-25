"""Abstract DeviceDriver interface unifying Mock, ADB/Root, and On-Device Daemon backends."""

from __future__ import annotations

from abc import ABC, abstractmethod

from jarvis.models.actions import ActionResult, AllowedKeyCode, CoordSpace
from jarvis.models.screen import DeviceInfo, ForegroundInfo, ScreenCapture


class DeviceDriver(ABC):
    """Atomic execution primitives exposed by every Android backend driver."""

    @abstractmethod
    async def get_screen(self, *, allow_cached: bool = False) -> ScreenCapture:
        """Capture current display and return base64 image + resolution/scale/dHash metadata."""

    @abstractmethod
    async def wait_for_screen_settle(
        self,
        previous_dhash: str | None,
        *,
        max_wait_ms: int = 1200,
    ) -> tuple[ScreenCapture, bool]:
        """Wait event-driven for screen transition & stabilization, returning (frame, changed)."""

    @abstractmethod
    async def get_foreground(self) -> ForegroundInfo:
        """Return current foreground package and activity."""

    @abstractmethod
    async def tap(
        self,
        x: float,
        y: float,
        *,
        coord_space: CoordSpace = "normalized",
    ) -> ActionResult:
        """Tap at validated coordinates."""

    @abstractmethod
    async def swipe(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration_ms: int = 300,
        *,
        coord_space: CoordSpace = "normalized",
    ) -> ActionResult:
        """Swipe between two validated coordinates."""

    @abstractmethod
    async def input_text(self, text: str) -> ActionResult:
        """Input ASCII or Unicode text into the focused field."""

    @abstractmethod
    async def keyevent(self, code: AllowedKeyCode) -> ActionResult:
        """Dispatch a whitelisted Android keyevent."""

    @abstractmethod
    async def start_activity(self, component_or_uri: str) -> ActionResult:
        """Open an app by package name, explicit component (`pkg/.Act`), or DeepLink URI."""

    @abstractmethod
    async def get_device_info(self) -> DeviceInfo:
        """Read-only diagnostic probe for device health checks."""

    async def start(self) -> None:
        """Optional lifecycle hook to start background streams or connections."""
        return None

    async def stop(self) -> None:
        """Optional lifecycle hook to cleanly release background resources."""
        return None

    async def get_vision_status(self) -> dict:
        """Return sanitized vision engine status/config when supported by the driver."""
        return {
            "mode": "snapshot",
            "actual_source": "unknown",
            "available": False,
            "started": False,
            "live": False,
            "keyframe_filter": False,
            "keyframes": 0,
            "duplicates": 0,
            "fallback": 0,
            "recent_keyframes_1m": 0,
            "recent_duplicates_1m": 0,
            "last_frame_age_ms": None,
            "degrade_reason": "",
            "fallback_always_on": True,
        }

    async def update_vision_config(self, payload: dict) -> dict:
        del payload
        raise NotImplementedError("Vision reconfiguration is only supported on local Termux daemon")

    async def stop_vision_capture(self) -> dict:
        raise NotImplementedError("Vision stop control is only supported on local Termux daemon")

    async def reset_vision_config(self) -> dict:
        raise NotImplementedError("Vision reset is only supported on local Termux daemon")
