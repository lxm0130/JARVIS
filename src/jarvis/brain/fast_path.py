"""Instant deterministic Fast-Path router (inspired by Freefall's instant grammar).

Bypasses heavy VLM inference for unambiguous single-step commands like "回到桌面", "返回",
"向上滑", or explicit package/deeplink launches.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FastPathDecision:
    action: str
    args: dict[str, Any]
    intent_summary: str


_HOME_RE = re.compile(r"^(回到桌面|回桌面|返回桌面|go\s*home|home)$", re.IGNORECASE)
_BACK_RE = re.compile(r"^(返回|返回上一页|后退|go\s*back|back)$", re.IGNORECASE)
_SCROLL_DOWN_RE = re.compile(r"^(向下滑|往下滑|向下滚动|scroll\s*down)$", re.IGNORECASE)
_SCROLL_UP_RE = re.compile(r"^(向上滑|往上滑|向上滚动|scroll\s*up)$", re.IGNORECASE)
_OPEN_PKG_RE = re.compile(
    r"^(?:打开|启动|open|launch)\s+([a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_]+)+(?:/\.?[a-zA-Z0-9_.$]+)?|[a-zA-Z][a-zA-Z0-9+.-]*://\S+)$",
    re.IGNORECASE,
)


class FastPathRouter:
    """Matches single-intent deterministic commands that do not need a VLM round-trip."""

    def match(self, goal: str) -> FastPathDecision | None:
        text = goal.strip()
        if _HOME_RE.match(text):
            return FastPathDecision(
                action="keyevent",
                args={"code": "HOME"},
                intent_summary="Fast-path: return to Home screen",
            )
        if _BACK_RE.match(text):
            return FastPathDecision(
                action="keyevent",
                args={"code": "BACK"},
                intent_summary="Fast-path: press Back",
            )
        if _SCROLL_DOWN_RE.match(text):
            return FastPathDecision(
                action="swipe",
                args={"x1": 500, "y1": 780, "x2": 500, "y2": 240, "duration_ms": 320},
                intent_summary="Fast-path: scroll down",
            )
        if _SCROLL_UP_RE.match(text):
            return FastPathDecision(
                action="swipe",
                args={"x1": 500, "y1": 240, "x2": 500, "y2": 780, "duration_ms": 320},
                intent_summary="Fast-path: scroll up",
            )
        pkg_match = _OPEN_PKG_RE.match(text)
        if pkg_match:
            target = pkg_match.group(1)
            return FastPathDecision(
                action="start_activity",
                args={"component_or_uri": target},
                intent_summary=f"Fast-path: launch {target}",
            )
        return None
