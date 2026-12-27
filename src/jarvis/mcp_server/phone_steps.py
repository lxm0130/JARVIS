"""One guarded mutation per turn. A successful gesture can carry its own visual feedback."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from typing import TYPE_CHECKING, Any

from mcp.types import CallToolResult, ImageContent, TextContent
from PIL import Image

from jarvis.config import JarvisSettings
from jarvis.models.actions import CoordSpace
from jarvis.security.loop_guard import LoopGuard

if TYPE_CHECKING:
    from jarvis.mcp_server.server import AtomicControlService


def _progress_hash(frame: dict[str, Any]) -> str:
    """Keep the 64-bit dHash and add coarse red/green/blue dominance bits.

    A status control changing colour can leave *all* luminance edges unchanged.
    Only count strongly coloured cells; don't store a thumbnail or change the
    capture engine's dHash, gate thresholds or duplicate filtering.
    """
    with Image.open(io.BytesIO(base64.b64decode(frame["image_base64"]))) as image:
        image.draft("RGB", (64, 64))
        cells = image.convert("RGB").resize((16, 16), Image.Resampling.BOX)
        # Preserve small high-contrast glyph changes on an otherwise static page.
        detail = image.convert("L").resize((48, 80), Image.Resampling.BOX)
    bits = int(frame["dhash"], 16)
    for row in range(5, 76):
        for col in range(1, 48):
            delta = detail.getpixel((col, row)) - detail.getpixel((col - 1, row))
            bits = (bits << 2) | (1 if delta > 36 else 2 if delta < -36 else 0)
    for y in range(16):
        for x in range(16):
            r, g, b = cells.getpixel((x, y))
            tag = 0
            if r > max(g, b) + 32:
                tag = 4
            elif g > max(r, b) + 32:
                tag = 2
            elif b > max(r, g) + 32:
                tag = 1
            bits = (bits << 3) | tag
    return format(bits, "x")


def phone_reply(payload: dict[str, Any]) -> CallToolResult:
    """Only native MCP image blocks contain JPEG data, never the JSON metadata."""
    content: list[TextContent | ImageContent] = []
    meta = dict(payload)
    if "screen" in meta:
        meta["screen"] = dict(meta["screen"])
    frame = meta.get("screen", meta)
    if "image_base64" in frame:
        content.append(ImageContent(data=frame.pop("image_base64"), mime_type=frame["mime_type"]))
    content.insert(0, TextContent(text=json.dumps(meta)))
    return CallToolResult(content=content, structured_content=meta)


class PhoneSteps:
    """Per-Hub state. Never cache pixels, text, approval IDs or a queue of future actions."""

    def __init__(self, service: AtomicControlService, cfg: JarvisSettings):
        self.service = service
        self.cfg = cfg
        self.hub = service.hub
        self.busy = asyncio.Lock()
        self.planning = False
        self.generation = -1
        self._sync_task()

    def _sync_task(self) -> None:
        if self.generation != self.hub.goal_generation:
            self.generation = self.hub.goal_generation
            self.loop = LoopGuard(
                self.cfg.max_steps, self.cfg.stuck_threshold, self.cfg.min_dhash_diff
            )
            self.target: tuple[str, str] | None = None
            self.refresh_required = False
            self.stopped = ""

    def invalidate(self) -> None:
        self.target = None
        self.refresh_required = True

    async def navigation_ready(self) -> bool:
        current = await self._foreground()
        return current is not None and (not self.target or self.target == current)

    def begin(self) -> str:
        if self.planning:
            return "Read-only planning phase"
        self._sync_task()
        if self.hub.abort_requested or not self.hub.running_goal:
            return "No active task"
        if not self.stopped:
            _, self.stopped = self.loop.begin_step()
        return self.stopped

    async def _foreground(self) -> tuple[str, str] | None:
        fg = await self.service.driver.get_foreground()
        if (
            fg.package in ("", "unknown")
            or fg.activity in ("", "unknown")
            or self.generation != self.hub.goal_generation
            or self.hub.abort_requested
        ):
            return None
        return fg.package, fg.activity

    async def screen(self, *, settle: bool = False, **kwargs: Any) -> CallToolResult:
        async with self.busy:
            self._sync_task()
            target = await self._foreground()
            if self.planning and (not target or target[0] != self.cfg.phone_touch_package):
                self.invalidate()
                return CallToolResult(is_error=True, content=[TextContent(text="Unexpected app")])
            if not target:
                self.invalidate()
                return CallToolResult(
                    is_error=True,
                    content=[
                        TextContent(text="Task stopped, screen locked or foreground unavailable")
                    ],
                )
            capture = self.service.wait_for_screen_settle if settle else self.service.get_screen
            result = await capture(**kwargs)
            if await self._foreground() != target:
                self.invalidate()
                return CallToolResult(
                    is_error=True, content=[TextContent(text="Foreground changed during capture")]
                )
            if self.hub.running_goal and not kwargs.get("allow_cached"):
                self.target = target
                self.refresh_required = False
                if self.loop.state.last_dhash is None:
                    self.loop.record_observation(
                        _progress_hash(result.get("screen", result)), "/".join(target)
                    )
            return phone_reply(
                {**result, "foreground": {"package": target[0], "activity": target[1]}}
            )

    async def _gesture(self, action: str, **kwargs: Any) -> CallToolResult:
        def blocked(reason: str) -> CallToolResult:
            return phone_reply(
                {"ok": False, "action": action, "status": "blocked", "message": reason}
            )

        if self.busy.locked():
            return blocked("Wait for the previous action")
        async with self.busy:
            reason = self.begin()
            if reason:
                return blocked(reason)
            target = self.target
            if self.refresh_required:
                return blocked("Inspect a new image first")
            execute = {
                "tap": self.service.tap,
                "swipe": self.service.swipe,
                "input_text": self.service.input_text,
            }[action]
            result = await execute(
                **kwargs, _phone_package=self.cfg.phone_touch_package, _expected_target=target
            )
            if not result["ok"] or target is None:
                return phone_reply(result)
            return phone_reply(await self.feedback(action, result, target))

    async def feedback(
        self, action: str, result: dict[str, Any], target: tuple[str, str]
    ) -> dict[str, Any]:
        # The action has already happened. Observation failure must never cause replay.
        try:
            await asyncio.sleep(0.45 if action == "keyevent" else 0.25)
            if await self._foreground() != target:
                raise RuntimeError("Foreground changed")
            frame = await self.service.get_screen(allow_cached=False)
            if await self._foreground() != target:
                raise RuntimeError("Foreground changed")
            signature = _progress_hash(frame)
        except Exception:
            self.invalidate()
            result["observation"] = "Unavailable; inspect a fresh screen, do not replay"
            return result
        _, stop, feedback = self.loop.record_observation(
            signature, "/".join(target), action_signature=action
        )
        if stop:
            self.stopped = feedback
            result["stop"] = feedback
        return {
            **result,
            "screen": frame,
            "foreground": {"package": target[0], "activity": target[1]},
        }

    async def tap(
        self,
        x: float,
        y: float,
        coord_space: CoordSpace = "normalized",
        intent_summary: str = "",
        approval_id: str | None = None,
    ) -> CallToolResult:
        """Tap once. Inspect the returned screenshot for the next step. Approval is server-side."""
        return await self._gesture(
            "tap", x=x, y=y, coord_space=coord_space, intent_summary=intent_summary
        )

    async def swipe(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration_ms: int = 300,
        coord_space: CoordSpace = "normalized",
        intent_summary: str = "",
        approval_id: str | None = None,
    ) -> CallToolResult:
        """Swipe once (50..3000 ms); inspect the returned screenshot."""
        return await self._gesture(
            "swipe",
            x1=x1,
            y1=y1,
            x2=x2,
            y2=y2,
            duration_ms=duration_ms,
            coord_space=coord_space,
            intent_summary=intent_summary,
        )

    async def input_text(
        self,
        text: str,
        intent_summary: str = "",
        approval_id: str | None = None,
    ) -> CallToolResult:
        """Type once into the focused field; inspect the result. Unicode replaces the clipboard."""
        return await self._gesture("input_text", text=text, intent_summary=intent_summary)
