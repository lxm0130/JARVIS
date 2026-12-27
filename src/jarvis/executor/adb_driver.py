"""ADB + RootExecutor DeviceDriver for local USB and remote LAN/Tailscale ADB debugging."""

from __future__ import annotations

import asyncio
import base64
import io
import re

from PIL import Image

from jarvis.executor.base import DeviceDriver
from jarvis.executor.coords import CoordinateMapper
from jarvis.executor.frame_stream import FrameStreamBuffer, FrameStreamProvider
from jarvis.executor.root_executor import LocalRootExecutor, RootAction, RootExecutor
from jarvis.models.actions import ActionResult, AllowedKeyCode, CoordSpace
from jarvis.models.screen import DeviceInfo, ForegroundInfo, ScreenCapture
from jarvis.security.loop_guard import compute_dhash

_WM_SIZE_RE = re.compile(r"(?:Override|Physical)\s+size:\s*(\d+)x(\d+)")
_ROTATION_RE = re.compile(r"SurfaceOrientation:\s*(\d)")
_TOP_ACTIVITY_PATTERNS = [
    re.compile(r"topResumedActivity=ActivityRecord\{[^\s]+\s+\w+\s+([a-zA-Z0-9_.]+/[^\s}]+)"),
    re.compile(r"mResumedActivity:\s*ActivityRecord\{[^\s]+\s+\w+\s+([a-zA-Z0-9_.]+/[^\s}]+)"),
    re.compile(r"ResumedActivity:\s*ActivityRecord\{[^\s]+\s+\w+\s+([a-zA-Z0-9_.]+/[^\s}]+)"),
]
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def needs_clipboard(text: str) -> bool:
    # Android input text interprets literal "%s" as a space.
    return "%s" in text or not text.isascii() or not text.isprintable() or any(c in "`$;|&<>" for c in text)


class AdbRootDriver(DeviceDriver):
    """Drives a Rooted Android device over ADB via whitelisted RootExecutor commands."""

    def __init__(
        self,
        executor: RootExecutor,
        *,
        screen_max_dim: int = 1280,
        screen_quality: int = 80,
        prefer_silent_capture: bool = True,
        min_dhash_diff: int = 3,
        stream_provider: FrameStreamProvider | None = None,
    ) -> None:
        self.executor = executor
        self._clipboard_lock = asyncio.Lock()
        self.screen_max_dim = screen_max_dim
        self.screen_quality = screen_quality
        self.prefer_silent_capture = prefer_silent_capture
        self._last_mapper: CoordinateMapper | None = None
        self._cached_display: tuple[int, int, int] | None = None
        self.frame_buffer = FrameStreamBuffer(
            self._capture_frame_uncached,
            stream_provider=stream_provider,
            min_dhash_diff=min_dhash_diff,
        )

    async def _run_sync(self, fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    def _probe_display_sync(self) -> tuple[int, int, int]:
        """Return (physical_width, physical_height, rotation_degrees)."""
        size_res = self.executor.run_readonly_adb_query(["shell", "wm", "size"])
        matches = _WM_SIZE_RE.findall(size_res.stdout_text)
        if not matches:
            raise RuntimeError(f"Unable to query screen size via adb wm size: {size_res.stderr_text or size_res.stdout_text}")
        # Prefer Override size if present (last match in `wm size` output)
        w, h = int(matches[-1][0]), int(matches[-1][1])

        rot_res = self.executor.run_readonly_adb_query(["shell", "dumpsys", "input"])
        rot_match = _ROTATION_RE.search(rot_res.stdout_text)
        rotation = (int(rot_match.group(1)) * 90) % 360 if rot_match else 0
        return w, h, rotation

    def _capture_raw_png_sync(self) -> tuple[bytes, str]:
        """Capture PNG directly to memory (no SD card writes). Prefers root pipe, falls back to adb."""
        if self.prefer_silent_capture and self.executor.use_root:
            res = self.executor.execute(RootAction.SCREENCAP_PNG, binary_stdout=True)
            if res.returncode == 0 and res.stdout.startswith(_PNG_SIG):
                return res.stdout, "root_screencap_pipe"

        res = self.executor.execute(
            RootAction.SCREENCAP_PNG,
            binary_stdout=True,
            force_no_root=True,
        )
        if res.returncode != 0 or not res.stdout.startswith(_PNG_SIG):
            raise RuntimeError(
                f"Screen capture failed (rc={res.returncode}): {res.stderr_text or 'invalid PNG payload'}"
            )
        return res.stdout, "adb_screencap_pipe"

    def _build_screen_capture(
        self,
        image: Image.Image,
        *,
        backend: str,
        rotation: int,
        physical_size: tuple[int, int] | None = None,
        prebuilt_jpeg: bytes | None = None,
    ) -> ScreenCapture:
        img_w, img_h = image.size
        phys_w, phys_h = physical_size if physical_size is not None else (img_w, img_h)

        # Scale proportionally to fit within screen_max_dim for fast VLM ingestion
        max_side = max(img_w, img_h)
        if max_side > self.screen_max_dim:
            ratio = self.screen_max_dim / float(max_side)
            scaled_w = max(1, round(img_w * ratio))
            scaled_h = max(1, round(img_h * ratio))
            resized = image.resize((scaled_w, scaled_h), Image.Resampling.LANCZOS)
            jpeg_bytes = None
        else:
            scaled_w, scaled_h = img_w, img_h
            resized = image
            jpeg_bytes = prebuilt_jpeg

        dhash = compute_dhash(resized)
        if jpeg_bytes is None:
            out = io.BytesIO()
            resized.save(out, format="JPEG", quality=self.screen_quality, optimize=True)
            jpeg_bytes = out.getvalue()
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")

        # Note: screencap/stream frames already match active display orientation, so pass rotation=0 to mapper
        mapper = CoordinateMapper(
            physical_width=phys_w,
            physical_height=phys_h,
            scaled_width=scaled_w,
            scaled_height=scaled_h,
            rotation=0,
        )
        self._last_mapper = mapper

        return ScreenCapture(
            image_base64=b64,
            mime_type="image/jpeg",
            physical_width=phys_w,
            physical_height=phys_h,
            scaled_width=scaled_w,
            scaled_height=scaled_h,
            scale_x=mapper.scale_x,
            scale_y=mapper.scale_y,
            rotation=rotation,
            dhash=dhash,
            capture_backend=backend,
        )

    async def _probe_active_display_cached(self) -> tuple[int, int, int]:
        if self._cached_display is None:
            w, h, rotation = await self._run_sync(self._probe_display_sync)
            self._cached_display = (w, h, rotation)
        return self._cached_display

    async def probe_display_size(self) -> tuple[int, int]:
        w, h, rotation = await self._probe_active_display_cached()
        return (h, w) if rotation in (90, 270) else (w, h)

    async def decode_stream_frame(self, encoded_image: bytes, backend: str) -> ScreenCapture:
        """Decode an L2 stream JPEG/PNG frame into a `ScreenCapture` mapped to physical display dims."""
        image = Image.open(io.BytesIO(encoded_image)).convert("RGB")
        if self._cached_display is not None:
            w, h, rotation = self._cached_display
            phys_w, phys_h = (h, w) if rotation in (90, 270) else (w, h)
            # Match orientation if stream rotated relative to cached portrait/landscape dimensions
            if (image.size[0] > image.size[1]) != (phys_w > phys_h):
                phys_w, phys_h = phys_h, phys_w
        else:
            phys_w, phys_h = image.size
            rotation = 0
        is_jpeg = encoded_image.startswith(b"\xff\xd8")
        return self._build_screen_capture(
            image,
            backend=backend,
            rotation=rotation,
            physical_size=(phys_w, phys_h),
            prebuilt_jpeg=encoded_image if is_jpeg else None,
        )

    async def _capture_frame_uncached(self) -> ScreenCapture:
        png_bytes, backend = await self._run_sync(self._capture_raw_png_sync)
        image = Image.open(io.BytesIO(png_bytes)).convert("RGB")

        # Reuse cached display rotation when orientation is unchanged to save ~100ms of ADB round-trips
        if self._cached_display is not None:
            cw, ch, rotation = self._cached_display
            cached_active = (ch, cw) if rotation in (90, 270) else (cw, ch)
            if (image.size[0] > image.size[1]) != (cached_active[0] > cached_active[1]):
                w, h, rotation = await self._run_sync(self._probe_display_sync)
                self._cached_display = (w, h, rotation)
        else:
            w, h, rotation = await self._run_sync(self._probe_display_sync)
            self._cached_display = (w, h, rotation)

        return self._build_screen_capture(image, backend=backend, rotation=rotation)

    async def start(self) -> None:
        if self.frame_buffer.stream_provider is not None:
            try:
                await self._probe_active_display_cached()
            except Exception:
                pass
            await self.frame_buffer.start_stream()

    async def stop(self) -> None:
        await self.frame_buffer.stop_stream()

    async def _ensure_mapper(self) -> CoordinateMapper:
        if self._last_mapper is not None:
            return self._last_mapper
        w, h, rotation = await self._run_sync(self._probe_display_sync)
        active_w, active_h = (h, w) if rotation in (90, 270) else (w, h)
        mapper = CoordinateMapper(
            physical_width=active_w,
            physical_height=active_h,
            scaled_width=active_w,
            scaled_height=active_h,
            rotation=0,
        )
        self._last_mapper = mapper
        return mapper

    async def get_screen(self, *, allow_cached: bool = False) -> ScreenCapture:
        return await self.frame_buffer.capture_now(allow_cached=allow_cached)

    async def wait_for_screen_settle(
        self,
        previous_dhash: str | None,
        *,
        max_wait_ms: int = 1200,
    ) -> tuple[ScreenCapture, bool]:
        return await self.frame_buffer.wait_for_settle(previous_dhash, max_wait_ms=max_wait_ms)

    async def get_foreground(self) -> ForegroundInfo:
        if isinstance(self.executor, LocalRootExecutor):
            # A resumed Activity can remain behind the lock screen or notification shade.
            res = await self._run_sync(self.executor.execute, RootAction.FOCUSED_WINDOW)
            status = res.stdout_text
            if res.returncode or re.search(
                r"isKeyguardShowing=true|mDreamingLockscreen=true|mScreenOnFully=false", status
            ):
                return ForegroundInfo()
            match = re.search(r"mCurrentFocus=Window\{\S+\s+u\d+\s+([\w.]+)/([\w.$]+)\}", status)
            if not match:
                return ForegroundInfo()
            pkg, act = match.groups()
            return ForegroundInfo(package=pkg, activity=act, raw_component=f"{pkg}/{act}")
        res = await self._run_sync(
            self.executor.execute,
            RootAction.DUMPSYS_TOP_ACTIVITY,
            force_no_root=not self.executor.use_root,
        )
        text = res.stdout_text
        for pattern in _TOP_ACTIVITY_PATTERNS:
            m = pattern.search(text)
            if m:
                raw = m.group(1)
                pkg, act = raw.split("/", 1) if "/" in raw else (raw, "unknown")
                return ForegroundInfo(package=pkg, activity=act, raw_component=raw)
        return ForegroundInfo(package="unknown", activity="unknown", raw_component="")

    async def tap(
        self,
        x: float,
        y: float,
        *,
        coord_space: CoordSpace = "normalized",
    ) -> ActionResult:
        mapper = await self._ensure_mapper()
        px, py = mapper.to_physical(x, y, coord_space=coord_space)
        res = await self._run_sync(self.executor.execute, RootAction.INPUT_TAP, x=px, y=py)
        ok = res.returncode == 0
        return ActionResult(
            ok=ok,
            action="tap",
            status="executed" if ok else "error",
            message=f"Tapped ({px}, {py})" if ok else f"Tap failed: {res.stderr_text}",
            details={"physical_x": px, "physical_y": py, "coord_space": coord_space},
        )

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
        mapper = await self._ensure_mapper()
        px1, py1 = mapper.to_physical(x1, y1, coord_space=coord_space)
        px2, py2 = mapper.to_physical(x2, y2, coord_space=coord_space)
        res = await self._run_sync(
            self.executor.execute,
            RootAction.INPUT_SWIPE,
            x1=px1,
            y1=py1,
            x2=px2,
            y2=py2,
            duration_ms=duration_ms,
        )
        ok = res.returncode == 0
        return ActionResult(
            ok=ok,
            action="swipe",
            status="executed" if ok else "error",
            message=(
                f"Swiped ({px1},{py1})->({px2},{py2}) in {duration_ms}ms"
                if ok
                else f"Swipe failed: {res.stderr_text}"
            ),
            details={
                "physical_x1": px1,
                "physical_y1": py1,
                "physical_x2": px2,
                "physical_y2": py2,
                "duration_ms": duration_ms,
            },
        )

    async def input_text(self, text: str) -> ActionResult:
        is_ascii = not needs_clipboard(text)
        if is_ascii:
            res = await self._run_sync(self.executor.execute, RootAction.INPUT_ASCII_TEXT, text=text)
            ok = res.returncode == 0
            return ActionResult(
                ok=ok,
                action="input_text",
                status="executed" if ok else "error",
                message=f"Typed ASCII text ({len(text)} chars)" if ok else f"Input failed: {res.stderr_text}",
                details={"method": "input_text", "length": len(text)},
            )

        if not text or len(text) > 500 or re.search(r"[\x00-\x1f\x7f-\x9f]", text):
            return ActionResult(ok=False, action="input_text", status="blocked", message="Invalid text")
        async with self._clipboard_lock:
            return await self._paste_unicode(text)

    async def _paste_unicode(self, text: str) -> ActionResult:
        def failure(message: str) -> ActionResult:
            return ActionResult(ok=False, action="input_text", status="error", message=message)

        before = await self.get_foreground()
        if before.package in ("", "unknown") or before.activity in ("", "unknown"):
            return failure("Unknown target; clipboard not modified")
        local = isinstance(self.executor, LocalRootExecutor)
        action = RootAction.WRITE_OVERLAY_CLIP if local else RootAction.SET_CLIPBOARD_TEXT
        clip_res = await self._run_sync(self.executor.execute, action, text=text)
        if local:
            acknowledged = re.search(r"(?m)^Broadcast completed: result=2052\s*$", clip_res.stdout_text)
        else:
            acknowledged = not clip_res.stdout_text and not clip_res.stderr_text
        if clip_res.returncode != 0 or not acknowledged:
            return failure("Clipboard write unconfirmed; no paste. Termux requires capsule 0.5.2+.")
        current = await self.get_foreground()
        if (current.package, current.activity) != (before.package, before.activity):
            return failure("Target changed; paste cancelled")
        paste_res = await self._run_sync(
            self.executor.execute,
            RootAction.INPUT_KEYEVENT,
            code=AllowedKeyCode.PASTE,
        )
        ok = paste_res.returncode == 0
        return ActionResult(
            ok=ok,
            action="input_text",
            status="executed" if ok else "error",
            message=(
                f"Paste requested ({len(text)} chars); verify the field before continuing"
                if ok
                else "Paste failed"
            ),
            details={"method": "clipboard_paste", "length": len(text)},
        )

    async def keyevent(self, code: AllowedKeyCode) -> ActionResult:
        res = await self._run_sync(self.executor.execute, RootAction.INPUT_KEYEVENT, code=code)
        ok = res.returncode == 0
        return ActionResult(
            ok=ok,
            action="keyevent",
            status="executed" if ok else "error",
            message=f"Dispatched keyevent {code.value}" if ok else f"Keyevent failed: {res.stderr_text}",
            details={"key": code.value, "android_code": code.android_code},
        )

    async def start_activity(self, component_or_uri: str) -> ActionResult:
        target = component_or_uri.strip()
        if "://" in target:
            res = await self._run_sync(self.executor.execute, RootAction.START_ACTIVITY_URI, uri=target)
            mode = "uri"
        elif "/" in target:
            res = await self._run_sync(
                self.executor.execute, RootAction.START_ACTIVITY_COMPONENT, component=target
            )
            mode = "component"
        else:
            # Prefer Android 11-16 reliable launcher resolution + am start -n over legacy monkey
            resolved = await self._run_sync(
                self.executor.execute, RootAction.RESOLVE_LAUNCHER, package=target, force_no_root=True
            )
            lines = [ln.strip() for ln in resolved.stdout_text.splitlines() if "/" in ln]
            if resolved.returncode == 0 and lines:
                res = await self._run_sync(
                    self.executor.execute, RootAction.START_ACTIVITY_COMPONENT, component=lines[-1]
                )
            else:
                res = await self._run_sync(self.executor.execute, RootAction.LAUNCH_PACKAGE, package=target)
            mode = "package"

        ok = res.returncode == 0 and "Error:" not in res.stdout_text
        return ActionResult(
            ok=ok,
            action="start_activity",
            status="executed" if ok else "error",
            message=(
                f"Started activity ({mode}): {target}"
                if ok
                else f"start_activity failed: {res.stderr_text or res.stdout_text}"
            ),
            details={"mode": mode, "target": target},
        )

    async def get_device_info(self) -> DeviceInfo:
        model = (await self._run_sync(self.executor.run_readonly_adb_query, ["shell", "getprop", "ro.product.model"])).stdout_text
        android_ver = (
            await self._run_sync(
                self.executor.run_readonly_adb_query, ["shell", "getprop", "ro.build.version.release"]
            )
        ).stdout_text
        sdk_text = (
            await self._run_sync(
                self.executor.run_readonly_adb_query, ["shell", "getprop", "ro.build.version.sdk"]
            )
        ).stdout_text
        api_level = int(sdk_text) if sdk_text.isdigit() else 0

        w, h, rotation = await self._run_sync(self._probe_display_sync)

        root_res = await self._run_sync(self.executor.execute, RootAction.CHECK_ROOT_ID)
        root_ok = root_res.returncode == 0 and "uid=0" in root_res.stdout_text

        selinux_res = await self._run_sync(
            self.executor.execute, RootAction.GET_SELINUX_MODE, force_no_root=not root_ok
        )
        selinux = selinux_res.stdout_text if selinux_res.returncode == 0 else "unknown"

        return DeviceInfo(
            serial=self.executor.serial or "default",
            model=model or "unknown",
            android_version=android_ver or "unknown",
            api_level=api_level,
            physical_width=w,
            physical_height=h,
            rotation=rotation,
            root_available=root_ok,
            selinux_mode=selinux,
        )
