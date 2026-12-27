"""Offline unit tests for L2 continuous frame stream, event-driven settle, reconnect, and L1 fallback."""

from __future__ import annotations

import asyncio
import base64
import io
import time
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from PIL import Image, ImageDraw

from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.frame_stream import FrameStreamBuffer, FrameStreamProvider
from jarvis.executor.root_executor import CommandResult, RootAction, RootExecutor, RootSecurityError
from jarvis.executor.scrcpy_stream import (
    MJPEGFrameExtractor,
    ScrcpyFrameStream,
    compute_even_scaled_size,
)
from jarvis.models.screen import ScreenCapture
from jarvis.security.loop_guard import compute_dhash


def _make_jpeg_bytes(seed: int, size: tuple[int, int] = (240, 480)) -> bytes:
    """Create a synthetic JPEG whose dHash varies cleanly with `seed`."""
    img = Image.new("RGB", size, color=(20, 24, 32))
    draw = ImageDraw.Draw(img)
    # Place distinct high-contrast bands at seed-dependent coordinates so dHash distance >= 8
    y_band = 20 + (seed % 5) * 80
    x_band = 15 + (seed % 3) * 65
    draw.rectangle([x_band, y_band, x_band + 90, y_band + 90], fill=(240, 240, 240))
    if seed % 2 == 1:
        draw.rectangle([0, 0, size[0], 70], fill=(200, 120, 40))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_png_bytes(seed: int, size: tuple[int, int] = (540, 1080)) -> bytes:
    img = Image.new("RGB", size, color=(15, 25, 45))
    draw = ImageDraw.Draw(img)
    draw.rectangle([30, 60 + seed * 40, 300, 200 + seed * 40], fill=(250, 250, 250))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_capture(seed: int, backend: str = "scrcpy_h264") -> ScreenCapture:
    raw = _make_jpeg_bytes(seed)
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    return ScreenCapture(
        image_base64=base64.b64encode(raw).decode("ascii"),
        mime_type="image/jpeg",
        physical_width=1080,
        physical_height=2160,
        scaled_width=240,
        scaled_height=480,
        scale_x=240 / 1080,
        scale_y=480 / 2160,
        rotation=0,
        dhash=compute_dhash(img),
        capture_backend=backend,
    )


class FakeStreamProvider(FrameStreamProvider):
    """Controllable in-memory L2 stream provider for deterministic offline testing."""

    def __init__(self, backend: str = "scrcpy_h264") -> None:
        self._connected = False
        self._backend = backend
        self._callback: Callable[[ScreenCapture], Awaitable[None]] | None = None

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def backend_name(self) -> str:
        return self._backend

    def set_connected(self, connected: bool) -> None:
        self._connected = connected

    async def start(self, on_frame: Callable[[ScreenCapture], Awaitable[None]]) -> None:
        self._callback = on_frame
        self._connected = True

    async def stop(self) -> None:
        self._connected = False
        self._callback = None

    async def emit(self, frame: ScreenCapture) -> None:
        assert self._callback is not None
        await self._callback(frame)


@pytest.mark.asyncio
async def test_uncached_request_does_not_return_previous_filtered_frame():
    async def pull():
        return _make_capture(2, backend="root_screencap_pipe")

    provider = FakeStreamProvider()
    buf = FrameStreamBuffer(pull, stream_provider=provider, stream_fresh_wait_sec=0,
                            stream_fresh_window_sec=0)
    await buf.start_stream()
    try:
        await provider.emit(_make_capture(1, backend="scrcpy_h264"))
        assert (await buf.capture_now(allow_cached=True)).capture_backend == "scrcpy_h264"
        assert (await buf.capture_now(allow_cached=False)).capture_backend == "root_screencap_pipe"
    finally:
        await buf.stop_stream()


def test_mjpeg_extractor_handles_split_chunks_and_preamble() -> None:
    f1 = _make_jpeg_bytes(1)
    f2 = _make_jpeg_bytes(2)
    extractor = MJPEGFrameExtractor()

    # Feed garbage preamble + split SOI (\xff then \xd8) + split EOI (\xff then \xd9) + second frame
    stream_blob = b"PREAMBLE_NOISE" + f1 + b"MID_NOISE" + f2
    soi_idx = stream_blob.index(b"\xff\xd8")
    eoi_idx = stream_blob.index(b"\xff\xd9")

    chunks = [
        stream_blob[: soi_idx + 1],  # ends right on 0xFF of SOI
        stream_blob[soi_idx + 1 : eoi_idx + 1],  # ends right on 0xFF of EOI
        stream_blob[eoi_idx + 1 :],
    ]
    extracted: list[bytes] = []
    for c in chunks:
        extracted.extend(extractor.feed(c))

    assert len(extracted) == 2
    assert extracted[0] == f1
    assert extracted[1] == f2


def test_mjpeg_extractor_drops_oversized_unterminated_buffer() -> None:
    extractor = MJPEGFrameExtractor(max_buffer_bytes=64)
    assert extractor.feed(b"\xff\xd8" + b"\x00" * 100) == []
    # Next valid frame still extracts cleanly
    f = _make_jpeg_bytes(3)
    extractor_big = MJPEGFrameExtractor(max_buffer_bytes=1024 * 1024)
    assert extractor_big.feed(f) == [f]


def test_root_executor_screenrecord_whitelist_and_scrcpy_argv() -> None:
    ex = RootExecutor(adb_path="adb", serial="100.64.0.10:5555", use_root=True)
    cmd = ex.build_remote_command(
        RootAction.SCREENRECORD_H264,
        width=540,
        height=1170,
        bit_rate=4_000_000,
        time_limit=180,
    )
    assert (
        "screenrecord --output-format=h264 --size 540x1170 --bit-rate 4000000 --time-limit 180 -"
        in cmd
    )
    assert "stty -onlcr" in cmd

    with pytest.raises(RootSecurityError):
        ex.build_remote_command(RootAction.SCREENRECORD_H264, width=99999, height=1000)

    async def _dummy_decode(data: bytes, backend: str) -> ScreenCapture:
        del data, backend
        return _make_capture(0)

    stream = ScrcpyFrameStream(
        executor=ex,
        decode_frame=_dummy_decode,
        mode="scrcpy",
        max_size=1280,
        max_fps=20,
        bit_rate=4_000_000,
        scrcpy_server_version="2.7",
    )
    argv = stream.build_producer_argv(1080, 2340)
    assert argv[:4] == ["adb", "-s", "100.64.0.10:5555", "exec-out"]
    assert "audio=false" in argv[4]
    assert "control=false" in argv[4]
    assert "raw_stream=true" in argv[4]

    ff = stream.build_ffmpeg_argv()
    assert ff[0] == "ffmpeg"
    assert "-f" in ff and "mjpeg" in ff
    assert "-strict" in ff and "unofficial" in ff
    assert "-fps_mode" in ff and "passthrough" in ff
    assert "nobuffer" not in ff

    w, h = compute_even_scaled_size(1080, 2340, 1280)
    assert w % 16 == 0 and h % 16 == 0 and max(w, h) <= 1280

    with pytest.raises(RootSecurityError):
        ScrcpyFrameStream(executor=ex, decode_frame=_dummy_decode, scrcpy_server_version="2.7;id")


async def test_frame_buffer_uses_l2_stream_and_falls_back_on_disconnect_and_stale() -> None:
    l1_calls = 0

    async def _l1_capture() -> ScreenCapture:
        nonlocal l1_calls
        l1_calls += 1
        return _make_capture(9, backend="root_screencap_pipe")

    provider = FakeStreamProvider()
    buf = FrameStreamBuffer(
        _l1_capture,
        stream_provider=provider,
        stream_fresh_wait_sec=0.02,
        stream_fresh_window_sec=0.05,
        stream_stale_after_sec=0.12,
    )
    await buf.start_stream()

    # Push initial L2 frame
    f1 = _make_capture(1, backend="scrcpy_h264")
    await provider.emit(f1)
    assert buf.is_stream_active is True
    assert buf.frames_ingested == 1

    # Captures come from L2 with zero L1 fallback calls
    got = await buf.capture_now(allow_cached=False)
    assert got.capture_backend == "scrcpy_h264"
    assert got.dhash == f1.dhash
    assert l1_calls == 0

    # Disconnect L2 -> immediately falls back to L1 root_screencap_pipe
    provider.set_connected(False)
    got_fb = await buf.capture_now(allow_cached=False)
    assert got_fb.capture_backend == "root_screencap_pipe"
    assert l1_calls == 1
    assert buf.fallback_count == 1

    # Reconnect and emit fresh L2 frame -> automatically resumes L2
    provider.set_connected(True)
    f2 = _make_capture(2, backend="scrcpy_h264")
    await provider.emit(f2)
    got_recovered = await buf.capture_now(allow_cached=True)
    assert got_recovered.capture_backend == "scrcpy_h264"
    assert got_recovered.dhash == f2.dhash
    assert l1_calls == 1

    # Wait past stream_stale_after_sec without new frames -> stale fallback to L1
    await asyncio.sleep(0.15)
    assert buf.is_stream_active is False
    got_stale = await buf.capture_now(allow_cached=False)
    assert got_stale.capture_backend == "root_screencap_pipe"
    assert l1_calls == 2

    await buf.stop_stream()


async def test_wait_for_settle_exits_immediately_on_high_fps_l2_updates() -> None:
    async def _l1_capture() -> ScreenCapture:
        return _make_capture(0, backend="root_screencap_pipe")

    provider = FakeStreamProvider()
    buf = FrameStreamBuffer(
        _l1_capture,
        stream_provider=provider,
        settle_quiet_ms=80,
    )
    await buf.start_stream()

    pre = _make_capture(0)
    mid = _make_capture(1)
    settled = _make_capture(2)
    assert pre.dhash != mid.dhash != settled.dhash

    await provider.emit(pre)

    async def _simulate_animation() -> None:
        await asyncio.sleep(0.025)
        await provider.emit(mid)
        await asyncio.sleep(0.025)
        await provider.emit(settled)
        await asyncio.sleep(0.025)
        await provider.emit(settled)

    anim_task = asyncio.create_task(_simulate_animation())
    t0 = time.monotonic()
    frame, changed = await buf.wait_for_settle(
        previous_dhash=pre.dhash,
        max_wait_ms=1500,
        stable_frames_required=2,
    )
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    await anim_task

    assert changed is True
    assert frame.dhash == settled.dhash
    # Should finish shortly after the 3rd frame (~75ms), far below max_wait_ms (1500ms)
    assert elapsed_ms < 500.0

    # Also test damage-driven quiet settle (single changed frame then encoder stops)
    quiet_frame = _make_capture(4)

    async def _emit_single_change() -> None:
        await asyncio.sleep(0.02)
        await provider.emit(quiet_frame)

    t1 = time.monotonic()
    single_task = asyncio.create_task(_emit_single_change())
    frame2, changed2 = await buf.wait_for_settle(
        previous_dhash=settled.dhash,
        max_wait_ms=1500,
        stable_frames_required=2,
    )
    elapsed2_ms = (time.monotonic() - t1) * 1000.0
    await single_task

    assert changed2 is True
    assert frame2.dhash == quiet_frame.dhash
    assert elapsed2_ms < 500.0
    await buf.stop_stream()


async def test_scrcpy_stream_reconnects_and_adb_driver_falls_back() -> None:
    attempt = 0
    reconnect_gate = asyncio.Event()
    j1 = _make_jpeg_bytes(1)
    j2 = _make_jpeg_bytes(3)

    async def _fake_stream_factory() -> AsyncIterator[bytes]:
        nonlocal attempt
        attempt += 1
        cur = attempt
        if cur == 2:
            # Simulate reconnect outage until the test opens the gate
            await reconnect_gate.wait()

        async def _gen() -> AsyncIterator[bytes]:
            if cur == 1:
                yield j1[: len(j1) // 2]
                await asyncio.sleep(0.01)
                yield j1[len(j1) // 2 :]
                await asyncio.sleep(0.02)
                # Simulate unexpected stream drop
                raise ConnectionResetError("Simulated ADB stream disconnect")
            if cur == 2:
                yield j2
                await asyncio.sleep(5.0)

        return _gen()

    # Mock RootExecutor so L1 fallback works completely offline
    png_bytes = _make_png_bytes(5)

    class OfflineExecutor(RootExecutor):
        def execute(self, action: RootAction, **kwargs) -> CommandResult:
            del kwargs
            if action == RootAction.SCREENCAP_PNG:
                return CommandResult(0, png_bytes, b"")
            return CommandResult(0, b"", b"")

        def run_readonly_adb_query(
            self, query_args: list[str], timeout: float = 10.0
        ) -> CommandResult:
            del timeout
            if query_args == ["shell", "wm", "size"]:
                return CommandResult(0, b"Physical size: 1080x2160\n", b"")
            if query_args == ["shell", "dumpsys", "input"]:
                return CommandResult(0, b"SurfaceOrientation: 0\n", b"")
            return CommandResult(0, b"", b"")

    executor = OfflineExecutor(use_root=True)
    driver = AdbRootDriver(executor=executor, screen_max_dim=640)
    stream = ScrcpyFrameStream(
        executor=executor,
        decode_frame=driver.decode_stream_frame,
        mode="screenrecord",
        reconnect_initial_delay=0.02,
        reconnect_max_delay=0.05,
        stream_factory=_fake_stream_factory,
    )
    driver.frame_buffer.attach_stream(stream)
    driver.frame_buffer._stream_fresh_wait_sec = 0.02

    await driver.start()
    try:
        # Wait for first L2 frame to be decoded
        for _ in range(40):
            if stream.frames_decoded >= 1:
                break
            await asyncio.sleep(0.01)
        assert stream.frames_decoded >= 1

        # Wait until attempt 1 drops and triggers reconnect backoff
        for _ in range(50):
            if stream.reconnect_count >= 1:
                break
            await asyncio.sleep(0.01)
        assert stream.reconnect_count >= 1

        # While attempt 2 is blocked in reconnect outage, stream is disconnected -> L1 fallback
        assert stream.is_connected is False
        fb_screen = await driver.get_screen(allow_cached=False)
        assert fb_screen.capture_backend == "root_screencap_pipe"
        assert driver.frame_buffer.fallback_count >= 1

        # Allow attempt 2 to connect and stream frame j2 -> recovers to screenrecord_h264
        reconnect_gate.set()
        for _ in range(50):
            if stream.frames_decoded >= 2:
                break
            await asyncio.sleep(0.01)
        assert stream.frames_decoded >= 2

        live_screen = await driver.get_screen(allow_cached=True)
        assert live_screen.capture_backend == "screenrecord_h264"
        assert live_screen.physical_width == 1080
        assert live_screen.physical_height == 2160
    finally:
        await driver.stop()


async def test_mobile_vision_hybrid_idle_and_loss(monkeypatch):
    from jarvis.config import JarvisSettings
    from jarvis.executor.mobile_vision import MobileVisionDriver
    from jarvis.executor.root_executor import LocalRootExecutor

    provider = FakeStreamProvider()
    driver = MobileVisionDriver(
        LocalRootExecutor(), JarvisSettings(vision_mode="hybrid"), provider=provider
    )
    driver.idle = 0.06

    async def fallback():
        return _make_capture(1, "root_screencap_pipe")

    monkeypatch.setattr(driver.frame_buffer, "_capture_fn", fallback)
    await driver.start()
    assert not driver.vision_status()["started"]
    assert (await driver.get_screen()).capture_backend == "root_screencap_pipe"
    assert not provider.is_connected
    async with driver.demand():
        assert provider.is_connected
        await provider.emit(_make_capture(2))
        await provider.emit(_make_capture(2))
        assert driver.vision_status()["duplicates"] == 1
        assert driver.vision_status()["keyframes"] == 1
        await provider.emit(_make_capture(3))
        assert driver.vision_status()["keyframes"] == 2
        assert (await driver.get_screen(allow_cached=True)).dhash == _make_capture(3).dhash
        await asyncio.sleep(0.09)
        assert provider.is_connected
        provider.set_connected(False)
        assert (await driver.get_screen()).capture_backend == "root_screencap_pipe"
    await asyncio.sleep(0.09)
    assert not driver.vision_status()["started"]
    assert driver.vision_status()["fallback"] == 1
    assert driver.frame_buffer.latest is None
    await driver.stop()


async def test_mobile_heartbeat_geometry_and_missing_decoder(monkeypatch):
    from jarvis.config import JarvisSettings
    from jarvis.executor.daemon_server import create_local_driver
    from jarvis.executor.mobile_vision import MobileVisionDriver
    from jarvis.executor.root_executor import LocalRootExecutor

    monkeypatch.setattr("jarvis.executor.mobile_vision.shutil.which", lambda _: None)
    driver = create_local_driver(vision=JarvisSettings(vision_mode="stream"))
    assert not driver.vision_status()["available"]
    assert type(create_local_driver(vision=JarvisSettings(vision_mode="snapshot"))) is AdbRootDriver
    provider = FakeStreamProvider()
    driver = MobileVisionDriver(
        LocalRootExecutor(), JarvisSettings(vision_mode="stream"), provider=provider
    )
    async with driver.demand():
        assert provider.is_connected
        f = _make_capture(2)
        await provider.emit(f)
        await provider.emit(f.model_copy(update={"rotation": 90}))
        assert driver.vision_status()["keyframes"] == 2
        driver.frame_buffer._heartbeat = 0.01
        await asyncio.sleep(0.02)
        await provider.emit(f.model_copy(update={"rotation": 90}))
        assert driver.vision_status()["keyframes"] == 3
    await driver.stop()
    assert not provider.is_connected


def test_local_video_uses_only_validated_root_actions():
    from jarvis.executor.root_executor import LocalRootExecutor

    ex = LocalRootExecutor(already_root=False)
    stream = ScrcpyFrameStream(ex, None, sample_mjpeg=True)
    argv = stream.build_producer_argv(1080, 2340)
    assert argv[:2] == ["su", "-c"]
    assert "--time-limit 15" in argv[2] and "read -r -t 15" in argv[2]
    assert "child=$!" in argv[2] and "kill -KILL" in argv[2]
    assert "eval" not in argv[2]

    custom_argv = ex.build_host_argv(
        RootAction.LOCAL_VIDEO_PIPE, width=544, height=1184, time_limit=25
    )
    assert "--time-limit 25" in custom_argv[2] and "read -r -t 25" in custom_argv[2]

    with pytest.raises(RootSecurityError):
        ex.build_host_argv(RootAction.LOCAL_VIDEO_PIPE, width="128;id", height=640)
    with pytest.raises(RootSecurityError):
        ex.build_host_argv(RootAction.LOCAL_VIDEO_PIPE, width=544, height=1184, time_limit=999)


async def test_sample_mjpeg_trailing_edge_flushes_final_settled_frame() -> None:
    """Rate-limited MJPEG sampling must flush the final settled frame when damage stops."""
    from jarvis.executor.root_executor import LocalRootExecutor

    j1 = _make_jpeg_bytes(1)
    j2 = _make_jpeg_bytes(2)
    j3 = _make_jpeg_bytes(4)
    decoded_dhashes: list[str] = []

    async def _decode(data: bytes, backend: str) -> ScreenCapture:
        img = Image.open(io.BytesIO(data)).convert("RGB")
        return ScreenCapture(
            image_base64=base64.b64encode(data).decode("ascii"),
            mime_type="image/jpeg",
            physical_width=1080,
            physical_height=2160,
            scaled_width=img.size[0],
            scaled_height=img.size[1],
            scale_x=img.size[0] / 1080,
            scale_y=img.size[1] / 2160,
            rotation=0,
            dhash=compute_dhash(img),
            capture_backend=backend,
        )

    async def _burst_then_idle_stream() -> AsyncIterator[bytes]:
        async def _gen() -> AsyncIterator[bytes]:
            yield j1
            await asyncio.sleep(0.005)
            yield j2
            await asyncio.sleep(0.005)
            yield j3
            # Screen stops changing; keep stream open without further damage frames
            await asyncio.sleep(2.0)

        return _gen()

    async def _on_frame(frame: ScreenCapture) -> None:
        decoded_dhashes.append(frame.dhash)

    expected_d1 = (await _decode(j1, "screenrecord_h264")).dhash
    expected_d3 = (await _decode(j3, "screenrecord_h264")).dhash

    stream = ScrcpyFrameStream(
        LocalRootExecutor(already_root=False),
        _decode,
        mode="screenrecord",
        max_fps=10,  # 100 ms sample interval
        sample_mjpeg=True,
        stream_factory=_burst_then_idle_stream,
    )
    await stream.start(_on_frame)
    try:
        for _ in range(40):
            if len(decoded_dhashes) >= 2:
                break
            await asyncio.sleep(0.015)
        assert decoded_dhashes == [expected_d1, expected_d3]
    finally:
        await stream.stop()


async def test_mobile_vision_keyframe_filter_toggle_and_settle(monkeypatch) -> None:
    from jarvis.config import JarvisSettings
    from jarvis.executor.mobile_vision import MobileVisionDriver
    from jarvis.executor.root_executor import LocalRootExecutor

    # 1. With keyframe_filter=False, duplicates are kept and on-demand semantics stay intact
    provider_off = FakeStreamProvider(backend="screenrecord_h264")
    driver_off = MobileVisionDriver(
        LocalRootExecutor(),
        JarvisSettings(vision_mode="hybrid", vision_keyframe_filter=False),
        provider=provider_off,
    )
    driver_off.idle = 0.05

    async def _l1_fallback() -> ScreenCapture:
        return _make_capture(0, backend="root_screencap_pipe")

    monkeypatch.setattr(driver_off.frame_buffer, "_capture_fn", _l1_fallback)
    await driver_off.start()
    first = await driver_off.get_screen()
    assert first.capture_backend == "root_screencap_pipe"
    assert driver_off.vision_status()["fallback"] == 0
    assert driver_off.vision_status()["keyframe_filter"] is False

    async with driver_off.demand():
        assert provider_off.is_connected
        await provider_off.emit(_make_capture(2, backend="screenrecord_h264"))
        await provider_off.emit(_make_capture(2, backend="screenrecord_h264"))
        assert driver_off.vision_status()["keyframes"] == 2
        assert driver_off.vision_status()["duplicates"] == 0
    await asyncio.sleep(0.08)
    assert not driver_off.vision_status()["started"]
    assert driver_off.frame_buffer.latest is None
    await driver_off.stop()

    # 2. In hybrid mode with keyframe_filter=True, wait_for_screen_settle triggers L2 immediately
    provider_on = FakeStreamProvider(backend="screenrecord_h264")
    driver_on = MobileVisionDriver(
        LocalRootExecutor(),
        JarvisSettings(vision_mode="hybrid", vision_keyframe_filter=True),
        provider=provider_on,
    )
    driver_on.frame_buffer._settle_quiet_ms = 60
    monkeypatch.setattr(driver_on.frame_buffer, "_capture_fn", _l1_fallback)
    await driver_on.start()
    pre = _make_capture(0, backend="screenrecord_h264")
    settled = _make_capture(4, backend="screenrecord_h264")

    async def _emit_transition() -> None:
        for _ in range(30):
            if provider_on.is_connected:
                break
            await asyncio.sleep(0.005)
        await provider_on.emit(pre)
        await asyncio.sleep(0.015)
        await provider_on.emit(settled)
        await asyncio.sleep(0.015)
        # Duplicate of settled frame should be filtered, letting quiet-settle return promptly
        await provider_on.emit(settled)

    task = asyncio.create_task(_emit_transition())
    frame, changed = await driver_on.wait_for_screen_settle(pre.dhash, max_wait_ms=1000)
    await task
    assert changed is True
    assert frame.dhash == settled.dhash
    status = driver_on.vision_status()
    assert status["keyframe_filter"] is True
    assert status["duplicates"] >= 1
    await driver_on.stop()
