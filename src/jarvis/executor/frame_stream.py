"""L1 Real-time Changed-Frame Buffer & Event-Driven UI Settling.

Inspired by Skydive/Freefall's continuous changed-frame paradigm:
- Maintains a ring buffer of timestamped frames with dHash fingerprints.
- Supports event-driven `wait_for_settle()` after actions so the agent stops waiting as soon
  as the screen transitions and stabilizes, rather than blindly sleeping a fixed duration.
- Exposes a clean `FrameStreamProvider` abstraction so a high-FPS scrcpy/WebRTC stream
  can drop in later (L2) without changing MCP tools or the Brain layer.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from jarvis.models.screen import ScreenCapture
from jarvis.security.loop_guard import dhash_distance


@dataclass(frozen=True)
class TimestampedFrame:
    frame: ScreenCapture
    captured_monotonic: float
    changed_from_prev: bool


class FrameStreamBuffer:
    """In-memory ring buffer of changed frames with event-driven settle detection."""

    def __init__(
        self,
        capture_fn: Callable[[], Awaitable[ScreenCapture]],
        *,
        max_history: int = 8,
        min_dhash_diff: int = 3,
        max_cache_age_sec: float = 0.25,
    ) -> None:
        self._capture_fn = capture_fn
        self._history: deque[TimestampedFrame] = deque(maxlen=max_history)
        self._min_dhash_diff = min_dhash_diff
        self._max_cache_age_sec = max_cache_age_sec
        self._bg_task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def latest(self) -> TimestampedFrame | None:
        return self._history[-1] if self._history else None

    async def capture_now(self, *, allow_cached: bool = False) -> ScreenCapture:
        """Return a fresh screenshot, or a hot cached frame if within max_cache_age_sec."""
        now = time.monotonic()
        if allow_cached and self._history:
            top = self._history[-1]
            if (now - top.captured_monotonic) <= self._max_cache_age_sec:
                return top.frame

        frame = await self._capture_fn()
        prev = self._history[-1].frame if self._history else None
        changed = (
            True
            if prev is None
            else dhash_distance(prev.dhash, frame.dhash) >= self._min_dhash_diff
        )
        self._history.append(
            TimestampedFrame(frame=frame, captured_monotonic=time.monotonic(), changed_from_prev=changed)
        )
        return frame

    async def wait_for_settle(
        self,
        previous_dhash: str | None,
        *,
        max_wait_ms: int = 1200,
        poll_interval_ms: int = 180,
        stable_frames_required: int = 2,
    ) -> tuple[ScreenCapture, bool]:
        """Poll frames after an action and return early once UI transitions and stabilizes.

        Returns:
            (latest_frame, visual_change_detected)
        """
        deadline = time.monotonic() + (max_wait_ms / 1000.0)
        change_seen = False
        stable_streak = 0
        last_frame: ScreenCapture | None = None

        while True:
            frame = await self.capture_now(allow_cached=False)
            if previous_dhash and dhash_distance(previous_dhash, frame.dhash) >= self._min_dhash_diff:
                change_seen = True

            if last_frame is not None:
                delta = dhash_distance(last_frame.dhash, frame.dhash)
                if delta < self._min_dhash_diff:
                    stable_streak += 1
                else:
                    stable_streak = 0
            last_frame = frame

            # Fast exit once a transition occurred and the UI stopped animating
            if change_seen and stable_streak >= (stable_frames_required - 1):
                return frame, True

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return frame, change_seen

            await asyncio.sleep(min(poll_interval_ms / 1000.0, remaining))

    def start_background_stream(self, interval_ms: int = 250) -> None:
        """Start optional background frame polling (keeps hot changed-frame cache warm)."""
        if self._running:
            return
        self._running = True

        async def _pump() -> None:
            while self._running:
                try:
                    await self.capture_now(allow_cached=False)
                except Exception:
                    pass
                await asyncio.sleep(interval_ms / 1000.0)

        self._bg_task = asyncio.create_task(_pump())

    async def stop_background_stream(self) -> None:
        self._running = False
        if self._bg_task is not None:
            self._bg_task.cancel()
            try:
                await self._bg_task
            except asyncio.CancelledError:
                pass
            self._bg_task = None
