"""Offline checks for the phone-only CLI bridge."""

import json

import httpx

from jarvis.brain.codex_runner import CodexCliRunner
from jarvis.brain.phone_cli import agy_config, cli_env, google_authorization
from jarvis.hub.session_hub import SessionHub
from jarvis.hub.web import build_hub_app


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
    from jarvis.config import JarvisSettings
    from jarvis.mcp_server.server import _phone_navigation, create_mcp_server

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
    import asyncio
    import sys

    from jarvis.brain.agy_runner import AgyCliRunner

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
