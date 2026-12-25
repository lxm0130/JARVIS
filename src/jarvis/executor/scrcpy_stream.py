"""L2 Pluggable Low-Latency Frame Stream (`scrcpy-server` / `screenrecord` H.264 -> MJPEG).

Streams continuous display frames into `FrameStreamBuffer` at ~15-30 FPS (~30 ms frame latency),
with automatic exponential-backoff reconnection and transparent L1 `root_screencap_pipe` fallback
whenever the stream disconnects or encounters an error.

Security & Stealth invariants:
- Strictly video-only (`audio=false`, `control=false`): all input events still go through
  whitelisted `RootExecutor` + `SafetyGuard`.
- Never modifies Android global properties, SELinux state, or system partitions.
- All subprocesses use argument vectors (`create_subprocess_exec`, never `shell=True`).
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Literal

from jarvis.executor.frame_stream import FrameStreamProvider
from jarvis.executor.root_executor import (
    LocalRootExecutor,
    RootAction,
    RootExecutor,
    RootSecurityError,
)
from jarvis.models.screen import ScreenCapture

StreamMode = Literal["scrcpy", "screenrecord"]
ByteStreamFactory = Callable[[], Awaitable[AsyncIterator[bytes]]]

_SOI = b"\xff\xd8"
_EOI = b"\xff\xd9"
_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){1,3}$")
_REMOTE_SCRCPY_JAR = "/data/local/tmp/jarvis-scrcpy-server.jar"


class MJPEGFrameExtractor:
    """Incremental extractor splitting an MJPEG byte stream into individual JPEG frames."""

    def __init__(self, *, max_buffer_bytes: int = 16 * 1024 * 1024) -> None:
        self._buf = bytearray()
        self._max_buffer_bytes = max_buffer_bytes

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, chunk: bytes) -> list[bytes]:
        """Append incoming bytes and return all complete JPEG frames extracted."""
        if not chunk:
            return []
        self._buf.extend(chunk)
        frames: list[bytes] = []

        while True:
            soi = self._buf.find(_SOI)
            if soi < 0:
                # Preserve a trailing 0xFF byte in case SOI splits across chunk boundaries
                if self._buf.endswith(b"\xff"):
                    del self._buf[:-1]
                else:
                    self._buf.clear()
                break

            if soi > 0:
                del self._buf[:soi]

            eoi = self._buf.find(_EOI, 2)
            if eoi < 0:
                if len(self._buf) > self._max_buffer_bytes:
                    self._buf.clear()
                break

            end_idx = eoi + 2
            frames.append(bytes(self._buf[:end_idx]))
            del self._buf[:end_idx]

        return frames


def compute_even_scaled_size(phys_w: int, phys_h: int, max_size: int) -> tuple[int, int]:
    """Scale (phys_w, phys_h) proportionally into `max_size` with 16-px AVC macroblock alignment."""
    if phys_w <= 0 or phys_h <= 0:
        raise ValueError("Physical display dimensions must be positive")
    max_side = max(phys_w, phys_h)
    ratio = min(1.0, max_size / float(max_side))
    w = max(16, int(round((phys_w * ratio) / 16.0)) * 16)
    h = max(16, int(round((phys_h * ratio) / 16.0)) * 16)
    # Clamp back under max_size if rounding pushed above cap
    if w > max_size:
        w = max(16, (max_size // 16) * 16)
    if h > max_size:
        h = max(16, (max_size // 16) * 16)
    return w, h


class ScrcpyFrameStream(FrameStreamProvider):
    """Continuous low-latency H.264 -> MJPEG frame stream feeding `FrameStreamBuffer`."""

    def __init__(
        self,
        executor: RootExecutor,
        decode_frame: Callable[[bytes, str], Awaitable[ScreenCapture]],
        *,
        mode: StreamMode = "screenrecord",
        max_size: int = 1280,
        max_fps: int = 15,
        sample_mjpeg: bool = False,
        bit_rate: int = 4_000_000,
        jpeg_quality: int = 5,
        scrcpy_server_path: str = "",
        scrcpy_server_version: str = "2.7",
        ffmpeg_path: str = "ffmpeg",
        reconnect_initial_delay: float = 0.25,
        reconnect_max_delay: float = 4.0,
        display_size_probe: Callable[[], Awaitable[tuple[int, int]]] | None = None,
        stream_factory: ByteStreamFactory | None = None,
    ) -> None:
        if mode not in ("scrcpy", "screenrecord"):
            raise ValueError(f"Unsupported frame stream mode: {mode!r}")
        if not (128 <= max_size <= 4096):
            raise ValueError(f"max_size must be in [128, 4096], got {max_size}")
        if not (1 <= max_fps <= 60):
            raise ValueError(f"max_fps must be in [1, 60], got {max_fps}")
        if not (500_000 <= bit_rate <= 20_000_000):
            raise ValueError(f"bit_rate must be in [500000, 20000000], got {bit_rate}")
        if not _VERSION_RE.match(scrcpy_server_version):
            raise RootSecurityError(f"Invalid scrcpy server version: {scrcpy_server_version!r}")

        self.executor = executor
        self._decode_frame = decode_frame
        self.mode = mode
        self.max_size = max_size
        self.max_fps = max_fps
        self.sample_mjpeg = sample_mjpeg
        self._local_pipe = isinstance(executor, LocalRootExecutor) and sample_mjpeg
        self.bit_rate = bit_rate
        self.jpeg_quality = max(2, min(31, jpeg_quality))
        self.scrcpy_server_path = scrcpy_server_path
        self.scrcpy_server_version = scrcpy_server_version
        self.ffmpeg_path = ffmpeg_path
        self.reconnect_initial_delay = reconnect_initial_delay
        self.reconnect_max_delay = reconnect_max_delay
        self._display_size_probe = display_size_probe
        self._stream_factory = stream_factory

        self._connected = False
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self._active_procs: list[asyncio.subprocess.Process] = []

        self.reconnect_count: int = 0
        self.frames_decoded: int = 0
        self.last_error: str = ""

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def backend_name(self) -> str:
        return "scrcpy_h264" if self.mode == "scrcpy" else "screenrecord_h264"

    def build_producer_argv(self, width: int, height: int) -> list[str]:
        """Build the strictly validated Android H.264 producer command vector."""
        if self.mode == "screenrecord":
            w, h = compute_even_scaled_size(width, height, self.max_size)
            return self.executor.build_host_argv(
                RootAction.LOCAL_VIDEO_PIPE if self._local_pipe else RootAction.SCREENRECORD_H264,
                binary_stdout=True,
                width=w,
                height=h,
                bit_rate=self.bit_rate,
                time_limit=15 if self._local_pipe else 180,
            )

        # Video-only scrcpy-server invocation: audio=false, control=false, raw_stream=true
        server_args = (
            f"CLASSPATH={_REMOTE_SCRCPY_JAR} "
            f"app_process / com.genymobile.scrcpy.Server {self.scrcpy_server_version} "
            f"tunnel_forward=false audio=false control=false raw_stream=true "
            f"video_codec=h264 max_size={self.max_size} max_fps={self.max_fps} "
            f"video_bit_rate={self.bit_rate} send_device_meta=false send_frame_meta=false"
        )
        cmd = [self.executor.adb_path]
        if self.executor.serial:
            cmd.extend(["-s", self.executor.serial])
        cmd.extend(["exec-out", server_args])
        return cmd

    def build_ffmpeg_argv(self) -> list[str]:
        """Build the host ffmpeg H.264 -> MJPEG low-latency decoder argv.

        Verified against Android 16 hardware AVC (`yuv420p` limited range) on FFmpeg 7.x:
        - Uses `-probesize 32768 -analyzeduration 100000 -flags low_delay` (avoids `-fflags nobuffer`
          which drops initial raw Annex-B probe frames in FFmpeg 7.x).
        - Uses `-fps_mode passthrough -strict unofficial -flush_packets 1` for immediate MJPEG output.
        """
        return [
            self.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-probesize",
            "32" if self._local_pipe else "32768",
            "-analyzeduration",
            "1" if self._local_pipe else "100000",
            "-flags",
            "low_delay",
            "-f",
            "h264",
            "-i",
            "pipe:0",
            "-fps_mode",
            "passthrough",
            "-strict",
            "unofficial",
            "-flush_packets",
            "1",
            "-f",
            "mjpeg",
            "-q:v",
            str(self.jpeg_quality),
            "pipe:1",
        ]

    async def _push_scrcpy_server_if_needed(self) -> None:
        if self.mode != "scrcpy":
            return
        if not self.scrcpy_server_path:
            raise FileNotFoundError(
                "JARVIS_SCRCPY_SERVER_PATH must point to scrcpy-server jar when frame_stream_mode='scrcpy'"
            )
        local_jar = Path(self.scrcpy_server_path)
        if not local_jar.is_file():
            raise FileNotFoundError(f"scrcpy-server jar not found: {local_jar}")

        cmd = [self.executor.adb_path]
        if self.executor.serial:
            cmd.extend(["-s", self.executor.serial])
        cmd.extend(["push", str(local_jar), _REMOTE_SCRCPY_JAR])
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to push scrcpy-server: {stderr.decode('utf-8', errors='replace').strip()}")

    async def _terminate_procs(self) -> None:
        procs = list(self._active_procs)
        self._active_procs.clear()
        for i, proc in enumerate(procs):
            if i == 0 and self._local_pipe:
                if proc.stdin is not None:
                    with contextlib.suppress(Exception):
                        proc.stdin.write(b"stop\n")
                        await asyncio.wait_for(proc.stdin.drain(), timeout=0.3)
                    with contextlib.suppress(OSError):
                        proc.stdin.close()
            else:
                if proc.stdin is not None:
                    with contextlib.suppress(OSError):
                        proc.stdin.close()
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        proc.terminate()
        for i, proc in enumerate(procs):
            if proc.returncode is None:
                wait_timeout = 1.8 if (i == 0 and self._local_pipe) else 0.4
                try:
                    await asyncio.wait_for(proc.wait(), timeout=wait_timeout)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        proc.kill()
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(proc.wait(), timeout=1.0)

    async def _open_default_mjpeg_stream(self) -> AsyncIterator[bytes]:
        await self._push_scrcpy_server_if_needed()
        if self._display_size_probe is not None:
            w, h = await self._display_size_probe()
        else:
            w, h = (1080, 2340)

        producer_argv = self.build_producer_argv(w, h)
        ffmpeg_argv = self.build_ffmpeg_argv()

        producer = await asyncio.create_subprocess_exec(
            *producer_argv,
            stdin=asyncio.subprocess.PIPE if self._local_pipe else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._active_procs = [producer]
        decoder = await asyncio.create_subprocess_exec(
            *ffmpeg_argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._active_procs = [producer, decoder]

        async def _pipe_h264() -> None:
            assert producer.stdout is not None and decoder.stdin is not None
            try:
                while True:
                    data = await producer.stdout.read(16384)
                    if not data:
                        break
                    decoder.stdin.write(data)
                    await decoder.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, asyncio.CancelledError):
                pass
            finally:
                with contextlib.suppress(Exception):
                    decoder.stdin.close()

        pump_task = asyncio.create_task(_pipe_h264())

        async def _iter_mjpeg() -> AsyncIterator[bytes]:
            assert decoder.stdout is not None
            try:
                while True:
                    chunk = await decoder.stdout.read(16384)
                    if not chunk:
                        break
                    yield chunk
            finally:
                pump_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pump_task
                await self._terminate_procs()

        return _iter_mjpeg()

    async def _run_loop(self, on_frame: Callable[[ScreenCapture], Awaitable[None]]) -> None:
        delay = self.reconnect_initial_delay
        extractor = MJPEGFrameExtractor()

        while self._running:
            next_sample = 0.0
            session_frames = 0
            extractor.reset()
            byte_stream: AsyncIterator[bytes] | None = None
            next_chunk_task: asyncio.Task[bytes] | None = None
            try:
                factory = self._stream_factory or self._open_default_mjpeg_stream
                byte_stream = await factory()
                self._connected = True
                self.last_error = ""

                it = byte_stream.__aiter__()
                pending_jpeg: bytes | None = None
                min_interval = 1.0 / self.max_fps

                while self._running:
                    if next_chunk_task is None:
                        next_chunk_task = asyncio.create_task(it.__anext__())

                    timeout: float | None = None
                    if pending_jpeg is not None:
                        timeout = max(0.0, next_sample - asyncio.get_running_loop().time())

                    done, _ = await asyncio.wait({next_chunk_task}, timeout=timeout)
                    if not done:
                        # Trailing-edge flush: never lose the final settled frame when UI stops moving
                        assert pending_jpeg is not None
                        jpeg_to_decode = pending_jpeg
                        pending_jpeg = None
                        next_sample = asyncio.get_running_loop().time() + min_interval
                        capture = await self._decode_frame(jpeg_to_decode, self.backend_name)
                        await on_frame(capture)
                        session_frames += 1
                        self.frames_decoded += 1
                        continue

                    try:
                        chunk = next_chunk_task.result()
                    except StopAsyncIteration:
                        if pending_jpeg is not None and self._running:
                            capture = await self._decode_frame(pending_jpeg, self.backend_name)
                            await on_frame(capture)
                            session_frames += 1
                            self.frames_decoded += 1
                            pending_jpeg = None
                        break
                    finally:
                        next_chunk_task = None

                    frames = extractor.feed(chunk)
                    if not frames:
                        continue

                    if not self.sample_mjpeg:
                        for jpeg_bytes in frames:
                            capture = await self._decode_frame(jpeg_bytes, self.backend_name)
                            await on_frame(capture)
                            session_frames += 1
                            self.frames_decoded += 1
                    else:
                        latest_jpeg = frames[-1]
                        now = asyncio.get_running_loop().time()
                        if now >= next_sample:
                            pending_jpeg = None
                            next_sample = now + min_interval
                            capture = await self._decode_frame(latest_jpeg, self.backend_name)
                            await on_frame(capture)
                            session_frames += 1
                            self.frames_decoded += 1
                        else:
                            pending_jpeg = latest_jpeg
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.last_error = str(exc)
            finally:
                self._connected = False
                if next_chunk_task is not None and not next_chunk_task.done():
                    next_chunk_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration, Exception):
                        await next_chunk_task
                if byte_stream is not None:
                    aclose = getattr(byte_stream, "aclose", None)
                    if callable(aclose):
                        with contextlib.suppress(Exception):
                            await aclose()
                await self._terminate_procs()

            if not self._running:
                break

            self.reconnect_count += 1
            if session_frames > 0:
                delay = self.reconnect_initial_delay
            await asyncio.sleep(delay)
            delay = min(self.reconnect_max_delay, delay * 2.0)

    async def start(self, on_frame: Callable[[ScreenCapture], Awaitable[None]]) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(on_frame), name=f"jarvis-{self.backend_name}")

    async def stop(self) -> None:
        self._running = False
        self._connected = False
        await self._terminate_procs()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
