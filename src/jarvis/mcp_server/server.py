"""MCP Server implementation exposing strictly atomic Android controls & Phone Hub interaction tools."""

from __future__ import annotations

import asyncio
import re
import sys
import threading
from typing import Any, Literal

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver, needs_clipboard
from jarvis.executor.base import DeviceDriver
from jarvis.executor.coords import CoordinateOutOfBoundsError
from jarvis.executor.daemon_driver import OnDeviceDaemonDriver
from jarvis.executor.mock_driver import MockDriver
from jarvis.executor.root_executor import RootExecutor, RootSecurityError
from jarvis.executor.scrcpy_stream import ScrcpyFrameStream
from jarvis.hub.session_hub import SessionHub
from jarvis.hub.voice import OpenAICompatibleVoiceTranscriber, VoiceTranscriber
from jarvis.hub.web import build_hub_app
from jarvis.mcp_server.auth import BearerAuthMiddleware, validate_network_binding
from jarvis.mcp_server.phone_steps import PhoneSteps, phone_reply
from jarvis.models.actions import ActionResult, CoordSpace
from jarvis.security.guard import SafetyGuard


class AtomicControlService:
    """Guarded atomic control service backing all MCP tools.

    All safety guardrails (sensitive page/keyword confirmation, coordinate bounds,
    keycode whitelist) are enforced here on the execution side so prompt injection
    in the brain layer cannot bypass them.
    """

    def __init__(
        self,
        driver: DeviceDriver,
        guard: SafetyGuard,
        hub: SessionHub | None = None,
    ) -> None:
        self.driver = driver
        self.guard = guard
        self.hub = hub or SessionHub()

    async def get_screen(self, allow_cached: bool = False) -> dict[str, Any]:
        has_overlay = self.hub.snapshot().connected_clients > 0 and not allow_cached
        if has_overlay:
            await self.hub.set_overlay_hidden(True)
            await asyncio.sleep(0.08)
        try:
            frame = await self.driver.get_screen(allow_cached=allow_cached)
            return frame.model_dump()
        finally:
            if has_overlay:
                await self.hub.set_overlay_hidden(False)

    async def wait_for_screen_settle(
        self,
        previous_dhash: str = "",
        max_wait_ms: int = 1200,
    ) -> dict[str, Any]:
        frame, changed = await self.driver.wait_for_screen_settle(
            previous_dhash or None,
            max_wait_ms=max(100, min(5000, max_wait_ms)),
        )
        return {"changed": changed, "screen": frame.model_dump()}

    async def get_foreground(self) -> dict[str, Any]:
        fg = await self.driver.get_foreground()
        return fg.model_dump()

    async def _authorize_gesture(
        self,
        action: str,
        args: dict[str, Any],
        intent: str,
        approval_id: str | None,
        phone_package: str | None,
        expected_target: tuple[str, str] | None,
    ) -> dict[str, Any] | None:
        """None for an allowed action. Only the phone MCP wrappers supply phone_package."""
        generation = self.hub.goal_generation
        phone = phone_package is not None

        def blocked(reason: str) -> dict[str, Any]:
            return ActionResult(ok=False, action=action, status="blocked", message=reason).model_dump()

        def active() -> bool:
            return bool(self.hub.running_goal) and not self.hub.abort_requested and (
                self.hub.goal_generation == generation
            )

        fg = await self.driver.get_foreground()
        if phone and (not active() or fg.package in ("", "unknown") or fg.activity in ("", "unknown")):
            return blocked("No active phone task or unknown foreground")
        if expected_target and expected_target != (fg.package, fg.activity):
            return blocked("Foreground changed; inspect a new image")
        assessment = self.guard.evaluate(
            action, args, foreground=fg, intent_summary=intent,
            approval_id=None if phone else approval_id,
        )
        if assessment.decision == "allow" and (not phone or fg.package == phone_package):
            return None
        if not phone or assessment.decision == "deny":
            return ActionResult(
                ok=False,
                action=action,
                status="confirmation_required" if assessment.decision == "confirm" else "blocked",
                message=assessment.reason,
                approval_id=assessment.approval_id,
                risk_reason=assessment.reason,
                details={"matched_rules": assessment.matched_rules, "foreground": fg.model_dump()},
            ).model_dump()

        # Never accept a CLI-supplied token. Bind even ordinary approvals to the
        # exact action, task and foreground. Do not echo input data to clients.
        reason = assessment.reason or "请确认本次手机操作"
        if (action == "input_text" and fg.package == "com.google.android.calculator"
                and intent == "计算器整式输入"):
            reason += " · 一次输入整条算式及等号。请确认计算器为空或已显示上次结果。"
        if action == "input_text" and needs_clipboard(args["text"]):
            reason += " · 将覆盖系统剪贴板"
        token = assessment.approval_id or self.guard.issue_approval(action, args, reason)
        display = {"characters": len(args["text"])} if action == "input_text" else args
        approved = await self.hub.request_approval(
            action=action, args={"package": fg.package, "activity": fg.activity, **display},
            reason=reason, approval_id=token, timeout_seconds=40,
        )
        if not self.guard.consume_approval(token, action, args) or not approved or not active():
            return blocked("Approval missing, expired or cancelled")
        # Let the phone sheet release focus before checking the target again.
        if self.hub.snapshot().connected_clients:
            await asyncio.sleep(0.15)
        current = await self.driver.get_foreground()
        if not active() or (current.package, current.activity, current.raw_component) != (
            fg.package, fg.activity, fg.raw_component
        ):
            return blocked("Phone task or foreground changed")
        return None

    async def tap(
        self,
        x: float,
        y: float,
        coord_space: CoordSpace = "normalized",
        intent_summary: str = "",
        approval_id: str | None = None,
        *,
        _phone_package: str | None = None,
        _expected_target: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        args = {"x": x, "y": y, "coord_space": coord_space}
        blocked = await self._authorize_gesture(
            "tap", args, intent_summary, approval_id, _phone_package, _expected_target
        )
        if blocked:
            return blocked

        try:
            result = await self.driver.tap(x, y, coord_space=coord_space)
        except (CoordinateOutOfBoundsError, RootSecurityError, ValueError) as exc:
            result = ActionResult(ok=False, action="tap", status="blocked", message=str(exc))
        return result.model_dump()

    async def swipe(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration_ms: int = 300,
        coord_space: CoordSpace = "normalized",
        intent_summary: str = "",
        approval_id: str | None = None,
        *,
        _phone_package: str | None = None,
        _expected_target: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        args = {
            "x1": x1,
            "y1": y1,
            "x2": x2,
            "y2": y2,
            "duration_ms": duration_ms,
            "coord_space": coord_space,
        }
        blocked = await self._authorize_gesture(
            "swipe", args, intent_summary, approval_id, _phone_package, _expected_target
        )
        if blocked:
            return blocked

        try:
            result = await self.driver.swipe(
                x1, y1, x2, y2, duration_ms=duration_ms, coord_space=coord_space
            )
        except (CoordinateOutOfBoundsError, RootSecurityError, ValueError) as exc:
            result = ActionResult(ok=False, action="swipe", status="blocked", message=str(exc))
        return result.model_dump()

    async def input_text(
        self,
        text: str,
        intent_summary: str = "",
        approval_id: str | None = None,
        *,
        _phone_package: str | None = None,
        _expected_target: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        args = {"text": text}
        blocked = await self._authorize_gesture(
            "input_text", args, intent_summary, approval_id, _phone_package, _expected_target
        )
        if blocked:
            return blocked

        try:
            result = await self.driver.input_text(text)
        except (RootSecurityError, ValueError) as exc:
            result = ActionResult(ok=False, action="input_text", status="blocked", message=str(exc))
        return result.model_dump()

    async def keyevent(
        self,
        code: str,
        intent_summary: str = "",
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        fg = await self.driver.get_foreground()
        args = {"code": code}
        assessment = self.guard.evaluate(
            "keyevent", args, foreground=fg, intent_summary=intent_summary, approval_id=approval_id
        )
        if assessment.decision != "allow":
            return ActionResult(
                ok=False,
                action="keyevent",
                status="confirmation_required" if assessment.decision == "confirm" else "blocked",
                message=assessment.reason,
                approval_id=assessment.approval_id,
                risk_reason=assessment.reason,
                details={"matched_rules": assessment.matched_rules, "foreground": fg.model_dump()},
            ).model_dump()

        validated_code = self.guard.validate_keycode(code)
        assert validated_code is not None
        result = await self.driver.keyevent(validated_code)
        return result.model_dump()

    async def start_activity(
        self,
        component_or_uri: str,
        intent_summary: str = "",
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        fg = await self.driver.get_foreground()
        args = {"component_or_uri": component_or_uri}
        assessment = self.guard.evaluate(
            "start_activity",
            args,
            foreground=fg,
            intent_summary=intent_summary,
            approval_id=approval_id,
        )
        if assessment.decision != "allow":
            return ActionResult(
                ok=False,
                action="start_activity",
                status="confirmation_required" if assessment.decision == "confirm" else "blocked",
                message=assessment.reason,
                approval_id=assessment.approval_id,
                risk_reason=assessment.reason,
                details={"matched_rules": assessment.matched_rules, "foreground": fg.model_dump()},
            ).model_dump()

        try:
            result = await self.driver.start_activity(component_or_uri)
        except (RootSecurityError, ValueError) as exc:
            result = ActionResult(ok=False, action="start_activity", status="blocked", message=str(exc))
        return result.model_dump()

    # --- Phone Interaction Box (Session Hub) tools ---

    async def get_user_messages(
        self,
        wait_seconds: float = 0.0,
        mark_read: bool = True,
    ) -> dict[str, Any]:
        """Read unread instructions sent by the user from the Mobile PWA interaction box."""
        if wait_seconds > 0:
            msg = await self.hub.wait_for_user_message(timeout_seconds=min(60.0, wait_seconds))
            msgs = [msg.model_dump()] if msg else []
        else:
            msgs = [m.model_dump() for m in self.hub.pop_unread_user_messages(mark_read=mark_read)]
        return {
            "count": len(msgs),
            "messages": msgs,
            "abort_requested": self.hub.abort_requested,
        }

    async def reply_to_user(
        self,
        message: str,
        kind: Literal["reply", "step", "alert"] = "reply",
    ) -> dict[str, Any]:
        """Push an AI reply or progress status message to the phone's interaction box."""
        msg = await self.hub.post_assistant_reply(message, kind=kind)
        return {"ok": True, "message": msg.model_dump()}

    async def request_phone_approval(
        self,
        action: str,
        reason: str,
        details: dict[str, Any] | None = None,
        approval_id: str | None = None,
        timeout_seconds: float = 120.0,
    ) -> dict[str, Any]:
        """Show an interactive Approve/Reject card on the phone interaction box and wait for user decision."""
        approved = await self.hub.request_approval(
            action=action,
            args=details or {},
            reason=reason,
            approval_id=approval_id,
            timeout_seconds=max(10.0, min(300.0, timeout_seconds)),
        )
        return {"approved": approved, "approval_id": approval_id}


def create_driver_from_settings(settings: JarvisSettings) -> DeviceDriver:
    if settings.driver == "mock":
        return MockDriver()
    if settings.driver == "adb":
        executor = RootExecutor(
            adb_path=settings.adb_path,
            serial=settings.adb_serial,
            use_root=settings.use_root,
        )
        driver = AdbRootDriver(
            executor=executor,
            screen_max_dim=settings.screen_max_dim,
            screen_quality=settings.screen_quality,
            prefer_silent_capture=settings.prefer_silent_capture,
            min_dhash_diff=settings.min_dhash_diff,
        )
        if settings.frame_stream_mode in ("scrcpy", "screenrecord"):
            stream = ScrcpyFrameStream(
                executor=executor,
                decode_frame=driver.decode_stream_frame,
                mode=settings.frame_stream_mode,
                max_size=settings.screen_max_dim,
                max_fps=settings.stream_max_fps,
                bit_rate=settings.stream_bit_rate,
                scrcpy_server_path=settings.scrcpy_server_path,
                scrcpy_server_version=settings.scrcpy_server_version,
                ffmpeg_path=settings.ffmpeg_path,
                display_size_probe=driver.probe_display_size,
            )
            driver.frame_buffer.attach_stream(stream)
        return driver
    if settings.driver == "daemon":
        return OnDeviceDaemonDriver(
            base_url=settings.daemon_base_url,
            token=settings.daemon_token,
        )
    raise ValueError(f"Unsupported driver: {settings.driver}")


async def _phone_navigation(service: AtomicControlService, action: str, value: str, intent: str) -> dict[str, Any]:
    """Limit non-interactive CLI navigation; never trust caller-provided approval tokens."""
    if action == "keyevent" and value in {"HOME", "BACK"}:
        execute = service.keyevent
        params = {"code": value}
    elif action == "start_activity" and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z][A-Za-z0-9_]*)+", value):
        execute = service.start_activity
        params = {"component_or_uri": value}
    else:
        return {"ok": False, "status": "blocked", "message": "Only package launches and HOME/BACK are allowed here."}
    generation = service.hub.goal_generation
    if service.hub.abort_requested:
        return {"ok": False, "status": "blocked", "message": "Stopped"}
    result = await execute(value, intent_summary=intent)
    if result.get("status") == "confirmation_required" and result.get("approval_id"):
        token = result["approval_id"]
        approved = await service.hub.request_approval(
            action=action, args=params, reason=result.get("risk_reason") or action,
            approval_id=token, timeout_seconds=40,
        )
        if not approved or service.hub.abort_requested or service.hub.goal_generation != generation:
            return {"ok": False, "status": "blocked", "message": "Navigation not approved"}
        return await execute(value, intent_summary=intent, approval_id=token)
    return result


def create_mcp_server(
    settings: JarvisSettings | None = None,
    driver: DeviceDriver | None = None,
    guard: SafetyGuard | None = None,
    hub: SessionHub | None = None,
) -> tuple[MCPServer, AtomicControlService]:
    """Create an MCPServer instance exposing ONLY guarded atomic Android & Phone Hub tools."""
    cfg = settings or JarvisSettings()
    resolved_driver = driver or create_driver_from_settings(cfg)
    resolved_guard = guard or SafetyGuard.from_yaml(cfg.resolve_policy_path())
    resolved_hub = hub or SessionHub()
    service = AtomicControlService(driver=resolved_driver, guard=resolved_guard, hub=resolved_hub)

    mcp = MCPServer(
        name="jarvis-android-control",
        instructions=(
            "Use scaled for screenshot pixels, normalized for 0..1000. "
            "Phone approval is handled by the server. Stop on denial and return plain text."
        ) if cfg.phone_keys else (
            "Atomic control and mobile interaction box interface for a rooted Android device. "
            "Coordinates default to normalized [0, 1000] space unless coord_space='physical' is specified. "
            "If an action returns status='confirmation_required', use request_phone_approval() or ask the human "
            "before retrying with approval_id. Use reply_to_user() to send responses back to the phone interaction box."
        ),
    )

    async def phone_navigation(action: str, value: str, intent: str) -> dict[str, Any]:
        if steps.busy.locked():
            return {"ok": False, "status": "blocked", "message": "Previous action in progress"}
        async with steps.busy:
            reason = steps.begin()
            if reason:
                return {"ok": False, "status": "blocked", "message": reason}
            if not await steps.navigation_ready():
                return {"ok": False, "status": "blocked", "message": "Check foreground first"}
            result = await _phone_navigation(service, action, value, intent)
            if result.get("ok"):
                if action == "keyevent" and value == "BACK" and steps.target:
                    return await steps.feedback(action, result, steps.target)
                steps.invalidate()
            return result

    # MCP 2.x does not allow CallToolResult in a union. Keep the legacy JSON output
    # schema intact for non-phone clients while exposing the same two tool names.
    if cfg.phone_keys:
        steps = PhoneSteps(service, cfg)
        service.phone_steps = steps
        mcp.tool()(steps.tap)
        mcp.tool()(steps.swipe)
        mcp.tool()(steps.input_text)

        @mcp.tool(name="get_screen")
        async def phone_screen(allow_cached: bool = False) -> CallToolResult:
            """Capture the screen as an image. Use coord_space='scaled' for pixels at scaled_width x scaled_height."""
            return await steps.screen(allow_cached=allow_cached)

        @mcp.tool(name="wait_for_screen_settle")
        async def phone_settle(previous_dhash: str = "", max_wait_ms: int = 1200) -> CallToolResult:
            """Wait for a visual transition; return the settled image, metadata and changed flag."""
            return await steps.screen(settle=True, previous_dhash=previous_dhash, max_wait_ms=max_wait_ms)
    else:
        @mcp.tool()
        async def get_screen(allow_cached: bool = False) -> dict[str, Any]:
            """Capture the current Android screen and return base64 JPEG, physical/scaled resolution, scale ratio, rotation, and dHash."""
            return await service.get_screen(allow_cached=allow_cached)

        @mcp.tool()
        async def wait_for_screen_settle(previous_dhash: str = "", max_wait_ms: int = 1200) -> dict[str, Any]:
            """Event-driven changed-frame wait: polls until screen transitions from previous_dhash and stabilizes, returning early."""
            return await service.wait_for_screen_settle(previous_dhash=previous_dhash, max_wait_ms=max_wait_ms)

    @mcp.tool()
    async def get_foreground() -> dict[str, Any]:
        """Return the current foreground Android package name and Activity."""
        return await service.get_foreground()

    if not cfg.phone_keys:
        @mcp.tool()
        async def tap(
            x: float,
            y: float,
            coord_space: CoordSpace = "normalized",
            intent_summary: str = "",
            approval_id: str | None = None,
        ) -> dict[str, Any]:
            """Tap at (x, y). Defaults to normalized [0..1000] coordinates. Enforces bounds and sensitive-screen confirmation."""
            return await service.tap(
                x=x,
                y=y,
                coord_space=coord_space,
                intent_summary=intent_summary,
                approval_id=approval_id,
            )

        @mcp.tool()
        async def swipe(
            x1: float,
            y1: float,
            x2: float,
            y2: float,
            duration_ms: int = 300,
            coord_space: CoordSpace = "normalized",
            intent_summary: str = "",
            approval_id: str | None = None,
        ) -> dict[str, Any]:
            """Swipe from (x1, y1) to (x2, y2) over duration_ms (50..3000ms)."""
            return await service.swipe(
                x1=x1,
                y1=y1,
                x2=x2,
                y2=y2,
                duration_ms=duration_ms,
                coord_space=coord_space,
                intent_summary=intent_summary,
                approval_id=approval_id,
            )

        @mcp.tool()
        async def input_text(
            text: str,
            intent_summary: str = "",
            approval_id: str | None = None,
        ) -> dict[str, Any]:
            """Input ASCII or Unicode text into the currently focused field."""
            return await service.input_text(
                text=text,
                intent_summary=intent_summary,
                approval_id=approval_id,
            )

    if cfg.phone_keys:
        @mcp.tool(name="keyevent")
        async def phone_keyevent(
            code: str, intent_summary: str = "", approval_id: str | None = None,
        ) -> CallToolResult:
            """HOME or BACK only. BACK can return a fresh image if still in the same Activity."""
            return phone_reply(await phone_navigation("keyevent", code, intent_summary))
    else:
        @mcp.tool()
        async def keyevent(
            code: str,
            intent_summary: str = "",
            approval_id: str | None = None,
        ) -> dict[str, Any]:
            """Dispatch a whitelisted Android keyevent (e.g. HOME, BACK, ENTER, DEL, APP_SWITCH, PASTE)."""
            return await service.keyevent(
                code=code,
                intent_summary=intent_summary,
                approval_id=approval_id,
            )

    @mcp.tool()
    async def start_activity(
        component_or_uri: str,
        intent_summary: str = "",
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        """Launch an Android package name, explicit component (`pkg/.Activity`), or DeepLink URI."""
        if cfg.phone_keys:
            return await phone_navigation("start_activity", component_or_uri, intent_summary)
        return await service.start_activity(
            component_or_uri=component_or_uri,
            intent_summary=intent_summary,
            approval_id=approval_id,
        )

    @mcp.tool()
    async def get_user_messages(wait_seconds: float = 0.0, mark_read: bool = True) -> dict[str, Any]:
        """Read unread text or voice instructions sent from the phone's PWA interaction box."""
        return await service.get_user_messages(wait_seconds=wait_seconds, mark_read=mark_read)

    @mcp.tool()
    async def reply_to_user(
        message: str,
        kind: Literal["reply", "step", "alert"] = "reply",
    ) -> dict[str, Any]:
        """Send a reply or progress update directly to the user's phone interaction box."""
        return await service.reply_to_user(message=message, kind=kind)

    @mcp.tool()
    async def request_phone_approval(
        action: str,
        reason: str,
        details: dict[str, Any] | None = None,
        approval_id: str | None = None,
        timeout_seconds: float = 120.0,
    ) -> dict[str, Any]:
        """Pop an interactive Approve/Reject confirmation card on the phone interaction box and wait for response."""
        return await service.request_phone_approval(
            action=action,
            reason=reason,
            details=details,
            approval_id=approval_id,
            timeout_seconds=timeout_seconds,
        )

    return mcp, service


def create_voice_transcriber(cfg: JarvisSettings) -> VoiceTranscriber | None:
    if not cfg.stt_api_key:
        return None
    return OpenAICompatibleVoiceTranscriber(
        api_key=cfg.stt_api_key,
        base_url=cfg.stt_base_url,
        model=cfg.stt_model,
        language=cfg.stt_language,
    )


def _start_embedded_hub_thread(hub: SessionHub, cfg: JarvisSettings) -> None:
    """Launch the Mobile PWA Hub in a background thread when MCP runs over stdio (Method C)."""
    validate_network_binding(cfg.hub_host, cfg.mcp_auth_token)
    hub_app = build_hub_app(
        hub,
        auth_token=cfg.mcp_auth_token,
        voice_transcriber=create_voice_transcriber(cfg),
    )

    def _runner() -> None:
        try:
            config = uvicorn.Config(
                hub_app,
                host=cfg.hub_host,
                port=cfg.hub_port,
                log_level="error",
                access_log=False,
            )
            server = uvicorn.Server(config)
            asyncio.run(server.serve())
        except Exception as exc:
            print(f"[jarvis] Embedded Phone Hub skipped ({exc})", file=sys.stderr)

    thread = threading.Thread(target=_runner, name="jarvis-phone-hub", daemon=True)
    thread.start()


def run_server(settings: JarvisSettings | None = None, *, with_agent_worker: bool = False) -> None:
    """Start the MCP server over stdio or unified Streamable HTTP (+ Mobile PWA Hub)."""
    from jarvis.brain.model_registry import ModelRegistry

    cfg = settings or JarvisSettings()
    hub = SessionHub()
    registry = ModelRegistry.from_settings(cfg)
    hub.configure_models(
        registry.list_public_info(),
        registry.resolve_initial_model_id(),
        on_model_changed=registry.save_persisted_model_id,
        custom_openrouter_resolver=registry.register_custom_openrouter_model,
        openrouter_catalog_search=registry.search_openrouter_models,
    )
    mcp, service = create_mcp_server(cfg, hub=hub)

    if cfg.mcp_transport == "stdio":
        if cfg.hub_enabled:
            _start_embedded_hub_thread(hub, cfg)
        mcp.run(transport="stdio")
        return

    validate_network_binding(cfg.mcp_host, cfg.mcp_auth_token)
    mcp_asgi = mcp.streamable_http_app(host=cfg.mcp_host)
    if cfg.mcp_auth_token:
        mcp_asgi = BearerAuthMiddleware(mcp_asgi, expected_token=cfg.mcp_auth_token)

    app = (
        build_hub_app(
            hub,
            auth_token=cfg.mcp_auth_token,
            mcp_app=mcp_asgi,
            phone_registry=registry if cfg.phone_keys and cfg.mcp_host == "127.0.0.1" else None,
            vision_driver=service.driver,
            voice_transcriber=create_voice_transcriber(cfg),
        )
        if cfg.hub_enabled
        else mcp_asgi
    )

    if hasattr(app, "router") and hasattr(app.router, "lifespan_context"):
        from collections.abc import AsyncIterator
        from contextlib import asynccontextmanager

        prev_lifespan: Any = app.router.lifespan_context

        @asynccontextmanager
        async def _driver_lifespan(starlette_app: Any) -> AsyncIterator[None]:
            async with prev_lifespan(starlette_app):
                await service.driver.start()
                try:
                    yield
                finally:
                    await service.driver.stop()

        app.router.lifespan_context = _driver_lifespan

    if with_agent_worker:
        from jarvis.brain.hub_worker import start_hub_agent_worker

        start_hub_agent_worker(app, hub=hub, service=service, settings=cfg, registry=registry)

    uvicorn.run(app, host=cfg.mcp_host, port=cfg.mcp_port, log_level="info")
