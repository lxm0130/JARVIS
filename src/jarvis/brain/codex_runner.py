"""Headless OpenAI Codex CLI (`codex exec`) brain backend for JARVIS."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from jarvis.hub.session_hub import SessionHub

_CODEX_PROMPT_TEMPLATE = """You are operating the user's rooted Android phone through the `jarvis-android` MCP server.

User instruction from the phone interaction box:
{goal}

Rules:
1. Use ONLY the `jarvis-android` MCP tools (`get_screen`, `get_foreground`, `tap`, `swipe`, `input_text`, `keyevent`, `start_activity`, `wait_for_screen_settle`, `request_phone_approval`, `reply_to_user`).
2. Before acting, inspect the screen with `get_screen` / `get_foreground` unless the action is a direct app launch (`start_activity`) or simple keyevent.
3. If any tool returns `status: "confirmation_required"` with an `approval_id`, call `request_phone_approval(...)` first so the user can approve on their phone, and ONLY retry with that `approval_id` if `approved` is true.
4. Keep your final response concise (in Chinese if the user wrote Chinese) and call `reply_to_user` or output the final summary clearly.
"""


@dataclass(frozen=True)
class CodexRunResult:
    ok: bool
    output: str
    stopped_reason: str


def _format_codex_error(raw: str, returncode: int) -> str:
    lower = raw.lower()
    if "not logged in" in lower or "login" in lower and "auth" in lower or "unauthorized" in lower or "401" in lower:
        return "Codex CLI 认证失败或未登录：请在宿主机终端运行 `codex login`（或检查 OPENAI_API_KEY）后重试。"
    snippet = raw.strip() or f"codex exited with code {returncode}"
    return f"Codex 执行失败：{snippet[:400]}"


class CodexCliRunner:
    """Executes user goals via headless `codex exec` using configured MCP `jarvis-android`."""

    def __init__(
        self,
        command: str = "codex",
        phone_token: str = "",
        *,
        model: str | None = None,
        phone_effort: str = "low",
        sandbox: str = "read-only",
        timeout_seconds: float = 180.0,
        hub: SessionHub | None = None,
    ) -> None:
        self.phone_token = phone_token
        self.visual_plan = None
        self.command = command
        self.model = model
        self.phone_effort = phone_effort
        self.sandbox = sandbox
        self.timeout_seconds = timeout_seconds
        self.hub = hub

    def _resolve_binary(self) -> str | None:
        return shutil.which(self.command)

    def build_argv(self, binary: str, output_file: Path) -> list[str]:
        argv = [
            binary,
            "exec",
            "--skip-git-repo-check",
            "--sandbox",
            self.sandbox,
            "--ephemeral",
            "--color",
            "never",
            "-o",
            str(output_file),
        ]
        if self.phone_token:
            from jarvis.brain.phone_cli import MCP, phone_tools

            if self.phone_effort in {"low", "medium", "high"}:
                argv.extend(["-c", f'model_reasoning_effort="{self.phone_effort}"'])
            argv.extend(["--disable","shell_tool","-c", f'mcp_servers.jarvis-android.url="{MCP}"',
                         "-c",'mcp_servers.jarvis-android.bearer_token_env_var="JARVIS_MCP_AUTH_TOKEN"',
                         "-c","mcp_servers.jarvis-android.required=true"])
            for tool in phone_tools(interactive=self.hub is not None):
                argv.extend(["-c", f'mcp_servers.jarvis-android.tools.{tool}.approval_mode="approve"'])
        if self.model and self.model != "default":
            argv.extend(["--model", self.model])
        # Read prompt from stdin ("-") so multiline / CJK prompts never hit shell arg limits
        argv.append("-")
        return argv

    async def run(self, goal: str, *, model_label: str = "Codex") -> CodexRunResult:
        binary = self._resolve_binary()
        if binary is None:
            msg = (
                f"未找到 Codex CLI (`{self.command}`)。"
                "请先安装 OpenAI Codex CLI 并运行 `codex login` 登录，同时在 ~/.codex/config.toml 中注册 jarvis-android MCP。"
            )
            if self.hub is not None:
                await self.hub.post_assistant_reply(msg, kind="alert")
            return CodexRunResult(ok=False, output=msg, stopped_reason="codex_not_found")

        before_reply_count = (
            len([m for m in self.hub.snapshot().messages if m.role == "assistant" and m.kind == "reply"])
            if self.hub is not None
            else 0
        )

        with tempfile.TemporaryDirectory(prefix="jarvis_codex_") as tmp_dir:
            out_file = Path(tmp_dir) / "last_message.txt"
            argv = self.build_argv(binary, out_file)
            options = {}
            if self.phone_token:
                from jarvis.brain.phone_cli import cli_env, phone_prompt

                prompt = phone_prompt(goal, interactive=self.hub is not None)
                if self.visual_plan:
                    prompt = self.visual_plan.prompt
                options = {"cwd":tmp_dir, "env":dict(cli_env("codex"), JARVIS_MCP_AUTH_TOKEN=self.phone_token)}
            else:
                prompt = _CODEX_PROMPT_TEMPLATE.format(goal=goal.strip())
            try:
                if self.hub is not None:
                    await self.hub.set_running_goal(goal)
                    await self.hub.post_assistant_reply(f"正在使用 [{model_label}] 处理：{goal}", kind="step")
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    **options,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                comm_task = asyncio.create_task(proc.communicate(input=prompt.encode("utf-8")))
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
                        return CodexRunResult(
                            ok=False,
                            output="任务已被用户急停中止。",
                            stopped_reason="user_aborted",
                        )

                    if elapsed >= self.timeout_seconds:
                        proc.terminate()
                        try:
                            await asyncio.wait_for(comm_task, timeout=3.0)
                        except asyncio.TimeoutError:
                            proc.kill()
                            await comm_task
                        timeout_msg = f"Codex 执行超时（>{int(self.timeout_seconds)}s），已安全中止。"
                        if self.hub is not None:
                            await self.hub.post_assistant_reply(timeout_msg, kind="alert")
                        return CodexRunResult(ok=False, output=timeout_msg, stopped_reason="timeout")

                    await asyncio.sleep(poll_step)
                    elapsed += poll_step

                stdout_b, stderr_b = await comm_task
                stdout_text = stdout_b.decode("utf-8", errors="replace").strip()
                stderr_text = stderr_b.decode("utf-8", errors="replace").strip()

                if self.phone_token and (proc.returncode != 0 or "MCP tool call cancelled" in stderr_text or " (failed)" in stderr_text):
                    msg = "Codex 执行失败或工具需要交互审批，未确认完成。"
                    if self.hub:
                        await self.hub.post_assistant_reply(msg, kind="alert")
                    return CodexRunResult(ok=False, output=msg, stopped_reason="codex_error")
                if proc.returncode != 0:
                    err = stderr_text or stdout_text
                    msg = _format_codex_error(err, proc.returncode or 1)
                    if self.hub is not None:
                        await self.hub.post_assistant_reply(msg, kind="alert")
                    return CodexRunResult(ok=False, output=msg, stopped_reason="codex_error")

                last_msg = ""
                if out_file.is_file():
                    with contextlib.suppress(OSError):
                        last_msg = out_file.read_text(encoding="utf-8", errors="replace").strip()

                after_reply_count = (
                    len([m for m in self.hub.snapshot().messages if m.role == "assistant" and m.kind == "reply"])
                    if self.hub is not None
                    else 0
                )
                if self.phone_token and not (last_msg or stdout_text) and after_reply_count == before_reply_count:
                    msg = "Codex 未返回执行结果，无法确认任务已完成。"
                    if self.hub:
                        await self.hub.post_assistant_reply(msg, kind="alert")
                    return CodexRunResult(ok=False, output=msg, stopped_reason="empty_output")
                final_text = last_msg or stdout_text or "已完成指令。"
                if self.visual_plan:
                    final_text = await self.visual_plan.execute(final_text)
                if self.hub is not None and after_reply_count == before_reply_count:
                    await self.hub.post_assistant_reply(final_text[:1500], kind="reply")
                return CodexRunResult(ok=True, output=final_text, stopped_reason="done")
            finally:
                if self.hub is not None:
                    await self.hub.set_running_goal(None)
