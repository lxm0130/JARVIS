"""Lightweight on-device REST daemon server matching `OnDeviceDaemonDriver`.

Eliminates wireless ADB port 5555 for long-term stealth and stability by running directly
on the rooted Android phone (Termux or Magisk), bound strictly to the phone's Tailscale IP
with constant-time Bearer Token authentication and the exact `RootExecutor` command whitelist.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal, cast

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp

from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.base import DeviceDriver
from jarvis.executor.coords import CoordinateOutOfBoundsError
from jarvis.executor.mobile_vision import MobileVisionDriver
from jarvis.executor.mock_driver import MockDriver
from jarvis.executor.root_executor import LocalRootExecutor, RootSecurityError
from jarvis.mcp_server.auth import BearerAuthMiddleware, validate_network_binding
from jarvis.models.actions import ActionResult, AllowedKeyCode, CoordSpace

_VALID_COORD_SPACES = {"normalized", "physical", "scaled"}


def _parse_coord_space(raw: Any) -> CoordSpace:
    val = str(raw or "normalized").strip().lower()
    if val not in _VALID_COORD_SPACES:
        raise ValueError(f"Unsupported coord_space: {raw!r}")
    return cast(CoordSpace, val)


def _parse_keycode(raw: Any) -> AllowedKeyCode:
    if isinstance(raw, AllowedKeyCode):
        return raw
    text = str(raw or "").strip().upper()
    try:
        return AllowedKeyCode(text)
    except ValueError as exc:
        raise ValueError(f"Keycode '{raw}' is not in AllowedKeyCode whitelist") from exc


def build_daemon_app(
    driver: DeviceDriver,
    *,
    auth_token: str = "",
    host: str = "127.0.0.1",
) -> ASGIApp:
    """Build the authenticated on-device REST ASGI app matching `OnDeviceDaemonDriver`."""
    validate_network_binding(host, auth_token)

    async def health(_: Request) -> JSONResponse:
        status = (
            driver.vision_status()
            if isinstance(driver, MobileVisionDriver)
            else {"mode": "snapshot"}
        )
        return JSONResponse(
            {
                "ok": True,
                "service": "jarvis-device-daemon",
                "mode": "on_device",
                "vision": status,
            }
        )

    async def get_screen(request: Request) -> JSONResponse:
        allow_cached = request.query_params.get("allow_cached", "false").lower() == "true"
        frame = await driver.get_screen(allow_cached=allow_cached)
        return JSONResponse(frame.model_dump())

    async def post_screen_settle(request: Request) -> JSONResponse:
        body = await request.json()
        prev_dhash = body.get("previous_dhash")
        prev_str = str(prev_dhash) if prev_dhash else None
        raw_wait = int(body.get("max_wait_ms", 1200))
        max_wait_ms = max(100, min(5000, raw_wait))
        frame, changed = await driver.wait_for_screen_settle(prev_str, max_wait_ms=max_wait_ms)
        return JSONResponse({"frame": frame.model_dump(), "changed": changed})

    async def get_foreground(_: Request) -> JSONResponse:
        fg = await driver.get_foreground()
        return JSONResponse(fg.model_dump())

    async def post_tap(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            x = float(body["x"])
            y = float(body["y"])
            coord_space = _parse_coord_space(body.get("coord_space", "normalized"))
            result = await driver.tap(x, y, coord_space=coord_space)
        except (KeyError, TypeError, ValueError, CoordinateOutOfBoundsError, RootSecurityError) as exc:
            result = ActionResult(ok=False, action="tap", status="blocked", message=str(exc))
        return JSONResponse(result.model_dump())

    async def post_swipe(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            x1 = float(body["x1"])
            y1 = float(body["y1"])
            x2 = float(body["x2"])
            y2 = float(body["y2"])
            duration_ms = int(body.get("duration_ms", 300))
            if not (50 <= duration_ms <= 3000):
                raise ValueError(f"duration_ms must be in [50, 3000], got {duration_ms}")
            coord_space = _parse_coord_space(body.get("coord_space", "normalized"))
            result = await driver.swipe(
                x1, y1, x2, y2, duration_ms=duration_ms, coord_space=coord_space
            )
        except (KeyError, TypeError, ValueError, CoordinateOutOfBoundsError, RootSecurityError) as exc:
            result = ActionResult(ok=False, action="swipe", status="blocked", message=str(exc))
        return JSONResponse(result.model_dump())

    async def post_input_text(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            text = str(body.get("text", ""))
            if not text:
                raise ValueError("text must be non-empty")
            result = await driver.input_text(text)
        except (ValueError, RootSecurityError) as exc:
            result = ActionResult(ok=False, action="input_text", status="blocked", message=str(exc))
        return JSONResponse(result.model_dump())

    async def post_keyevent(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            code = _parse_keycode(body.get("code"))
            result = await driver.keyevent(code)
        except (ValueError, RootSecurityError) as exc:
            result = ActionResult(ok=False, action="keyevent", status="blocked", message=str(exc))
        return JSONResponse(result.model_dump())

    async def post_start_activity(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            target = str(body.get("component_or_uri", "")).strip()
            if not target:
                raise ValueError("component_or_uri is required")
            result = await driver.start_activity(target)
        except (ValueError, RootSecurityError) as exc:
            result = ActionResult(
                ok=False, action="start_activity", status="blocked", message=str(exc)
            )
        return JSONResponse(result.model_dump())

    async def get_device_info(_: Request) -> JSONResponse:
        info = await driver.get_device_info()
        return JSONResponse(info.model_dump())

    @asynccontextmanager
    async def _lifespan(_: Starlette) -> AsyncIterator[None]:
        await driver.start()
        try:
            yield
        finally:
            await driver.stop()

    routes = [
        Route("/v1/health", health, methods=["GET"]),
        Route("/v1/screen", get_screen, methods=["GET"]),
        Route("/v1/screen/settle", post_screen_settle, methods=["POST"]),
        Route("/v1/foreground", get_foreground, methods=["GET"]),
        Route("/v1/tap", post_tap, methods=["POST"]),
        Route("/v1/swipe", post_swipe, methods=["POST"]),
        Route("/v1/input_text", post_input_text, methods=["POST"]),
        Route("/v1/keyevent", post_keyevent, methods=["POST"]),
        Route("/v1/start_activity", post_start_activity, methods=["POST"]),
        Route("/v1/device_info", get_device_info, methods=["GET"]),
    ]

    app: ASGIApp = Starlette(routes=routes, lifespan=_lifespan)
    if auth_token:
        app = BearerAuthMiddleware(app, expected_token=auth_token)
    return app


def create_local_driver(
    *,
    mode: Literal["local", "mock"] = "local",
    use_root: bool = True,
    already_root: bool | None = None,
    su_path: str = "su",
    screen_max_dim: int = 1280,
    screen_quality: int = 80,
    min_dhash_diff: int = 3,
    vision: JarvisSettings | None = None,
) -> DeviceDriver:
    """Create a local on-device Root driver (no ADB) or Mock driver for daemon testing."""
    if mode == "mock":
        return MockDriver()
    executor = LocalRootExecutor(
        use_root=use_root,
        already_root=already_root,
        su_path=su_path,
    )
    if vision and vision.vision_mode != "snapshot":
        return MobileVisionDriver(
            executor,
            vision,
            screen_max_dim=screen_max_dim,
            screen_quality=screen_quality,
            prefer_silent_capture=use_root,
            min_dhash_diff=vision.min_dhash_diff,
        )
    return AdbRootDriver(
        executor=executor,
        screen_max_dim=screen_max_dim,
        screen_quality=screen_quality,
        prefer_silent_capture=use_root,
        min_dhash_diff=min_dhash_diff,
    )


def run_daemon_server(
    *,
    host: str = "127.0.0.1",
    port: int = 9009,
    auth_token: str = "",
    vision: JarvisSettings | None = None,
    driver_mode: Literal["local", "mock"] = "local",
    use_root: bool = True,
    screen_max_dim: int = 1280,
    screen_quality: int = 80,
) -> None:
    """Run the on-device atomic control daemon over HTTP (intended for Tailscale IP binding)."""
    driver = create_local_driver(
        vision=vision,
        mode=driver_mode,
        use_root=use_root,
        screen_max_dim=screen_max_dim,
        screen_quality=screen_quality,
    )
    app = build_daemon_app(driver, auth_token=auth_token, host=host)
    uvicorn.run(app, host=host, port=port, log_level="info")
