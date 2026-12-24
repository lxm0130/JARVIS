"""Mock / Dry-run DeviceDriver for offline testing, CI, and UI loop simulation."""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from jarvis.executor.base import DeviceDriver
from jarvis.executor.coords import CoordinateMapper
from jarvis.models.actions import ActionResult, AllowedKeyCode, CoordSpace
from jarvis.models.screen import DeviceInfo, ForegroundInfo, ScreenCapture
from jarvis.security.loop_guard import compute_dhash


@dataclass
class MockDeviceState:
    physical_width: int = 1080
    physical_height: int = 2400
    scaled_width: int = 540
    scaled_height: int = 1200
    rotation: int = 0
    package: str = "com.android.launcher3"
    activity: str = ".Launcher"
    screen_label: str = "Home Screen"
    last_text: str = ""
    step_counter: int = 0
    freeze_screen: bool = False
    history: list[dict[str, object]] = field(default_factory=list)


class MockDriver(DeviceDriver):
    """Simulates a Root Android phone completely in memory with rendered synthetic frames."""

    def __init__(self, state: MockDeviceState | None = None) -> None:
        self.state = state or MockDeviceState()

    def _mapper(self) -> CoordinateMapper:
        return CoordinateMapper(
            physical_width=self.state.physical_width,
            physical_height=self.state.physical_height,
            scaled_width=self.state.scaled_width,
            scaled_height=self.state.scaled_height,
            rotation=self.state.rotation,
        )

    def _render_frame(self) -> Image.Image:
        img = Image.new("RGB", (self.state.scaled_width, self.state.scaled_height), color=(24, 28, 36))
        draw = ImageDraw.Draw(img)
        # Draw deterministic visual blocks that change whenever screen state changes
        accent = (
            (50 + self.state.step_counter * 37) % 200 + 40,
            (90 + self.state.step_counter * 53) % 180 + 40,
            210,
        )
        draw.rectangle([20, 40, self.state.scaled_width - 20, 160], fill=accent)
        draw.rectangle(
            [40, 220 + (self.state.step_counter % 6) * 80, self.state.scaled_width - 40, 290 + (self.state.step_counter % 6) * 80],
            fill=(70, 130, 180),
        )
        draw.text((36, 70), f"PKG: {self.state.package}", fill=(255, 255, 255))
        draw.text((36, 105), f"ACT: {self.state.activity}", fill=(240, 240, 240))
        draw.text((36, 135), f"STATE: {self.state.screen_label} #{self.state.step_counter}", fill=(255, 255, 200))
        if self.state.last_text:
            draw.text((40, 190), f"INPUT: {self.state.last_text[:40]}", fill=(180, 255, 180))
        return img

    async def get_screen(self, *, allow_cached: bool = False) -> ScreenCapture:
        del allow_cached
        mapper = self._mapper()
        img = self._render_frame()
        dhash = compute_dhash(img)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        return ScreenCapture(
            image_base64=encoded,
            mime_type="image/jpeg",
            physical_width=mapper.active_width,
            physical_height=mapper.active_height,
            scaled_width=self.state.scaled_width,
            scaled_height=self.state.scaled_height,
            scale_x=mapper.scale_x,
            scale_y=mapper.scale_y,
            rotation=self.state.rotation,
            dhash=dhash,
            capture_backend="mock",
        )

    async def wait_for_screen_settle(
        self,
        previous_dhash: str | None,
        *,
        max_wait_ms: int = 1200,
    ) -> tuple[ScreenCapture, bool]:
        del max_wait_ms
        frame = await self.get_screen()
        changed = previous_dhash is None or frame.dhash != previous_dhash
        return frame, changed

    async def get_foreground(self) -> ForegroundInfo:
        return ForegroundInfo(
            package=self.state.package,
            activity=self.state.activity,
            raw_component=f"{self.state.package}/{self.state.activity}",
        )

    async def tap(
        self,
        x: float,
        y: float,
        *,
        coord_space: CoordSpace = "normalized",
    ) -> ActionResult:
        mapper = self._mapper()
        px, py = mapper.to_physical(x, y, coord_space=coord_space)
        if not self.state.freeze_screen:
            self.state.step_counter += 1
            self.state.screen_label = f"Tapped ({px},{py})"
        self.state.history.append({"action": "tap", "px": px, "py": py})
        return ActionResult(
            ok=True,
            action="tap",
            status="executed",
            message=f"[mock] tapped physical ({px}, {py})",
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
        mapper = self._mapper()
        px1, py1 = mapper.to_physical(x1, y1, coord_space=coord_space)
        px2, py2 = mapper.to_physical(x2, y2, coord_space=coord_space)
        if not self.state.freeze_screen:
            self.state.step_counter += 1
            self.state.screen_label = f"Swiped ({px1},{py1})->({px2},{py2})"
        self.state.history.append(
            {"action": "swipe", "px1": px1, "py1": py1, "px2": px2, "py2": py2, "duration_ms": duration_ms}
        )
        return ActionResult(
            ok=True,
            action="swipe",
            status="executed",
            message=f"[mock] swiped ({px1},{py1}) -> ({px2},{py2}) in {duration_ms}ms",
            details={
                "physical_x1": px1,
                "physical_y1": py1,
                "physical_x2": px2,
                "physical_y2": py2,
                "duration_ms": duration_ms,
            },
        )

    async def input_text(self, text: str) -> ActionResult:
        if not self.state.freeze_screen:
            self.state.step_counter += 1
            self.state.last_text = text
            self.state.screen_label = f"Typed '{text[:18]}'"
        self.state.history.append({"action": "input_text", "text": text})
        return ActionResult(
            ok=True,
            action="input_text",
            status="executed",
            message=f"[mock] input text ({len(text)} chars)",
            details={"length": len(text)},
        )

    async def keyevent(self, code: AllowedKeyCode) -> ActionResult:
        if not self.state.freeze_screen:
            self.state.step_counter += 1
            if code == AllowedKeyCode.HOME:
                self.state.package = "com.android.launcher3"
                self.state.activity = ".Launcher"
                self.state.screen_label = "Home Screen"
            else:
                self.state.screen_label = f"Key {code.value}"
        self.state.history.append({"action": "keyevent", "code": code.value})
        return ActionResult(
            ok=True,
            action="keyevent",
            status="executed",
            message=f"[mock] keyevent {code.value} ({code.android_code})",
            details={"key": code.value, "android_code": code.android_code},
        )

    async def start_activity(self, component_or_uri: str) -> ActionResult:
        if not self.state.freeze_screen:
            self.state.step_counter += 1
            if "://" in component_or_uri:
                self.state.package = "com.mock.deeplink"
                self.state.activity = ".DeepLinkActivity"
            elif "/" in component_or_uri:
                pkg, act = component_or_uri.split("/", 1)
                self.state.package = pkg
                self.state.activity = act
            else:
                self.state.package = component_or_uri
                self.state.activity = ".MainActivity"
            self.state.screen_label = f"Opened {component_or_uri[:24]}"
        self.state.history.append({"action": "start_activity", "target": component_or_uri})
        return ActionResult(
            ok=True,
            action="start_activity",
            status="executed",
            message=f"[mock] started {component_or_uri}",
            details={"target": component_or_uri},
        )

    async def get_device_info(self) -> DeviceInfo:
        return DeviceInfo(
            serial="mock-device-001",
            model="JARVIS Mock Phone",
            android_version="14",
            api_level=34,
            physical_width=self.state.physical_width,
            physical_height=self.state.physical_height,
            rotation=self.state.rotation,
            root_available=True,
            selinux_mode="Enforcing",
        )
