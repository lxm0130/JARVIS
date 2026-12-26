"""Offline checks for the phone-only CLI bridge."""

import asyncio
import json
import sys
from unittest.mock import AsyncMock

import httpx
import pytest

from jarvis.brain.agy_runner import AgyCliRunner
from jarvis.brain.codex_runner import CodexCliRunner
from jarvis.brain.phone_cli import agy_config, agy_settings, cli_env, google_authorization
from jarvis.config import JarvisSettings
from jarvis.executor.mock_driver import MockDriver
from jarvis.hub.session_hub import SessionHub
from jarvis.hub.web import build_hub_app
from jarvis.mcp_server.server import _phone_navigation, create_mcp_server


def test_google_pkce_requires_official_origin_and_loopback():
    auth = (
        "https://accounts.google.com/o/oauth2/auth?response_type=code&state=random"
        "&code_challenge=challenge&code_challenge_method=S256&redirect_uri=http%3A%2F%2Flocalhost%3A9898"
    )
    assert google_authorization("Browser: " + auth) == auth
    for bad in (
        auth.replace("localhost", "example.org"),
        auth.replace("S256", "plain"),
        auth.replace("google.com", "google.com.example.org"),
        auth + "&access_token=secret",
    ):
        assert not google_authorization(bad)


def test_phone_mcp_is_scoped(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DAEMON_TOKEN", "not-for-cli")
    monkeypatch.setenv("OPENROUTER_API_KEY", "private")
    env = cli_env("codex")
    assert "JARVIS_DAEMON_TOKEN" not in env and "OPENROUTER_API_KEY" not in env
    argv = CodexCliRunner(phone_token="test-value").build_argv("codex", tmp_path / "out")
    assert "test-value" not in str(argv)
    assert "read-only" in argv
    assert "shell_tool" in argv
    assert not any("tools.tap" in arg for arg in argv)
    assert not any(
        "mcp_servers" in arg for arg in CodexCliRunner().build_argv("codex", tmp_path / "out")
    )
    path = agy_config({"HOME": str(tmp_path)}, "test-value")
    servers = json.loads(path.read_text())["mcpServers"]
    assert list(servers) == ["jarvis-android"]
    assert servers["jarvis-android"]["serverUrl"] == "http://127.0.0.1:8765/mcp"


GESTURES = {
    "tap": {"x": 300, "y": 200},
    "swipe": {"x1": 500, "y1": 700, "x2": 500, "y2": 200},
    "input_text": {"text": "hello"},
}


@pytest.mark.parametrize("interactive", [True, False])
def test_cli_gesture_scope(tmp_path, interactive):
    allowed = {
        "get_screen",
        "get_foreground",
        "wait_for_screen_settle",
        "keyevent",
        "start_activity",
    }
    if interactive:
        allowed.update(GESTURES)
    runner = CodexCliRunner(phone_token="test-value", hub=SessionHub() if interactive else None)
    argv = runner.build_argv("codex", tmp_path / "out")
    assert {a for a in argv if ".approval_mode=" in a} == {
        f'mcp_servers.jarvis-android.tools.{name}.approval_mode="approve"' for name in allowed
    }
    rules = json.loads(agy_settings(interactive=interactive))["permissions"]["allow"]
    assert set(rules) == {f"mcp(jarvis-android/{name})" for name in allowed}


@pytest.mark.parametrize("name", GESTURES)
async def test_gestures_require_active_goal_and_fresh_approval(name, monkeypatch):
    device = MockDriver()
    args = GESTURES[name] | {"approval_id": "untrusted"}
    phone, svc = create_mcp_server(JarvisSettings(_env_file=None, phone_keys=True), driver=device)
    approve = AsyncMock(side_effect=[False, True, False])
    monkeypatch.setattr(svc.hub, "request_approval", approve)
    assert not (await phone.call_tool(name, args)).structured_content["ok"]
    approve.assert_not_awaited()
    await svc.hub.set_running_goal("test")
    for expected in (False, True, False):
        assert (await phone.call_tool(name, args)).structured_content["ok"] is expected
    assert approve.await_count == 3
    tokens = {call.kwargs["approval_id"] for call in approve.await_args_list}
    assert len(tokens) == 3 and "untrusted" not in tokens
    if name == "input_text":
        assert args["text"] not in str(approve.await_args_list)
    assert [h["action"] for h in device.state.history] == [name]
    vps, _ = create_mcp_server(JarvisSettings(_env_file=None, phone_keys=False), driver=device)
    assert (await vps.call_tool(name, GESTURES[name])).structured_content["ok"]


@pytest.mark.parametrize("runner_type", [CodexCliRunner, AgyCliRunner])
async def test_failed_cli_start_cannot_leave_gestures_enabled(runner_type, tmp_path, monkeypatch):
    hub = SessionHub()
    runner = runner_type(command=sys.executable, hub=hub, phone_token="test")
    monkeypatch.setattr("jarvis.brain.phone_cli.cli_env", lambda _: {"HOME": str(tmp_path)})
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=OSError("start failed")))
    with pytest.raises(OSError, match="start failed"):
        await runner.run("test")
    assert hub.running_goal is None
    assert not (tmp_path / ".gemini/config/mcp_config.json").exists()


@pytest.mark.parametrize("change", ["abort", "foreground", "new_goal", "same_goal"])
async def test_cancel_gesture_during_approval(change, monkeypatch):
    device = MockDriver()
    phone, svc = create_mcp_server(JarvisSettings(_env_file=None, phone_keys=True), driver=device)
    await svc.hub.set_running_goal("test")

    async def approve(*args, **kwargs):
        if change == "abort":
            await svc.hub.request_abort()
        elif change == "new_goal":
            await svc.hub.set_running_goal("replacement")
        elif change == "same_goal":
            await svc.hub.set_running_goal(None)
            await svc.hub.set_running_goal("test")
        else:
            device.state.activity = ".AnotherActivity"
        return True

    monkeypatch.setattr(svc.hub, "request_approval", approve)
    assert not (await phone.call_tool("tap", GESTURES["tap"])).structured_content["ok"]
    assert not device.state.history


async def test_exact_phone_package_keeps_guard_and_limits(monkeypatch):
    device = MockDriver()
    cfg = JarvisSettings(_env_file=None, phone_keys=True, phone_touch_package=device.state.package)
    phone, svc = create_mcp_server(cfg, driver=device)
    await svc.hub.set_running_goal("test")
    approve = AsyncMock(return_value=False)
    monkeypatch.setattr(svc.hub, "request_approval", approve)
    for name, args in GESTURES.items():
        assert (await phone.call_tool(name, args)).structured_content["ok"]
    approve.assert_not_awaited()
    assert not (await phone.call_tool("tap", {"x": 1001, "y": 100})).structured_content["ok"]
    swipe = GESTURES["swipe"] | {"duration_ms": 1}
    assert not (await phone.call_tool("swipe", swipe)).structured_content["ok"]
    sensitive = {"text": "payment"}
    token = svc.guard.issue_approval("input_text", sensitive, "test")
    approve.reset_mock()
    args = sensitive | {"approval_id": token}
    assert not (await phone.call_tool("input_text", args)).structured_content["ok"]
    approve.assert_awaited_once()
    approve.return_value = True
    assert (await phone.call_tool("input_text", sensitive)).structured_content["ok"]
    assert approve.await_count == 2
    approve.return_value = False
    device.state.package += ".other"
    assert not (await phone.call_tool("tap", GESTURES["tap"])).structured_content["ok"]
    assert [h["action"] for h in device.state.history] == [*GESTURES, "input_text"]


async def test_cli_only_local_with_bearer(monkeypatch):
    async def fake(kind):
        return "ready" if kind == "codex" else "login"

    monkeypatch.setattr("jarvis.brain.phone_cli.login_state", fake)
    app = build_hub_app(SessionHub(), auth_token="token", phone_registry=object())
    for ip in ("127.0.0.1", "192.0.2.1"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(ip, 1)), base_url="http://localhost"
        ) as client:
            assert (await client.post("/api/phone/cli?token=token")).status_code == 401
            r = await client.get("/api/phone/cli", headers={"Authorization": "Bearer token"})
            if ip == "127.0.0.1":
                assert r.json() == {"codex": "ready", "agy": "login"}
            else:
                assert r.status_code == 401


async def test_navigation_guard(monkeypatch):
    _, svc = create_mcp_server(JarvisSettings(driver="mock", phone_keys=True))
    for action, value in [
        ("keyevent", "ENTER"),
        ("start_activity", "https://example.com"),
        ("start_activity", "com.example/.Internal"),
    ]:
        assert not (await _phone_navigation(svc, action, value, ""))["ok"]
    assert (await _phone_navigation(svc, "start_activity", "com.android.settings", ""))["ok"]
    decisions = iter([False, True])

    async def approve(**kwargs):
        assert kwargs["args"] == {"code": "HOME"}
        assert kwargs["approval_id"].startswith("appr_")
        return next(decisions)

    monkeypatch.setattr(svc.hub, "request_approval", approve)
    assert not (await _phone_navigation(svc, "keyevent", "HOME", "Confirm payment"))["ok"]
    assert (await _phone_navigation(svc, "keyevent", "HOME", "Confirm payment"))["ok"]
    await svc.hub.request_abort()
    assert not (await _phone_navigation(svc, "keyevent", "HOME", ""))["ok"]


async def test_agy_empty_or_permission_denied_is_not_success(monkeypatch):
    hub = SessionHub()
    runner = AgyCliRunner(command=sys.executable, hub=hub)
    real_exec = asyncio.create_subprocess_exec
    for code in ("pass", "import sys;print('auto-denied',file=sys.stderr);print('OK')"):

        async def fake(*args, snippet=code, **kwargs):
            return await real_exec(sys.executable, "-c", snippet, **kwargs)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
        result = await runner.run("test")
        assert not result.ok
        assert result.stopped_reason == "unconfirmed"
    assert not any(m.kind == "reply" for m in hub.snapshot().messages)
