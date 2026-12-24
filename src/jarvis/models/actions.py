"""Atomic action contracts, coordinate spaces, and keycode whitelists."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

CoordSpace = Literal["normalized", "physical", "scaled"]
ActionStatus = Literal["executed", "confirmation_required", "blocked", "error"]


class AllowedKeyCode(str, Enum):
    """Whitelisted Android key events exposed to the MCP control plane."""

    HOME = "HOME"
    BACK = "BACK"
    ENTER = "ENTER"
    DEL = "DEL"
    APP_SWITCH = "APP_SWITCH"
    PASTE = "PASTE"
    TAB = "TAB"
    ESCAPE = "ESCAPE"
    VOLUME_UP = "VOLUME_UP"
    VOLUME_DOWN = "VOLUME_DOWN"
    MEDIA_PLAY_PAUSE = "MEDIA_PLAY_PAUSE"
    DPAD_UP = "DPAD_UP"
    DPAD_DOWN = "DPAD_DOWN"
    DPAD_LEFT = "DPAD_LEFT"
    DPAD_RIGHT = "DPAD_RIGHT"
    DPAD_CENTER = "DPAD_CENTER"

    @property
    def android_code(self) -> int:
        return KEYCODE_TO_INT[self]


KEYCODE_TO_INT: dict[AllowedKeyCode, int] = {
    AllowedKeyCode.HOME: 3,
    AllowedKeyCode.BACK: 4,
    AllowedKeyCode.DPAD_UP: 19,
    AllowedKeyCode.DPAD_DOWN: 20,
    AllowedKeyCode.DPAD_LEFT: 21,
    AllowedKeyCode.DPAD_RIGHT: 22,
    AllowedKeyCode.DPAD_CENTER: 23,
    AllowedKeyCode.VOLUME_UP: 24,
    AllowedKeyCode.VOLUME_DOWN: 25,
    AllowedKeyCode.TAB: 61,
    AllowedKeyCode.ENTER: 66,
    AllowedKeyCode.DEL: 67,
    AllowedKeyCode.MEDIA_PLAY_PAUSE: 85,
    AllowedKeyCode.ESCAPE: 111,
    AllowedKeyCode.APP_SWITCH: 187,
    AllowedKeyCode.PASTE: 279,
}

INT_TO_KEYCODE: dict[int, AllowedKeyCode] = {v: k for k, v in KEYCODE_TO_INT.items()}


class ActionResult(BaseModel):
    """Structured result returned by every atomic action tool."""

    ok: bool
    action: str
    status: ActionStatus
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    approval_id: str | None = None
    risk_reason: str | None = None
