"""Lightweight on-device REST daemon server matching `OnDeviceDaemonDriver`.

Eliminates wireless ADB port 5555 for long-term stealth and stability by running directly
on the rooted Android phone (Termux or Magisk), bound strictly to the phone's loopback or
Tailscale IP with constant-time Bearer Token authentication and the exact `RootExecutor` whitelist.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal, cast

import uvicorn
from pydantic import ValidationError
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
from jarvis.executor.vision_config import (
    RECOMMENDED_VISION_DEFAULTS,
    PhoneVisionStore,
    VisionEngineConfig,
)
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


def _driver_vision_status(
    drv: DeviceDriver,
    base_settings: JarvisSettings,
) -> dict[str, Any]:
    if isinstance(drv, MobileVisionDriver):
        return drv.vision_status()
    if isinstance(drv, AdbRootDriver):
        buf = drv.frame_buffer
        cfg = VisionEngineConfig.from_settings(
            base_settings.model_copy(
                update={
                    "vision_mode": "snapshot",
                    "screen_max_dim": drv.screen_max_dim,
                    "screen_quality": drv.screen_quality,
                }
            )
        )
        return {
            "mode": "snapshot",
            "actual_source": "L1" if buf.last_frame_age_ms is not None else "idle",
            "available": False,
            "started": False,
            "live": False,
            "keyframe_filter": base_settings.vision_keyframe_filter,
            "keyframes": buf.frames_ingested,
            "duplicates": buf.duplicates,
            "fallback": buf.fallback_count,
            "recent_keyframes_1m": buf.recent_keyframes_1m,
            "recent_duplicates_1m": buf.recent_duplicates_1m,
            "last_frame_age_ms": buf.last_frame_age_ms,
            "degrade_reason": "",
            "fallback_always_on": True,
            "config": cfg.model_dump(),
        }
    cfg = VisionEngineConfig.from_settings(base_settings.model_copy(update={"vision_mode": "snapshot"}))
    return {
        "mode": "snapshot",
        "actual_source": "idle",
        "available": False,
        "started": False,
        "live": False,
        "keyframe_filter": cfg.keyframe_filter,
        "keyframes": 0,
        "duplicates": 0,
        "fallback": 0,
        "recent_keyframes_1m": 0,
        "recent_duplicates_1m": 0,
        "last_frame_age_ms": None,
        "degrade_reason": "",
        "fallback_always_on": True,
        "config": cfg.model_dump(),
    }


def build_daemon_app(
    driver: DeviceDriver,
    *,
    auth_token: str = "",
    host: str = "127.0.0.1",
    vision_settings: JarvisSettings | None = None,
    vision_store: PhoneVisionStore | None = None,
) -> ASGIApp:
    """Build the authenticated on-device REST ASGI app matching `OnDeviceDaemonDriver`."""
    validate_network_binding(host, auth_token)

    active_driver: list[DeviceDriver] = [driver]
    base_settings = vision_settings or JarvisSettings(_env_file=None)
    reconfig_lock = asyncio.Lock()
    inflight_ops = 0
    ops_idle = asyncio.Event()
    ops_idle.set()

    @asynccontextmanager
    async def _track_op() -> AsyncIterator[DeviceDriver]:
        nonlocal inflight_ops
        # Wait if a vision hot-reconfiguration is currently swapping drivers
        async with reconfig_lock:
            drv = active_driver[0]
            inflight_ops += 1
            ops_idle.clear()
        try:
            yield drv
        finally:
            inflight_ops -= 1
            if inflight_ops == 0:
                ops_idle.set()

    async def _apply_vision_config(new_cfg: VisionEngineConfig) -> dict[str, Any]:
        nonlocal base_settings
        async with reconfig_lock:
            try:
                await asyncio.wait_for(ops_idle.wait(), timeout=5.0)
            except asyncio.TimeoutError as exc:
                raise RuntimeError("Active device operation did not finish before applying vision config") from exc

            drv = active_driver[0]
            if isinstance(drv, MobileVisionDriver):
                return await drv.apply_vision_config(
                    new_cfg, persist=vision_store.save if vision_store is not None else None
                )

            if isinstance(drv, AdbRootDriver) and isinstance(drv.executor, LocalRootExecutor):
                updated_settings = new_cfg.apply_to_settings(base_settings)
                if new_cfg.mode == "snapshot":
                    prev_dim, prev_q = drv.screen_max_dim, drv.screen_quality
                    try:
                        drv.screen_max_dim = new_cfg.screen_max_dim
                        drv.screen_quality = new_cfg.screen_quality
                        status = _driver_vision_status(drv, updated_settings)
                        if vision_store is not None:
                            vision_store.save(new_cfg)
                    except Exception:
                        drv.screen_max_dim, drv.screen_quality = prev_dim, prev_q
                        raise
                    # Snapshot drivers only carry size/quality. GET and stop also
                    # need the last committed stream and filtering preferences.
                    base_settings = updated_settings
                    return status

                # Hot-upgrade AdbRootDriver(snapshot) -> MobileVisionDriver(hybrid/stream)
                candidate = MobileVisionDriver(
                    drv.executor,
                    updated_settings,
                    screen_max_dim=new_cfg.screen_max_dim,
                    screen_quality=new_cfg.screen_quality,
                    prefer_silent_capture=drv.prefer_silent_capture,
                    min_dhash_diff=new_cfg.keyframe_diff,
                )
                try:
                    await candidate.start()
                    status = candidate.vision_status()
                    await drv.stop()
                    if vision_store is not None:
                        vision_store.save(new_cfg)
                except Exception:
                    await candidate.stop()
                    raise
                active_driver[0] = candidate
                return status

            raise RuntimeError("Current driver does not support on-device vision reconfiguration")

    async def health(_: Request) -> JSONResponse:
        drv = active_driver[0]
        status = (
            drv.vision_status()
            if isinstance(drv, MobileVisionDriver)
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

    async def get_vision(_: Request) -> JSONResponse:
        return JSONResponse(
            _driver_vision_status(active_driver[0], base_settings),
            headers={"Cache-Control": "no-store"},
        )

    async def post_vision_config(request: Request) -> JSONResponse:
        try:
            raw = await request.json()
            if not isinstance(raw, dict):
                raise ValueError("JSON object expected")
            new_cfg = VisionEngineConfig.model_validate(raw)
        except (ValueError, ValidationError) as exc:
            return JSONResponse({"error": f"Invalid vision config: {exc}"}, status_code=400)
        try:
            status = await _apply_vision_config(new_cfg)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        return JSONResponse(status, headers={"Cache-Control": "no-store"})

    async def post_vision_stop(_: Request) -> JSONResponse:
        async with reconfig_lock:
            drv = active_driver[0]
            if isinstance(drv, MobileVisionDriver):
                status = await drv.stop_vision_capture()
            else:
                await drv.stop()
                status = _driver_vision_status(drv, base_settings)
        return JSONResponse(status, headers={"Cache-Control": "no-store"})

    async def post_vision_reset(_: Request) -> JSONResponse:
        try:
            status = await _apply_vision_config(RECOMMENDED_VISION_DEFAULTS)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        return JSONResponse(status, headers={"Cache-Control": "no-store"})

    async def get_screen(request: Request) -> JSONResponse:
        allow_cached = request.query_params.get("allow_cached", "false").lower() == "true"
        async with _track_op() as drv:
            frame = await drv.get_screen(allow_cached=allow_cached)
        return JSONResponse(frame.model_dump())

    async def post_screen_settle(request: Request) -> JSONResponse:
        body = await request.json()
        prev_dhash = body.get("previous_dhash")
        prev_str = str(prev_dhash) if prev_dhash else None
        raw_wait = int(body.get("max_wait_ms", 1200))
        max_wait_ms = max(100, min(5000, raw_wait))
        async with _track_op() as drv:
            frame, changed = await drv.wait_for_screen_settle(prev_str, max_wait_ms=max_wait_ms)
        return JSONResponse({"frame": frame.model_dump(), "changed": changed})

    async def get_foreground(_: Request) -> JSONResponse:
        async with _track_op() as drv:
            fg = await drv.get_foreground()
        return JSONResponse(fg.model_dump())

    async def post_tap(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            x = float(body["x"])
            y = float(body["y"])
            coord_space = _parse_coord_space(body.get("coord_space", "normalized"))
            async with _track_op() as drv:
                result = await drv.tap(x, y, coord_space=coord_space)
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
            async with _track_op() as drv:
                result = await drv.swipe(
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
            async with _track_op() as drv:
                result = await drv.input_text(text)
        except (ValueError, RootSecurityError) as exc:
            result = ActionResult(ok=False, action="input_text", status="blocked", message=str(exc))
        return JSONResponse(result.model_dump())

    async def post_keyevent(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            code = _parse_keycode(body.get("code"))
            async with _track_op() as drv:
                result = await drv.keyevent(code)
        except (ValueError, RootSecurityError) as exc:
            result = ActionResult(ok=False, action="keyevent", status="blocked", message=str(exc))
        return JSONResponse(result.model_dump())

    async def post_start_activity(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            target = str(body.get("component_or_uri", "")).strip()
            if not target:
                raise ValueError("component_or_uri is required")
            async with _track_op() as drv:
                result = await drv.start_activity(target)
        except (ValueError, RootSecurityError) as exc:
            result = ActionResult(
                ok=False, action="start_activity", status="blocked", message=str(exc)
            )
        return JSONResponse(result.model_dump())

    async def get_device_info(_: Request) -> JSONResponse:
        async with _track_op() as drv:
            info = await drv.get_device_info()
        return JSONResponse(info.model_dump())

    @asynccontextmanager
    async def _lifespan(_: Starlette) -> AsyncIterator[None]:
        await active_driver[0].start()
        try:
            yield
        finally:
            await active_driver[0].stop()

    routes = [
        Route("/v1/health", health, methods=["GET"]),
        Route("/v1/vision", get_vision, methods=["GET"]),
        Route("/v1/vision/config", post_vision_config, methods=["POST"]),
        Route("/v1/vision/stop", post_vision_stop, methods=["POST"]),
        Route("/v1/vision/reset", post_vision_reset, methods=["POST"]),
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
            min_dhash_diff=vision.vision_keyframe_diff,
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
    """Run the on-device atomic control daemon over HTTP (intended for loopback/Tailscale)."""
    effective_vision = vision
    vision_store: PhoneVisionStore | None = None
    if effective_vision is not None and effective_vision.phone_keys and host == "127.0.0.1":
        vision_store = PhoneVisionStore()
        saved = vision_store.load()
        if saved is not None:
            effective_vision = saved.apply_to_settings(effective_vision)
            screen_max_dim = saved.screen_max_dim
            screen_quality = saved.screen_quality

    driver = create_local_driver(
        vision=effective_vision,
        mode=driver_mode,
        use_root=use_root,
        screen_max_dim=screen_max_dim,
        screen_quality=screen_quality,
    )
    app = build_daemon_app(
        driver,
        auth_token=auth_token,
        host=host,
        vision_settings=effective_vision,
        vision_store=vision_store,
    )
    uvicorn.run(app, host=host, port=port, log_level="info")
