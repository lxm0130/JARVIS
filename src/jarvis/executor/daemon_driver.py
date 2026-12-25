"""On-device lightweight daemon driver (for LAN / Tailscale direct control without PC ADB)."""

from __future__ import annotations

import httpx

from jarvis.executor.base import DeviceDriver
from jarvis.models.actions import ActionResult, AllowedKeyCode, CoordSpace
from jarvis.models.screen import DeviceInfo, ForegroundInfo, ScreenCapture


class OnDeviceDaemonDriver(DeviceDriver):
    """HTTP client adapter talking to an on-device lightweight Root daemon over LAN/Tailscale.

    This decouples the MCP Server from ADB once you deploy the lightweight atomic daemon directly
    on the rooted Android device (e.g., inside Termux or a native Magisk-launched local binary
    bound to the Tailscale interface).
    """

    def __init__(
        self,
        base_url: str,
        token: str = "",
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.timeout = timeout
        self._transport = transport

    async def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=self.headers,
            timeout=self.timeout,
            transport=self._transport,
        ) as client:
            resp = await client.request(method, path, json=payload)
            resp.raise_for_status()
            return resp.json()

    async def get_screen(self, *, allow_cached: bool = False) -> ScreenCapture:
        data = await self._request("GET", f"/v1/screen?allow_cached={str(allow_cached).lower()}")
        return ScreenCapture.model_validate(data)

    async def wait_for_screen_settle(
        self,
        previous_dhash: str | None,
        *,
        max_wait_ms: int = 1200,
    ) -> tuple[ScreenCapture, bool]:
        data = await self._request(
            "POST",
            "/v1/screen/settle",
            {"previous_dhash": previous_dhash, "max_wait_ms": max_wait_ms},
        )
        return ScreenCapture.model_validate(data["frame"]), bool(data.get("changed", True))

    async def get_foreground(self) -> ForegroundInfo:
        data = await self._request("GET", "/v1/foreground")
        return ForegroundInfo.model_validate(data)

    async def tap(self, x: float, y: float, *, coord_space: CoordSpace = "normalized") -> ActionResult:
        data = await self._request("POST", "/v1/tap", {"x": x, "y": y, "coord_space": coord_space})
        return ActionResult.model_validate(data)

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
        data = await self._request(
            "POST",
            "/v1/swipe",
            {
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "duration_ms": duration_ms,
                "coord_space": coord_space,
            },
        )
        return ActionResult.model_validate(data)

    async def input_text(self, text: str) -> ActionResult:
        data = await self._request("POST", "/v1/input_text", {"text": text})
        return ActionResult.model_validate(data)

    async def keyevent(self, code: AllowedKeyCode) -> ActionResult:
        data = await self._request("POST", "/v1/keyevent", {"code": code.value})
        return ActionResult.model_validate(data)

    async def start_activity(self, component_or_uri: str) -> ActionResult:
        data = await self._request("POST", "/v1/start_activity", {"component_or_uri": component_or_uri})
        return ActionResult.model_validate(data)

    async def get_device_info(self) -> DeviceInfo:
        data = await self._request("GET", "/v1/device_info")
        return DeviceInfo.model_validate(data)

    async def get_vision_status(self) -> dict:
        return await self._request("GET", "/v1/vision")

    async def update_vision_config(self, payload: dict) -> dict:
        return await self._request("POST", "/v1/vision/config", payload)

    async def stop_vision_capture(self) -> dict:
        return await self._request("POST", "/v1/vision/stop")

    async def reset_vision_config(self) -> dict:
        return await self._request("POST", "/v1/vision/reset")
