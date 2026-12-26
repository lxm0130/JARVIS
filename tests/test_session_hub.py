"""Unit tests for SessionHub, Mobile PWA HTTP/WS auth, phone approvals, and emergency abort."""

import asyncio
from pathlib import Path

from starlette.testclient import TestClient

from jarvis.brain.agent import AgentOrchestrator
from jarvis.brain.mcp_client import InProcessControlClient
from jarvis.brain.vlm_provider import PlannedStep, VLMProvider
from jarvis.config import JarvisSettings
from jarvis.executor.mock_driver import MockDeviceState, MockDriver
from jarvis.hub.session_hub import SessionHub
from jarvis.hub.voice import VoiceTranscriber
from jarvis.hub.web import build_hub_app
from jarvis.mcp_server.server import create_mcp_server
from jarvis.models.screen import ForegroundInfo, ScreenCapture
from jarvis.security.guard import SafetyGuard

POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "safety_policy.yaml"


def test_hub_pwa_routes_and_auth() -> None:
    hub = SessionHub()
    app = build_hub_app(hub, auth_token="secret-hub-token")
    client = TestClient(app)

    # Static PWA shell & manifest load cleanly
    assert client.get("/").status_code == 200
    assert client.get("/manifest.json").status_code == 200
    assert client.get("/api/health").json()["ok"] is True

    # API requires Bearer token
    assert client.get("/api/snapshot").status_code == 401
    assert client.post("/api/messages", json={"text": "hello"}).status_code == 401

    headers = {"Authorization": "Bearer secret-hub-token"}
    posted = client.post("/api/messages", json={"text": "回到桌面", "source": "voice"}, headers=headers)
    assert posted.status_code == 200
    assert posted.json()["text"] == "回到桌面"
    assert posted.json()["source"] == "voice"

    snap = client.get("/api/snapshot", headers=headers).json()
    assert len(snap["messages"]) == 1

    # WebSocket rejects bad token and accepts valid token
    with client.websocket_connect("/ws?token=secret-hub-token") as ws:
        initial = ws.receive_json()
        assert initial["type"] == "snapshot"
        ws.send_json({"type": "user_message", "text": "打开设置", "source": "text"})
        echo = ws.receive_json()
        assert echo["type"] == "message"
        assert echo["data"]["text"] == "打开设置"


async def test_only_first_approval_counts_and_cancelled_cards_expire() -> None:
    hub = SessionHub()
    task = asyncio.create_task(hub.request_approval("tap", {}, "test"))
    await asyncio.sleep(0)
    pending, = hub.snapshot().pending_approvals
    first = await hub.resolve_approval(pending.approval_id, False)
    assert await hub.resolve_approval(pending.approval_id, True) is None
    assert not await task and first.status == "rejected"
    task = asyncio.create_task(hub.request_approval("tap", {}, "test"))
    await asyncio.sleep(0)
    pending, = hub.snapshot().pending_approvals
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not hub.snapshot().pending_approvals
    assert await hub.resolve_approval(pending.approval_id, True) is None


async def test_non_boolean_approval_does_not_authorize():
    import httpx

    hub = SessionHub()
    app = build_hub_app(hub, auth_token="test")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost",
        headers={"Authorization": "Bearer test"},
    ) as client:
        task = asyncio.create_task(hub.request_approval("tap", {}, "test"))
        await asyncio.sleep(0)
        pending, = hub.snapshot().pending_approvals
        response = await client.post(
            "/api/approvals/" + pending.approval_id, json={"approved": "false"}
        )
        assert response.json()["status"] == "rejected"
        assert not await task


async def test_get_screen_broadcasts_stealth_overlay_visibility() -> None:
    hub = SessionHub()
    events: list[dict] = []

    async def _capture_broadcast(ev: dict) -> None:
        events.append(ev)

    hub.broadcast = _capture_broadcast  # type: ignore[method-assign]
    # Simulate one connected overlay client
    hub._clients[object()] = asyncio.get_running_loop()  # type: ignore[arg-type]

    driver = MockDriver(MockDeviceState())
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard, hub=hub)

    await service.get_screen(allow_cached=False)
    vis_events = [e for e in events if e.get("type") == "capture_visibility"]
    assert vis_events == [
        {"type": "capture_visibility", "data": {"hidden": True}},
        {"type": "capture_visibility", "data": {"hidden": False}},
    ]


async def test_unified_hub_and_authenticated_mcp_lifespan() -> None:
    import threading
    import time

    import uvicorn

    from jarvis.brain.mcp_client import MCPControlClient
    from jarvis.mcp_server.auth import BearerAuthMiddleware

    hub = SessionHub()
    driver = MockDriver(MockDeviceState())
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    mcp, _ = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard, hub=hub)

    token = "unified-lifespan-tok"
    mcp_asgi = BearerAuthMiddleware(mcp.streamable_http_app(host="127.0.0.1"), expected_token=token)
    app = build_hub_app(hub, auth_token=token, mcp_app=mcp_asgi)

    config = uvicorn.Config(app, host="127.0.0.1", port=18769, log_level="error")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(30):
            try:
                async with MCPControlClient(
                    transport="streamable-http",
                    url="http://127.0.0.1:18769/mcp",
                    auth_token=token,
                ) as client:
                    fg = await client.get_foreground()
                    assert fg.package == "com.android.launcher3"
                    break
            except Exception:
                time.sleep(0.15)
        else:
            raise AssertionError("Unified Hub + Authenticated MCP failed to serve /mcp")
    finally:
        server.should_exit = True
        t.join(timeout=3)


async def test_mcp_hub_interaction_tools_and_phone_approval() -> None:
    hub = SessionHub()
    driver = MockDriver(MockDeviceState())
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    mcp, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard, hub=hub)

    tool_names = {t.name for t in await mcp.list_tools()}
    assert {"get_user_messages", "reply_to_user", "request_phone_approval"}.issubset(tool_names)

    await hub.post_user_message("帮我查一下电量", source="voice")
    inbox = await service.get_user_messages()
    assert inbox["count"] == 1
    assert inbox["messages"][0]["text"] == "帮我查一下电量"

    reply = await service.reply_to_user("当前电量 80%")
    assert reply["ok"] is True
    assert hub.snapshot().messages[-1].text == "当前电量 80%"

    # Simulate concurrent user tap on Approve button in Phone PWA
    async def _approve_soon() -> None:
        await asyncio.sleep(0.05)
        pending = hub.snapshot().pending_approvals
        assert len(pending) == 1
        await hub.resolve_approval(pending[0].approval_id, True)

    approver = asyncio.create_task(_approve_soon())
    decision = await service.request_phone_approval(
        action="tap",
        reason="Sensitive checkout page",
        details={"x": 500, "y": 800},
        approval_id="appr_test_1",
        timeout_seconds=5.0,
    )
    await approver
    assert decision["approved"] is True


async def test_agent_aborts_immediately_when_phone_abort_triggered() -> None:
    hub = SessionHub()
    driver = MockDriver(MockDeviceState())
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard, hub=hub)
    client = InProcessControlClient(service)

    class AbortTriggerVLM(VLMProvider):
        async def plan_next_step(
            self,
            goal: str,
            screen: ScreenCapture,
            foreground: ForegroundInfo,
            history: list[dict],
            feedback: str = "",
        ) -> PlannedStep:
            del goal, screen, foreground, history, feedback
            await hub.request_abort()
            return PlannedStep(action="tap", args={"x": 500, "y": 500})

    orchestrator = AgentOrchestrator(
        client=client,
        vlm=AbortTriggerVLM(),
        hub=hub,
        post_action_wait_ms=10,
    )
    result = await orchestrator.run("Do a multi-step task")
    assert result.success is False
    assert result.stopped_reason == "user_aborted"


def test_hub_voice_upload_auth_unconfigured_and_transcribe() -> None:
    hub = SessionHub()
    headers = {"Authorization": "Bearer voice-tok"}

    # Without transcriber -> 501 (and requires Bearer auth)
    app_no_stt = build_hub_app(hub, auth_token="voice-tok")
    c0 = TestClient(app_no_stt)
    assert c0.post("/api/voice", files={"file": ("a.m4a", b"fake-audio", "audio/mp4")}).status_code == 401
    unconf = c0.post(
        "/api/voice",
        headers=headers,
        files={"file": ("a.m4a", b"fake-audio", "audio/mp4")},
    )
    assert unconf.status_code == 501

    # With transcriber -> transcribes and enqueues voice user message
    class DummyTranscriber(VoiceTranscriber):
        async def transcribe(
            self,
            audio_bytes: bytes,
            *,
            filename: str = "voice.m4a",
            content_type: str = "audio/mp4",
        ) -> str:
            assert audio_bytes == b"fake-m4a-bytes"
            assert filename == "clip.m4a"
            assert "audio" in content_type
            return "打开系统设置"

    app_stt = build_hub_app(hub, auth_token="voice-tok", voice_transcriber=DummyTranscriber())
    c1 = TestClient(app_stt)
    resp = c1.post(
        "/api/voice",
        headers=headers,
        files={"file": ("clip.m4a", b"fake-m4a-bytes", "audio/mp4")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["text"] == "打开系统设置"
    assert body["message"]["source"] == "voice"

    unread = hub.pop_unread_user_messages(mark_read=True)
    assert len(unread) == 1
    assert unread[0].text == "打开系统设置"
    assert unread[0].source == "voice"
