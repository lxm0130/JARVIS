"""Bearer Token authentication and safe network binding checks for LAN/Tailscale MCP."""

from __future__ import annotations

import secrets
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def validate_network_binding(host: str, auth_token: str) -> None:
    """Prevent accidental unauthenticated exposure on LAN/Tailscale/public interfaces."""
    normalized = host.strip().lower()
    if normalized not in _LOCAL_HOSTS:
        if not auth_token or auth_token == "change-me-to-a-strong-random-token":
            raise ValueError(
                f"Refusing to bind MCP HTTP server to non-local host '{host}' without a strong "
                "JARVIS_MCP_AUTH_TOKEN. Set a unique token or bind to 127.0.0.1 / your Tailscale IP."
            )


class BearerAuthMiddleware:
    """ASGI middleware enforcing `Authorization: Bearer <token>` on MCP HTTP requests."""

    def __init__(self, app: ASGIApp, expected_token: str) -> None:
        self.app = app
        self.expected_token = expected_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.expected_token:
            await self.app(scope, receive, send)
            return

        # Health endpoint remains read-only and unauthenticated? Keep even health authenticated
        # unless explicitly localhost-only to minimize attack surface on LAN.
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth_raw = headers.get(b"authorization", b"").decode("latin-1").strip()
        prefix = "Bearer "
        token = auth_raw[len(prefix) :] if auth_raw.startswith(prefix) else ""

        if not token or not secrets.compare_digest(token, self.expected_token):
            resp: Any = JSONResponse(
                {"error": "Unauthorized: missing or invalid Bearer token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await resp(scope, receive, send)
            return

        await self.app(scope, receive, send)
