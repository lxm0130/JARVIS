"""Short-lived stdio planner hosts. One independent conversation per request."""

import asyncio
import json
import tempfile
from pathlib import Path

from jarvis.brain.phone_cli import cli_env
from jarvis.brain.visual_plan import require


class PlannerHost:
    def __init__(self):
        self.proc = self.timer = self.folder = self.key = None
        self.seq = self.uses = 0
        self.lock = asyncio.Lock()

    async def close(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        proc, self.proc = self.proc, None
        if proc:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()
        if self.folder:
            self.folder.cleanup()
            self.folder = None

    async def _expire(self, seq):
        async with self.lock:
            if seq == self.seq:
                await self.close()

    async def _read(self):
        line = await self.proc.stdout.readline()
        require(line, "CLI exited")
        msg = json.loads(line)
        require("method" not in msg or "id" not in msg, "unexpected CLI request")
        return msg

    async def rpc(self, method, params):
        self.seq += 1
        payload = dict(jsonrpc="2.0", id=self.seq, method=method, params=params)
        self.proc.stdin.write(json.dumps(payload).encode() + b"\n")
        await self.proc.stdin.drain()
        while True:
            msg = await self._read()
            if msg.get("id") == self.seq:
                require("result" in msg, method)
                return msg["result"]
            if msg.get("method") == "session/update":
                event = msg["params"]
                if event["sessionId"] != self.session:
                    continue
                update = event["update"]
                require(update["sessionUpdate"] != "tool_call", "tool request")
                if update["sessionUpdate"] == "agent_message_chunk":
                    self.answer += update["content"].get("text", "")
                    require(len(self.answer) < 4096, "response limit")

    async def _start(self, kind, runner):
        key = kind, runner.command, runner.model, runner.phone_effort
        if self.proc and self.proc.returncode is None and self.key == key and self.uses < 6:
            return
        await self.close()
        self.folder = tempfile.TemporaryDirectory()
        self.key, self.uses = key, 0
        agy = kind == "agy"
        flags = (
            ["acp", "--sandbox", "--include-default-customizations=false"]
            if agy
            else ["app-server", "--disable", "shell_tool", "-c", "mcp_servers={}"]
        )
        self.proc = await asyncio.create_subprocess_exec(
            runner.command,
            *flags,
            env=cli_env(kind),
            cwd=self.folder.name,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=1024 * 1024,
        )
        info = await self.rpc(
            "initialize",
            {"protocolVersion": 1, "clientCapabilities": {}}
            if agy
            else {"clientInfo": {"name": "jarvis", "version": "1"}},
        )
        if agy:
            require(
                info["agentCapabilities"]["promptCapabilities"].get("image"), "image unsupported"
            )

    async def _turn(self, kind, runner, prompt, image):
        self.answer, self.session = "", None
        await self._start(kind, runner)
        self.uses += 1
        cwd = str(Path(self.folder.name) / str(self.uses))
        Path(cwd).mkdir(mode=0o700)
        model = runner.model if runner.model and runner.model != "default" else None
        if kind == "agy":
            info = await self.rpc("session/new", dict(cwd=cwd, mcpServers=[]))
            self.session = info["sessionId"]
            if model:
                await self.rpc("session/set_model", dict(sessionId=self.session, modelId=model))
            end = await self.rpc(
                "session/prompt",
                dict(
                    sessionId=self.session,
                    prompt=[
                        dict(type="text", text=prompt),
                        dict(type="image", mimeType=image.mime_type, data=image.data),
                    ],
                ),
            )
            require(end.get("stopReason") == "end_turn", "incomplete")
            return self.answer

        info = await self.rpc(
            "thread/start",
            dict(cwd=cwd, ephemeral=True, sandbox="read-only", approvalPolicy="never", model=model),
        )
        tid = info["thread"]["id"]
        params = dict(
            threadId=tid,
            input=[
                dict(type="text", text=prompt),
                dict(type="image", url=f"data:{image.mime_type};base64,{image.data}"),
            ],
        )
        if runner.phone_effort in ("low", "medium", "high"):
            params["effort"] = runner.phone_effort
        turn = (await self.rpc("turn/start", params))["turn"]["id"]
        while True:
            msg = await self._read()
            p = msg.get("params") or {}
            if p.get("threadId") != tid:
                continue
            if msg.get("method") == "item/completed" and p.get("turnId") == turn:
                item = p["item"]
                require(
                    item["type"] not in ("commandExecution", "mcpToolCall", "fileChange"),
                    "tool request",
                )
                if item["type"] == "agentMessage":
                    self.answer = item["text"]
            if msg.get("method") == "turn/completed" and p["turn"]["id"] == turn:
                require(p["turn"]["status"] == "completed", "incomplete")
                return self.answer

    async def ask(self, kind, runner, prompt, image, active):
        async with self.lock:
            if self.timer:
                self.timer.cancel()
            task = asyncio.create_task(self._turn(kind, runner, prompt, image))
            try:
                deadline = asyncio.get_running_loop().time() + min(60, runner.timeout_seconds)
                while not task.done():
                    require(active(), "cancelled")
                    require(asyncio.get_running_loop().time() < deadline, "timeout")
                    await asyncio.wait([task], timeout=0.2)
                result = task.result()
                self.timer = asyncio.get_running_loop().call_later(
                    60, lambda seq=self.seq: asyncio.create_task(self._expire(seq))
                )
                return result
            except BaseException:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await self.close()
                raise
            finally:
                self.answer = self.session = None
