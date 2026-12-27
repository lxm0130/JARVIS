"""Real MCP dispatch, but never use an Android device or a cloud account in CI."""

import asyncio
import base64
import io
import sys
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from jarvis.brain.agy_runner import AgyCliRunner
from jarvis.brain.codex_runner import CodexCliRunner
from jarvis.brain.phone_cli import login_state
from jarvis.config import JarvisSettings
from jarvis.executor.mock_driver import MockDriver
from jarvis.hub.session_hub import SessionHub
from jarvis.mcp_server.phone_steps import _progress_hash
from jarvis.mcp_server.server import create_mcp_server
from jarvis.security.loop_guard import compute_dhash, dhash_distance

TAP = {"x": 400, "y": 300}


@pytest.mark.parametrize(
    "code,diagnostic,expected",
    [
        (1, b"token refresh: dial tcp: lookup oauth: no such host", "network"),
        (1, b"not logged in", "login"),
        (0, b"account data", "ready"),
    ],
)
async def test_login_probe_classifies_network_without_exposing_output(
    monkeypatch, code, diagnostic, expected
):
    monkeypatch.setattr("jarvis.brain.phone_cli.shutil.which", lambda _: sys.executable)
    monkeypatch.setattr("jarvis.brain.phone_cli.cli_env", lambda _: {})
    proc = Mock(returncode=code, communicate=AsyncMock(return_value=(diagnostic, None)))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    assert await login_state("agy") == expected


def test_colour_only_transition_preserves_dhash_deadlock_check():
    def signature(colour):
        image = Image.new("RGB", (256, 384), "black")
        image.paste(colour, (64, 128, 144, 192))
        buf = io.BytesIO()
        image.save(buf, "PNG")
        frame = {"dhash": compute_dhash(image), "image_base64": base64.b64encode(buf.getvalue())}
        return frame["dhash"], _progress_hash(frame)

    # Nearly equal luminance, different chroma.
    orange = signature((255, 100, 0))
    green = signature((0, 230, 0))
    assert orange[0] == green[0]
    assert dhash_distance(orange[1], green[1]) >= 3
    assert green == signature((0, 230, 0))


async def setup_phone(**options):
    driver = MockDriver()
    cfg = JarvisSettings(
        _env_file=None, phone_keys=True, phone_touch_package=driver.state.package, **options
    )
    mcp, svc = create_mcp_server(cfg, driver=driver)
    await svc.hub.set_running_goal("test")
    initial = await mcp.call_tool("get_screen", {})
    assert [b.type for b in initial.content] == ["text", "image"]
    return mcp, svc, driver


async def test_native_feedback_and_shared_step_limit():
    mcp, svc, driver = await setup_phone(max_steps=3)
    for tool, args in [
        ("tap", TAP),
        ("swipe", {"x1": 900, "y1": 500, "x2": 150, "y2": 500}),
        ("input_text", {"text": "你好，世界 1234"}),
    ]:
        response = await mcp.call_tool(tool, args)
        assert response.structured_content["ok"]
        assert [b.type for b in response.content] == ["text", "image"]
        assert response.structured_content["foreground"]["package"] == driver.state.package
        assert "image_base64" not in response.structured_content["screen"]
        assert response.content[1].data not in response.content[0].text
    assert not (await mcp.call_tool("keyevent", {"code": "BACK"})).structured_content["ok"]
    assert len(driver.state.history) == 3
    await svc.hub.set_running_goal("test")
    assert (await mcp.call_tool("tap", TAP)).structured_content["ok"]


async def test_deadlock_stops_mutations_until_next_task():
    mcp, _, driver = await setup_phone(stuck_threshold=2)
    driver.state.freeze_screen = True
    await mcp.call_tool("tap", TAP)
    assert "stop" in (await mcp.call_tool("tap", TAP)).structured_content
    await mcp.call_tool("get_screen", {})
    assert not (await mcp.call_tool("tap", TAP)).structured_content["ok"]
    assert len(driver.state.history) == 2


@pytest.mark.parametrize("change", [False, True])
async def test_back_feedback_only_for_same_activity(change, monkeypatch):
    mcp, svc, driver = await setup_phone()
    original = driver.keyevent

    async def dispatch(code):
        result = await original(code)
        if change:
            driver.state.activity = ".Different"
        return result

    monkeypatch.setattr(driver, "keyevent", dispatch)
    capture = AsyncMock(wraps=svc.get_screen)
    monkeypatch.setattr(svc, "get_screen", capture)
    reply = await mcp.call_tool("keyevent", {"code": "BACK"})
    assert reply.structured_content["ok"]
    assert capture.await_count == (0 if change else 1)
    assert [b.type for b in reply.content] == (["text"] if change else ["text", "image"])
    assert len(driver.state.history) == 1
    if change:
        assert not (await mcp.call_tool("tap", TAP)).structured_content["ok"]


async def test_feedback_failure_is_not_replay_permission(monkeypatch):
    mcp, svc, driver = await setup_phone()
    monkeypatch.setattr(svc, "get_screen", AsyncMock(side_effect=RuntimeError("private")))
    result = await mcp.call_tool("tap", TAP)
    assert result.structured_content["ok"] and "observation" in result.structured_content
    assert "private" not in str(result)
    assert not (await mcp.call_tool("tap", TAP)).structured_content["ok"]
    assert len(driver.state.history) == 1


async def test_reject_parallel_gesture_during_approval(monkeypatch):
    mcp, svc, driver = await setup_phone()
    pending, release = asyncio.Event(), asyncio.Event()

    async def approve(**kwargs):
        assert "将覆盖系统剪贴板" in kwargs["reason"]
        assert "中文" not in str(kwargs)
        pending.set()
        await release.wait()
        return True

    monkeypatch.setattr(svc.hub, "request_approval", approve)
    task = asyncio.create_task(
        mcp.call_tool("input_text", {"text": "中文", "intent_summary": "payment"})
    )
    try:
        await asyncio.wait_for(pending.wait(), 2)
        assert not (await mcp.call_tool("tap", TAP)).structured_content["ok"]
        assert not (await mcp.call_tool("keyevent", {"code": "BACK"})).structured_content["ok"]
        assert not driver.state.history
    finally:
        release.set()
    assert (await task).structured_content["ok"]
    assert len(driver.state.history) == 1


async def test_unknown_foreground_prevents_capture_and_execution(monkeypatch):
    mcp, service, driver = await setup_phone()
    driver.state.package = "unknown"
    capture = AsyncMock()
    monkeypatch.setattr(service, "get_screen", capture)
    result = await mcp.call_tool("get_screen", {})
    assert result.is_error
    capture.assert_not_awaited()
    assert not (await mcp.call_tool("tap", TAP)).structured_content["ok"]
    assert not driver.state.history


async def test_no_image_leaves_after_screen_change_or_abort(monkeypatch):
    mcp, svc, driver = await setup_phone()
    driver.state.activity = ".Other"
    assert not (await mcp.call_tool("tap", TAP)).structured_content["ok"]
    assert not driver.state.history
    await mcp.call_tool("get_screen", {})
    capture = svc.get_screen

    async def abort_during_capture(**kwargs):
        frame = await capture(**kwargs)
        await svc.hub.request_abort()
        return frame

    monkeypatch.setattr(svc, "get_screen", abort_during_capture)
    reply = await mcp.call_tool("tap", TAP)
    assert reply.structured_content["ok"] and len(reply.content) == 1
    assert "screen" not in reply.structured_content
    assert not (await mcp.call_tool("tap", TAP)).structured_content["ok"]


@pytest.mark.parametrize("phone,effort", [(True, "low"), (True, "default"), (False, "low")])
async def test_cli_latency_flags_scoped_to_phone(tmp_path, monkeypatch, phone, effort):
    options = dict(phone_token="fake" if phone else "", phone_effort=effort, hub=SessionHub())
    codex = CodexCliRunner(**options).build_argv("codex", tmp_path / "out")
    enabled = phone and effort == "low"
    assert ('model_reasoning_effort="low"' in codex) == enabled
    agy = AgyCliRunner(command=sys.executable, **options)
    monkeypatch.setattr("jarvis.brain.phone_cli.cli_env", lambda _: {"HOME": str(tmp_path)})
    proc = AsyncMock(side_effect=OSError("simulated"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", proc)
    with pytest.raises(OSError):
        await agy.run("test")
    args = proc.await_args.args
    assert ("--effort" in args) == enabled
    if enabled:
        assert args[args.index("--effort") + 1] == "low"
    assert ("--disable-slash-commands" in args) == phone
    assert "--dangerously-skip-permissions" not in args
