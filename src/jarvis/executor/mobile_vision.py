"""Demand-driven, on-device vision. No background recording on daemon startup."""

from __future__ import annotations

import asyncio
import shutil
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any

from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.frame_stream import FrameStreamBuffer, FrameStreamProvider
from jarvis.executor.root_executor import LocalRootExecutor
from jarvis.executor.scrcpy_stream import ScrcpyFrameStream
from jarvis.executor.vision_config import VisionEngineConfig


class MobileVisionDriver(AdbRootDriver):
    def __init__(
        self,
        executor: LocalRootExecutor,
        settings: JarvisSettings,
        *,
        provider: FrameStreamProvider | None = None,
        **kwargs,
    ):
        super().__init__(executor, **kwargs)
        self._settings = settings
        self._custom_provider = provider is not None
        self.mode = settings.vision_mode
        self.idle = settings.vision_idle_seconds
        self.window = settings.vision_burst_seconds
        self.keyframe_filter = settings.vision_keyframe_filter
        self.keyframe_diff = settings.vision_keyframe_diff
        self.stream_max_fps = settings.stream_max_fps
        self.last_request: float | None = None
        self._timer: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._requests = 0
        self._idle_requests_event = asyncio.Event()
        self._idle_requests_event.set()
        self.frame_buffer = self._build_buffer(provider=provider)

    def _build_provider(self) -> FrameStreamProvider | None:
        if self.mode == "snapshot":
            return None
        if not shutil.which(self._settings.ffmpeg_path):
            return None
        return ScrcpyFrameStream(
            self.executor,
            self.decode_stream_frame,
            mode="screenrecord",
            max_size=self.screen_max_dim,
            max_fps=self.stream_max_fps,
            bit_rate=self._settings.stream_bit_rate,
            ffmpeg_path=self._settings.ffmpeg_path,
            display_size_probe=self.probe_display_size,
            sample_mjpeg=True,
        )

    def _build_buffer(
        self, *, provider: FrameStreamProvider | None = None
    ) -> FrameStreamBuffer:
        resolved = provider if provider is not None else self._build_provider()
        return FrameStreamBuffer(
            self._capture_frame_uncached,
            stream_provider=resolved,
            min_dhash_diff=self.keyframe_diff,
            stream_stale_after_sec=0.65,
            keyframe_heartbeat_sec=0.4 if self.keyframe_filter else None,
            on_demand=True,
        )

    async def start(self):
        # Never call AdbRootDriver.start here: it starts capture before any user demand.
        pass

    async def _expire(self):
        await asyncio.sleep(self.idle)
        async with self._lock:
            if self._requests == 0 and self._timer is asyncio.current_task():
                await self.frame_buffer.stop_stream()
                self._cached_display = None
                self.last_request = None
                self._timer = None

    async def stop(self):
        async with self._lock:
            if self._timer:
                self._timer.cancel()
                with suppress(asyncio.CancelledError):
                    await self._timer
                self._timer = None
            await self.frame_buffer.stop_stream()
            self._cached_display = None
            self.last_request = None

    async def stop_vision_capture(self) -> dict[str, Any]:
        """Immediately stop any active L2 capture while keeping daemon alive."""
        await self.stop()
        return self.vision_status()

    @asynccontextmanager
    async def demand(self, *, settle: bool = False) -> AsyncIterator[None]:
        async with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            now = time.monotonic()
            burst = self.last_request is not None and now - self.last_request <= self.window
            self.last_request = now
            if self.mode == "stream" or (self.mode == "hybrid" and (burst or settle)):
                await self.frame_buffer.start_stream()
            self._requests += 1
            self._idle_requests_event.clear()
        try:
            yield
        finally:
            async with self._lock:
                self._requests -= 1
                self.last_request = time.monotonic()
                if not self._requests:
                    self._idle_requests_event.set()
                    if self.frame_buffer.stream_started:
                        self._timer = asyncio.create_task(self._expire(), name="vision-idle")

    async def get_screen(self, *, allow_cached=False):
        async with self.demand():
            return await super().get_screen(allow_cached=allow_cached)

    async def wait_for_screen_settle(self, previous_dhash, *, max_wait_ms=1200):
        async with self.demand(settle=True):
            return await super().wait_for_screen_settle(previous_dhash, max_wait_ms=max_wait_ms)

    def current_vision_config(self) -> VisionEngineConfig:
        return VisionEngineConfig(
            mode=self.mode,
            stream_max_fps=self.stream_max_fps,
            screen_max_dim=self.screen_max_dim,
            screen_quality=self.screen_quality,
            keyframe_filter=self.keyframe_filter,
            keyframe_diff=self.keyframe_diff,
            idle_seconds=self.idle,
            burst_seconds=self.window,
        )

    async def apply_vision_config(
        self,
        new_cfg: VisionEngineConfig,
        *,
        wait_timeout: float = 5.0,
        persist: Callable[[VisionEngineConfig], None] | None = None,
    ) -> dict[str, Any]:
        """Commit the new buffer and optional persistent settings as one transaction."""
        try:
            await asyncio.wait_for(self._idle_requests_event.wait(), timeout=wait_timeout)
        except asyncio.TimeoutError as exc:
            raise RuntimeError("Timed out waiting for active screen capture to finish") from exc

        async with self._lock:
            if self._timer:
                self._timer.cancel()
                with suppress(asyncio.CancelledError):
                    await self._timer
                self._timer = None

            prev_state = (
                self._settings,
                self.mode,
                self.idle,
                self.window,
                self.keyframe_filter,
                self.keyframe_diff,
                self.stream_max_fps,
                self.screen_max_dim,
                self.screen_quality,
                self.frame_buffer,
            )
            try:
                await self.frame_buffer.stop_stream()
                self._cached_display = None
                self.last_request = None

                updated_settings = new_cfg.apply_to_settings(self._settings)
                self._settings = updated_settings
                self.mode = new_cfg.mode
                self.idle = new_cfg.idle_seconds
                self.window = new_cfg.burst_seconds
                self.keyframe_filter = new_cfg.keyframe_filter
                self.keyframe_diff = new_cfg.keyframe_diff
                self.stream_max_fps = new_cfg.stream_max_fps
                self.screen_max_dim = new_cfg.screen_max_dim
                self.screen_quality = new_cfg.screen_quality

                existing_custom = (
                    prev_state[-1].stream_provider
                    if self._custom_provider and new_cfg.mode != "snapshot"
                    else None
                )
                self.frame_buffer = self._build_buffer(provider=existing_custom)
                status = self.vision_status()
                # Keep the old buffer until the atomic file replacement also succeeds.
                if persist is not None:
                    persist(new_cfg)
            except Exception:
                (
                    self._settings,
                    self.mode,
                    self.idle,
                    self.window,
                    self.keyframe_filter,
                    self.keyframe_diff,
                    self.stream_max_fps,
                    self.screen_max_dim,
                    self.screen_quality,
                    self.frame_buffer,
                ) = prev_state
                raise
        return status

    def vision_status(self) -> dict[str, Any]:
        buf = self.frame_buffer
        available = buf.stream_provider is not None
        started = buf.stream_started
        live = buf.is_stream_active

        if self.mode == "snapshot":
            actual_source = "L1" if buf.last_frame_age_ms is not None else "idle"
            degrade_reason = ""
        elif not available:
            actual_source = "degraded"
            degrade_reason = "missing_ffmpeg"
        elif live:
            actual_source = "L2"
            degrade_reason = ""
        elif started:
            reason = buf.last_fallback_reason
            if reason in ("stream_disconnected", "frame_stale"):
                actual_source = "degraded"
                degrade_reason = reason
            else:
                actual_source = "L1"
                degrade_reason = reason
        else:
            actual_source = "idle"
            degrade_reason = ""

        return {
            "mode": self.mode,
            "actual_source": actual_source,
            "available": available,
            "started": started,
            "live": live,
            "keyframe_filter": self.keyframe_filter,
            "keyframes": buf.frames_ingested,
            "duplicates": buf.duplicates,
            "fallback": buf.fallback_count,
            "recent_keyframes_1m": buf.recent_keyframes_1m,
            "recent_duplicates_1m": buf.recent_duplicates_1m,
            "last_frame_age_ms": buf.last_frame_age_ms,
            "degrade_reason": degrade_reason,
            "fallback_always_on": True,
            "config": {
                "mode": self.mode,
                "stream_max_fps": self.stream_max_fps,
                "screen_max_dim": self.screen_max_dim,
                "screen_quality": self.screen_quality,
                "keyframe_filter": self.keyframe_filter,
                "keyframe_diff": self.keyframe_diff,
                "idle_seconds": self.idle,
                "burst_seconds": self.window,
            },
        }

    async def get_vision_status(self) -> dict[str, Any]:
        return self.vision_status()
