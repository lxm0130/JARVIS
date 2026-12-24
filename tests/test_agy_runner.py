"""Unit tests for headless Antigravity CLI (`agy -p`) runner and phone abort cancellation."""

import asyncio
import sys

from jarvis.brain.agy_runner import AgyCliRunner
from jarvis.hub.session_hub import SessionHub


async def test_agy_runner_executes_and_posts_reply(monkeypatch) -> None:
    hub = SessionHub()
    runner = AgyCliRunner(command="fake-agy", timeout_seconds=10.0, hub=hub)
    monkeypatch.setattr(runner, "_resolve_binary", lambda: sys.executable)

    # Intercept subprocess creation to run a quick Python snippet printing a reply
    real_exec = asyncio.create_subprocess_exec

    async def _fake_exec(program, *args, **kwargs):
        del program, args
        return await real_exec(
            sys.executable,
            "-c",
            "print('已通过 Antigravity CLI 完成操作')",
            **kwargs,
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)

    res = await runner.run("打开系统设置")
    assert res.ok is True
    assert res.stopped_reason == "done"
    assert "Antigravity CLI" in res.output
    replies = [m for m in hub.snapshot().messages if m.role == "assistant" and m.kind == "reply"]
    assert len(replies) == 1
    assert "Antigravity CLI" in replies[0].text


async def test_agy_runner_aborts_cleanly_on_phone_emergency_stop(monkeypatch) -> None:
    hub = SessionHub()
    runner = AgyCliRunner(command="fake-agy", timeout_seconds=15.0, hub=hub)
    monkeypatch.setattr(runner, "_resolve_binary", lambda: sys.executable)

    real_exec = asyncio.create_subprocess_exec

    async def _slow_exec(program, *args, **kwargs):
        del program, args
        return await real_exec(
            sys.executable,
            "-c",
            "import time; time.sleep(10)",
            **kwargs,
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _slow_exec)

    async def _trigger_abort() -> None:
        await asyncio.sleep(0.35)
        await hub.request_abort()

    abort_task = asyncio.create_task(_trigger_abort())
    res = await runner.run("长时间任务")
    await abort_task

    assert res.ok is False
    assert res.stopped_reason == "user_aborted"


async def test_agy_runner_reports_missing_binary(monkeypatch) -> None:
    hub = SessionHub()
    runner = AgyCliRunner(command="nonexistent-agy", hub=hub)
    monkeypatch.setattr(runner, "_resolve_binary", lambda: None)

    res = await runner.run("测试")
    assert res.ok is False
    assert res.stopped_reason == "agy_not_found"
