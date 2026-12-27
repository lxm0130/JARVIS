"""L1/L2 Real-time Changed-Frame Buffer & Event-Driven UI Settling.

Inspired by Skydive/Freefall's continuous changed-frame paradigm:
- Maintains a ring buffer of timestamped frames with dHash fingerprints.
- Supports both L1 pull capture (`capture_fn`, e.g. `root_screencap_pipe`) and
  pluggable L2 continuous push streams (`FrameStreamProvider`, e.g. `ScrcpyFrameStream`).
- Automatically falls back to L1 `capture_fn` if the L2 stream disconnects or goes stale,
  and resumes L2 immediately upon reconnection.
- Event-driven `wait_for_settle()` wakes immediately on high-FPS L2 frame updates and
  exits as soon as transitions stabilize.
"""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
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
    source: str = "pull"


class FrameStreamProvider(ABC):
    """Pluggable L2 continuous frame stream feeding a `FrameStreamBuffer`."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Whether the underlying low-latency frame stream is currently live."""

    @property
    @abstractmethod
    def backend_name(self) -> str:
        """Identifier for the capture backend (e.g. 'scrcpy_h264', 'screenrecord_h264')."""

    @abstractmethod
    async def start(self, on_frame: Callable[[ScreenCapture], Awaitable[None]]) -> None:
        """Begin streaming frames and invoking `on_frame` for each decoded frame."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop streaming and release subprocesses/sockets cleanly."""


class FrameStreamBuffer:
    """In-memory ring buffer of changed frames with L2 stream ingestion & L1 fallback."""

    def __init__(
        self,
        capture_fn: Callable[[], Awaitable[ScreenCapture]],
        *,
        stream_provider: FrameStreamProvider | None = None,
        max_history: int = 16,
        min_dhash_diff: int = 3,
        max_cache_age_sec: float = 0.25,
        stream_fresh_wait_sec: float = 0.06,
        stream_fresh_window_sec: float = 0.04,
        stream_stale_after_sec: float | None = None,
        settle_quiet_ms: int = 120,
        keyframe_heartbeat_sec: float | None = None,
        on_demand: bool = False,
    ) -> None:
        self._heartbeat = keyframe_heartbeat_sec
        self._on_demand = on_demand
        self.duplicates = 0
        self._capture_fn = capture_fn
        self._stream_provider = stream_provider
        self._history: deque[TimestampedFrame] = deque(maxlen=max_history)
        self._min_dhash_diff = min_dhash_diff
        self._max_cache_age_sec = max_cache_age_sec
        self._stream_fresh_wait_sec = stream_fresh_wait_sec
        self._stream_fresh_window_sec = stream_fresh_window_sec
        self._stream_stale_after_sec = stream_stale_after_sec
        self._settle_quiet_ms = settle_quiet_ms

        self._bg_task: asyncio.Task[None] | None = None
        self._running = False
        self._stream_started = False

        self._frame_seq: int = 0
        self._latest_stream_frame: TimestampedFrame | None = None
        self._waiters: set[asyncio.Event] = set()

        self.frames_ingested: int = 0
        self.fallback_count: int = 0
        self._keyframe_times: deque[float] = deque()
        self._duplicate_times: deque[float] = deque()
        self._last_valid_frame_monotonic: float | None = None
        self._last_frame_backend: str = ""
        self._last_fallback_reason: str = ""

    def _prune_window(self, bucket: deque[float], now: float, window_sec: float = 60.0) -> None:
        cutoff = now - window_sec
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

    @property
    def last_frame_age_ms(self) -> int | None:
        if self._last_valid_frame_monotonic is None:
            return None
        return max(0, int(round((time.monotonic() - self._last_valid_frame_monotonic) * 1000.0)))

    @property
    def last_frame_backend(self) -> str:
        return self._last_frame_backend

    @property
    def last_fallback_reason(self) -> str:
        return self._last_fallback_reason

    @property
    def recent_keyframes_1m(self) -> int:
        now = time.monotonic()
        self._prune_window(self._keyframe_times, now)
        return len(self._keyframe_times)

    @property
    def recent_duplicates_1m(self) -> int:
        now = time.monotonic()
        self._prune_window(self._duplicate_times, now)
        return len(self._duplicate_times)

    @property
    def latest(self) -> TimestampedFrame | None:
        return self._history[-1] if self._history else None

    @property
    def stream_provider(self) -> FrameStreamProvider | None:
        return self._stream_provider

    def attach_stream(self, provider: FrameStreamProvider | None) -> None:
        """Attach or replace the pluggable L2 stream provider."""
        self._stream_provider = provider
        if provider is None:
            self._latest_stream_frame = None

    @property
    def stream_started(self) -> bool:
        return self._stream_started

    @property
    def is_stream_active(self) -> bool:
        """True when an L2 stream is connected and has delivered a non-stale frame."""
        if self._stream_provider is None or not self._stream_provider.is_connected:
            return False
        if self._latest_stream_frame is None:
            return False
        if self._stream_stale_after_sec is not None:
            age = time.monotonic() - self._latest_stream_frame.captured_monotonic
            if age > self._stream_stale_after_sec:
                return False
        return True

    def _notify_waiters(self) -> None:
        for ev in list(self._waiters):
            ev.set()

    def _record_frame(self, frame: ScreenCapture, *, source: str) -> TimestampedFrame:
        prev = self._history[-1].frame if self._history else None
        changed = (
            True
            if prev is None
            else dhash_distance(prev.dhash, frame.dhash) >= self._min_dhash_diff
        )
        now = time.monotonic()
        ts_frame = TimestampedFrame(
            frame=frame,
            captured_monotonic=now,
            changed_from_prev=changed,
            source=source,
        )
        self._history.append(ts_frame)
        self._frame_seq += 1
        self._last_valid_frame_monotonic = now
        self._last_frame_backend = frame.capture_backend
        if source == "stream":
            self._latest_stream_frame = ts_frame
            self.frames_ingested += 1
            self._last_fallback_reason = ""
            self._keyframe_times.append(now)
            self._prune_window(self._keyframe_times, now)
        self._notify_waiters()
        return ts_frame

    async def push_frame(self, frame: ScreenCapture) -> TimestampedFrame:
        """Ingest a frame pushed by an L2 continuous stream provider."""
        now = time.monotonic()
        last = self._latest_stream_frame
        if last and self._heartbeat and now - last.captured_monotonic < self._heartbeat:
            prev = last.frame
            if (
                (prev.rotation, prev.scaled_width, prev.scaled_height)
                == (frame.rotation, frame.scaled_width, frame.scaled_height)
                and dhash_distance(prev.dhash, frame.dhash) < self._min_dhash_diff
            ):
                self.duplicates += 1
                self._duplicate_times.append(now)
                self._prune_window(self._duplicate_times, now)
                return last
        return self._record_frame(frame, source="stream")

    async def _wait_for_seq_change(self, seen_seq: int, timeout_sec: float) -> bool:
        """Wait until `_frame_seq` advances past `seen_seq` or `timeout_sec` elapses."""
        if self._frame_seq > seen_seq:
            return True
        if timeout_sec <= 0:
            return False
        ev = asyncio.Event()
        self._waiters.add(ev)
        try:
            if self._frame_seq > seen_seq:
                return True
            await asyncio.wait_for(ev.wait(), timeout=timeout_sec)
            return self._frame_seq > seen_seq
        except asyncio.TimeoutError:
            return False
        finally:
            self._waiters.discard(ev)

    async def start_stream(self) -> None:
        """Start the attached L2 FrameStreamProvider if present."""
        if self._stream_provider is None or self._stream_started:
            return
        self._stream_started = True
        await self._stream_provider.start(self.push_frame)

    async def stop_stream(self) -> None:
        """Stop the attached L2 FrameStreamProvider if running."""
        if self._stream_provider is not None and self._stream_started:
            await self._stream_provider.stop()
        self._stream_started = False
        self._latest_stream_frame = None
        if self._on_demand or self._heartbeat is not None:
            self._history.clear()

    async def capture_now(self, *, allow_cached: bool = False) -> ScreenCapture:
        """Return a fresh screenshot via L2 stream when healthy, or fall back to L1 pull capture."""
        now = time.monotonic()

        # Fast path: L2 continuous frame stream is live
        if self.is_stream_active and self._latest_stream_frame is not None:
            if allow_cached:
                return self._latest_stream_frame.frame

            age = now - self._latest_stream_frame.captured_monotonic
            if age <= self._stream_fresh_window_sec:
                return self._latest_stream_frame.frame

            # Briefly await an incoming damage frame (e.g. post-overlay-hide or active animation)
            previous = self._latest_stream_frame
            seq_before = self._frame_seq
            got_frame = await self._wait_for_seq_change(seq_before, self._stream_fresh_wait_sec)
            if (got_frame and self.is_stream_active and self._latest_stream_frame is not None
                    and self._latest_stream_frame is not previous):
                return self._latest_stream_frame.frame

        # If a stream provider is attached and connected, wait briefly for its first frame
        elif self._stream_provider is not None and self._stream_provider.is_connected:
            seq_before = self._frame_seq
            got_frame = await self._wait_for_seq_change(seq_before, self._stream_fresh_wait_sec)
            if got_frame and self.is_stream_active and self._latest_stream_frame is not None:
                return self._latest_stream_frame.frame

        # L1 cached hot frame fallback when explicitly allowed
        if allow_cached and self._history:
            top = self._history[-1]
            if (now - top.captured_monotonic) <= self._max_cache_age_sec:
                return top.frame

        # L1 pull capture (e.g. root_screencap_pipe) — automatic fallback when L2 is offline/stale
        if self._stream_provider is not None and (
            self._stream_started or not (self._on_demand or self._heartbeat is not None)
        ):
            self.fallback_count += 1
            if not self._stream_provider.is_connected:
                self._last_fallback_reason = "stream_disconnected"
            elif self._latest_stream_frame is None:
                self._last_fallback_reason = "cold_start"
            else:
                self._last_fallback_reason = "frame_stale"
        frame = await self._capture_fn()
        self._record_frame(frame, source="pull")
        return frame

    async def wait_for_settle(
        self,
        previous_dhash: str | None,
        *,
        max_wait_ms: int = 1200,
        poll_interval_ms: int = 180,
        stable_frames_required: int = 2,
    ) -> tuple[ScreenCapture, bool]:
        """Wait event-driven after an action and return early once UI transitions and stabilizes.

        When an L2 stream is active, reacts immediately to pushed frames instead of sleeping
        fixed poll intervals. Seamlessly falls back to L1 pull polling if the L2 stream drops.

        Returns:
            (latest_frame, visual_change_detected)
        """
        deadline = time.monotonic() + (max_wait_ms / 1000.0)
        change_seen = False
        stable_streak = 0
        last_frame: ScreenCapture | None = None
        seen_seq = self._frame_seq

        while True:
            using_stream = self.is_stream_active and self._latest_stream_frame is not None
            if using_stream and self._latest_stream_frame is not None:
                if last_frame is None:
                    frame = self._latest_stream_frame.frame
                    seen_seq = self._frame_seq
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return last_frame, change_seen
                    quiet_sec = min(self._settle_quiet_ms / 1000.0, remaining)
                    arrived = await self._wait_for_seq_change(seen_seq, quiet_sec)
                    if not arrived:
                        # Stream still alive & went quiet after a visible transition -> settled!
                        if self.is_stream_active:
                            if change_seen:
                                return last_frame, True
                            # No change yet; keep waiting until deadline unless stream dropped
                            if (deadline - time.monotonic()) <= 0:
                                return last_frame, False
                            continue
                        # Stream disconnected mid-wait -> fall back to L1 pull
                        frame = await self.capture_now(allow_cached=False)
                        seen_seq = self._frame_seq
                    else:
                        if self.is_stream_active and self._latest_stream_frame is not None:
                            frame = self._latest_stream_frame.frame
                            seen_seq = self._frame_seq
                        else:
                            frame = await self.capture_now(allow_cached=False)
                            seen_seq = self._frame_seq
            else:
                frame = await self.capture_now(allow_cached=False)
                seen_seq = self._frame_seq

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

            # Only sleep in L1 pull mode; L2 stream mode awaits `_wait_for_seq_change` directly
            if not self.is_stream_active:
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
