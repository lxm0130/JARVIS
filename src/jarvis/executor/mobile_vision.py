"""Demand-driven, on-device vision. No background recording on daemon startup."""

import asyncio
import shutil
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.frame_stream import FrameStreamBuffer, FrameStreamProvider
from jarvis.executor.root_executor import LocalRootExecutor
from jarvis.executor.scrcpy_stream import ScrcpyFrameStream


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
        self.mode = settings.vision_mode
        self.idle = settings.vision_idle_seconds
        self.window = settings.vision_burst_seconds
        self.keyframe_filter = settings.vision_keyframe_filter
        self.last_request = None
        self._timer = None
        self._lock = asyncio.Lock()
        self._requests = 0
        if provider is None and shutil.which(settings.ffmpeg_path):
            provider = ScrcpyFrameStream(
                executor,
                self.decode_stream_frame,
                mode="screenrecord",
                max_size=self.screen_max_dim,
                max_fps=settings.stream_max_fps,
                bit_rate=settings.stream_bit_rate,
                ffmpeg_path=settings.ffmpeg_path,
                display_size_probe=self.probe_display_size,
                sample_mjpeg=True,
            )
        self.frame_buffer = FrameStreamBuffer(
            self._capture_frame_uncached,
            stream_provider=provider,
            min_dhash_diff=settings.min_dhash_diff,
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
        try:
            yield
        finally:
            async with self._lock:
                self._requests -= 1
                self.last_request = time.monotonic()
                if not self._requests and self.frame_buffer.stream_started:
                    self._timer = asyncio.create_task(self._expire(), name="vision-idle")

    async def get_screen(self, *, allow_cached=False):
        async with self.demand():
            return await super().get_screen(allow_cached=allow_cached)

    async def wait_for_screen_settle(self, previous_dhash, *, max_wait_ms=1200):
        async with self.demand(settle=True):
            return await super().wait_for_screen_settle(previous_dhash, max_wait_ms=max_wait_ms)

    def vision_status(self):
        buf = self.frame_buffer
        return dict(
            mode=self.mode,
            available=buf.stream_provider is not None,
            started=buf.stream_started,
            live=buf.is_stream_active,
            keyframe_filter=self.keyframe_filter,
            keyframes=buf.frames_ingested,
            duplicates=buf.duplicates,
            fallback=buf.fallback_count,
        )
