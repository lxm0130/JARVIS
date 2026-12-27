"""Headless Google Antigravity CLI (`agy -p`) brain backend for VPS deployments."""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass

from jarvis.hub.session_hub import SessionHub

_AGY_PROMPT_TEMPLATE = """You are operating the user's rooted Android phone through the `jarvis-android` MCP server.

User instruction from the phone interaction box:
{goal}

Rules:
1. Use ONLY the `jarvis-android` MCP tools (`get_screen`, `get_foreground`, `tap`, `swipe`, `input_text`, `keyevent`, `start_activity`, `wait_for_screen_settle`, `request_phone_approval`, `reply_to_user`).
2. Before acting, inspect the screen with `get_screen` / `get_foreground` unless the action is a direct app launch (`start_activity`) or simple keyevent.
3. If any tool returns `status: "confirmation_required"` with an `approval_id`, call `request_phone_approval(...)` first so the user can approve on their phone, and ONLY retry with that `approval_id` if `approved` is true.
4. Keep your final response concise (in Chinese if the user wrote Chinese) and call `reply_to_user` or output the final summary clearly.
"""


@dataclass(frozen=True)
class AgyRunResult:
    ok: bool
    output: str
    stopped_reason: str


def _format_agy_error(raw: str, returncode: int) -> str:
    lower = raw.lower()
    if "authentication required" in lower or "not signed in" in lower:
        return (
            "Antigravity 登录态不可用：systemd 后台无法访问桌面 Keyring 或未登录。"
            "可在悬浮框顶部切换为 OpenRouter / Gemini 直连 / Codex，或在终端检查 `agy login --status`。"
        )
    if "user location is not supported" in lower:
        return (
            "Antigravity 拒绝了当前服务器所在地区（FAILED_PRECONDITION）。"
            "请在悬浮框顶部切换至 OpenRouter 或 Codex 模型，或部署在受支持地区。"
        )
    snippet = raw.strip() or f"agy exited with code {returncode}"
    return f"Antigravity 执行失败：{snippet[:400]}"


class AgyCliRunner:
    """Executes user goals via headless `agy -p` using the host's logged-in Antigravity quota."""

    def __init__(
        self,
        command: str = "agy",
        phone_token: str = "",
        *,
        model: str | None = None,
        phone_effort: str = "low",
        timeout_seconds: float = 180.0,
        hub: SessionHub | None = None,
    ) -> None:
        self.phone_token = phone_token
        self.visual_plan = None
        self.command = command
        self.model = model
        self.phone_effort = phone_effort
        self.timeout_seconds = timeout_seconds
        self.hub = hub

    def _resolve_binary(self) -> str | None:
        return shutil.which(self.command)

    async def run(self, goal: str, *, model_label: str = "Antigravity") -> AgyRunResult:
        binary = self._resolve_binary()
        if binary is None:
            msg = (
                f"未找到 Antigravity CLI (`{self.command}`)。"
                "请在 VPS 上执行: curl -fsSL https://antigravity.google/cli/install.sh | bash "
                "并运行 `agy login --no-browser` 完成登录。"
            )
            if self.hub is not None:
                await self.hub.post_assistant_reply(msg, kind="alert")
            return AgyRunResult(ok=False, output=msg, stopped_reason="agy_not_found")

        before_reply_count = (
            len([m for m in self.hub.snapshot().messages if m.role == "assistant" and m.kind == "reply"])
            if self.hub is not None
            else 0
        )

        argv = [binary]
        options = {}
        config = None
        if self.phone_token:
            from jarvis.brain.phone_cli import agy_config, agy_settings, cli_env, phone_prompt

            interactive = self.hub is not None
            env = cli_env("agy")
            argv.extend(["--sandbox", "--settings", agy_settings(interactive=interactive)])
            if self.phone_effort in {"low", "medium", "high"}:
                argv.extend(["--effort", self.phone_effort])
            argv.append("--disable-slash-commands")
            prompt = phone_prompt(goal, interactive=interactive)
            if self.visual_plan:
                prompt = self.visual_plan.prompt
            options = {"env":env, "cwd":env["HOME"], "stdin":asyncio.subprocess.DEVNULL}
            config = agy_config(env, self.phone_token)
        else:
            prompt = _AGY_PROMPT_TEMPLATE.format(goal=goal.strip())
        if self.model and self.model != "default":
            argv.extend(["--model", self.model])
        argv.extend(["-p", prompt])

        try:
            if self.hub is not None:
                await self.hub.set_running_goal(goal)
                await self.hub.post_assistant_reply(f"正在使用 [{model_label}] 处理：{goal}", kind="step")
            proc = await asyncio.create_subprocess_exec(
                *argv, **options, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            comm_task = asyncio.create_task(proc.communicate())
            elapsed = 0.0
            poll_step = 0.25

            while not comm_task.done():
                if self.hub is not None and self.hub.abort_requested:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(comm_task, timeout=3.0)
                    except asyncio.TimeoutError:
                        proc.kill()
                        await comm_task
                    return AgyRunResult(ok=False, output="任务已被用户急停中止。", stopped_reason="user_aborted")

                if elapsed >= self.timeout_seconds:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(comm_task, timeout=3.0)
                    except asyncio.TimeoutError:
                        proc.kill()
                        await comm_task
                    timeout_msg = f"Antigravity 执行超时（>{int(self.timeout_seconds)}s），已安全中止。"
                    if self.hub is not None:
                        await self.hub.post_assistant_reply(timeout_msg, kind="alert")
                    return AgyRunResult(ok=False, output=timeout_msg, stopped_reason="timeout")

                await asyncio.sleep(poll_step)
                elapsed += poll_step

            stdout_b, stderr_b = await comm_task
            stdout_text = stdout_b.decode("utf-8", errors="replace").strip()
            stderr_text = stderr_b.decode("utf-8", errors="replace").strip()

            if proc.returncode != 0:
                err = stderr_text or stdout_text
                msg = "Agy 运行失败，请检查登录和沙箱兼容性。" if self.phone_token else _format_agy_error(err, proc.returncode or 1)
                if self.hub is not None:
                    await self.hub.post_assistant_reply(msg, kind="alert")
                return AgyRunResult(ok=False, output=msg, stopped_reason="agy_error")

            # Avoid duplicate reply if `agy` already called the `reply_to_user` MCP tool during the run
            after_reply_count = (
                len([m for m in self.hub.snapshot().messages if m.role == "assistant" and m.kind == "reply"])
                if self.hub is not None
                else 0
            )
            if "auto-denied" in stderr_text or (not stdout_text and after_reply_count == before_reply_count):
                msg = "Agy 工具权限被拒绝，未确认完成。" if "auto-denied" in stderr_text else "Agy 未返回执行结果，无法确认任务已完成。"
                if self.hub:
                    await self.hub.post_assistant_reply(msg, kind="alert")
                return AgyRunResult(ok=False, output=msg, stopped_reason="unconfirmed")
            final_text = stdout_text or "已完成指令。"
            if self.visual_plan:
                final_text = await self.visual_plan.execute(final_text)
            if self.hub is not None and after_reply_count == before_reply_count:
                await self.hub.post_assistant_reply(final_text[:1500], kind="reply")
            return AgyRunResult(ok=True, output=final_text, stopped_reason="done")
        finally:
            try:
                if self.hub is not None:
                    await self.hub.set_running_goal(None)
            finally:
                if config:
                    config.unlink(missing_ok=True)
