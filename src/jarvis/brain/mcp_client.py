"""MCP Client wrapper supporting Streamable HTTP (LAN/Tailscale), stdio, and in-process mock."""

from __future__ import annotations

import json
import sys
from abc import ABC, abstractmethod
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from jarvis.mcp_server.server import AtomicControlService
from jarvis.models.actions import ActionResult
from jarvis.models.screen import ForegroundInfo, ScreenCapture


class ControlClient(ABC):
    """Unified client interface used by AgentOrchestrator to invoke atomic MCP tools."""

    async def __aenter__(self) -> ControlClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    @abstractmethod
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call an atomic tool by name and return its structured JSON payload."""

    async def get_screen(self, allow_cached: bool = False) -> ScreenCapture:
        data = await self.call_tool("get_screen", {"allow_cached": allow_cached})
        return ScreenCapture.model_validate(data)

    async def wait_for_screen_settle(
        self, previous_dhash: str = "", max_wait_ms: int = 1200
    ) -> tuple[ScreenCapture, bool]:
        data = await self.call_tool(
            "wait_for_screen_settle",
            {"previous_dhash": previous_dhash, "max_wait_ms": max_wait_ms},
        )
        return ScreenCapture.model_validate(data["screen"]), bool(data.get("changed", True))

    async def get_foreground(self) -> ForegroundInfo:
        data = await self.call_tool("get_foreground", {})
        return ForegroundInfo.model_validate(data)

    async def execute_action(self, action: str, arguments: dict[str, Any]) -> ActionResult:
        data = await self.call_tool(action, arguments)
        return ActionResult.model_validate(data)


class InProcessControlClient(ControlClient):
    """Direct in-process client for zero-overhead unit tests and local dry-runs."""

    def __init__(self, service: AtomicControlService) -> None:
        self.service = service

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        fn = getattr(self.service, name, None)
        if fn is None:
            raise ValueError(f"Unknown atomic tool: {name}")
        return await fn(**args)


class MCPControlClient(ControlClient):
    """Real MCP protocol client connecting over Streamable HTTP (local/LAN/Tailscale) or stdio."""

    def __init__(
        self,
        *,
        transport: str = "streamable-http",
        url: str = "http://127.0.0.1:8765/mcp",
        auth_token: str = "",
        stdio_command: str | None = None,
        stdio_args: list[str] | None = None,
    ) -> None:
        self.transport = transport
        self.url = url
        self.auth_token = auth_token
        self.stdio_command = stdio_command or sys.executable
        self.stdio_args = stdio_args or ["-m", "jarvis.cli", "serve", "--transport", "stdio"]
        self._stack = AsyncExitStack()
        self._session: ClientSession | None = None

    async def __aenter__(self) -> MCPControlClient:
        if self.transport == "stdio":
            params = StdioServerParameters(command=self.stdio_command, args=self.stdio_args)
            read_stream, write_stream = await self._stack.enter_async_context(stdio_client(params))
        elif self.transport == "streamable-http":
            headers = {"Authorization": f"Bearer {self.auth_token}"} if self.auth_token else None
            http_client = await self._stack.enter_async_context(
                create_mcp_http_client(headers=headers)
            )
            read_stream, write_stream = await self._stack.enter_async_context(
                streamable_http_client(url=self.url, http_client=http_client)
            )
        else:
            raise ValueError(f"Unsupported MCP client transport: {self.transport}")

        self._session = await self._stack.enter_async_context(ClientSession(read_stream, write_stream))
        await self._session.initialize()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self._stack.aclose()
        self._session = None

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._session is None:
            raise RuntimeError("MCPControlClient must be used inside an `async with` block")
        result = await self._session.call_tool(name, arguments or {})
        structured = getattr(result, "structured_content", None)
        if structured is None:
            structured = getattr(result, "structuredContent", None)
        if structured is None:
            text = next((b.text for b in result.content if getattr(b, "text", None)), None)
            if text is None:
                raise RuntimeError(f"MCP tool '{name}' returned empty content")
            structured = json.loads(text)
        data = dict(structured)
        if name in {"get_screen", "wait_for_screen_settle"}:
            image = next((b for b in result.content if b.type == "image"), None)
            if image is not None:
                frame = dict(data["screen"]) if name == "wait_for_screen_settle" else data
                frame["image_base64"] = image.data
                if name == "wait_for_screen_settle":
                    data["screen"] = frame
        return data
