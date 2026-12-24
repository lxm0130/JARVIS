"""Starlette HTTP + WebSocket routes for the JARVIS Mobile PWA Interaction Box."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.types import ASGIApp
from starlette.websockets import WebSocket, WebSocketDisconnect

from jarvis.hub.session_hub import SessionHub

_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _token_valid(provided: str, expected: str) -> bool:
    if not expected:
        return True
    return bool(provided) and secrets.compare_digest(provided, expected)


def _extract_http_token(request: Request) -> str:
    auth = request.headers.get("authorization", "").strip()
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return request.query_params.get("token", "").strip()


def build_hub_app(
    hub: SessionHub,
    *,
    auth_token: str = "",
    mcp_app: ASGIApp | None = None,
) -> Starlette:
    """Build a unified ASGI app hosting the Mobile PWA (/), WebSocket (/ws), REST (/api/*),
    and optionally the MCP Streamable HTTP endpoint (/mcp).
    """

    async def index(_: Request) -> Response:
        return FileResponse(_STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    async def manifest(_: Request) -> Response:
        return FileResponse(_STATIC_DIR / "manifest.json", media_type="application/manifest+json")

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "service": "jarvis-hub"})

    async def get_snapshot(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return JSONResponse(hub.snapshot().model_dump())

    async def post_message(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text:
            return JSONResponse({"error": "text is required"}, status_code=400)
        source = "voice" if body.get("source") == "voice" else "text"
        msg = await hub.post_user_message(text, source=source)
        return JSONResponse(msg.model_dump())

    async def resolve_approval(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        approval_id = request.path_params["approval_id"]
        body = await request.json()
        approved = bool(body.get("approved", False))
        item = await hub.resolve_approval(approval_id, approved)
        if item is None:
            return JSONResponse({"error": "Approval not found"}, status_code=404)
        return JSONResponse(item.model_dump())

    async def post_abort(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        await hub.request_abort()
        return JSONResponse({"ok": True, "abort_requested": True})

    async def ws_endpoint(websocket: WebSocket) -> None:
        token = websocket.query_params.get("token", "").strip()
        if not token:
            auth = websocket.headers.get("authorization", "").strip()
            if auth.startswith("Bearer "):
                token = auth[7:].strip()
        if not _token_valid(token, auth_token):
            await websocket.close(code=4401)
            return

        await websocket.accept()
        await hub.register_ws(websocket)
        try:
            while True:
                data = await websocket.receive_json()
                msg_type = data.get("type")
                if msg_type == "user_message" and data.get("text"):
                    source = "voice" if data.get("source") == "voice" else "text"
                    await hub.post_user_message(str(data["text"]), source=source)
                elif msg_type == "approval":
                    await hub.resolve_approval(str(data.get("approval_id", "")), bool(data.get("approved")))
                elif msg_type == "abort":
                    await hub.request_abort()
        except WebSocketDisconnect:
            pass
        finally:
            hub.unregister_ws(websocket)

    routes: list[Route | WebSocketRoute | Mount] = [
        Route("/", index, methods=["GET"]),
        Route("/manifest.json", manifest, methods=["GET"]),
        Route("/api/health", health, methods=["GET"]),
        Route("/api/snapshot", get_snapshot, methods=["GET"]),
        Route("/api/messages", post_message, methods=["POST"]),
        Route("/api/approvals/{approval_id}", resolve_approval, methods=["POST"]),
        Route("/api/abort", post_abort, methods=["POST"]),
        WebSocketRoute("/ws", ws_endpoint),
    ]

    lifespan = None
    if mcp_app is not None:
        # Unwrap ASGI middlewares (e.g. BearerAuthMiddleware) to preserve MCP StreamableHTTP lifespan
        inner_app: Any = mcp_app
        while not hasattr(inner_app, "router") and hasattr(inner_app, "app"):
            inner_app = inner_app.app
        sub_router: Any = getattr(inner_app, "router", None)
        if sub_router is not None and hasattr(sub_router, "lifespan_context"):
            @asynccontextmanager
            async def _combined_lifespan(app: Starlette) -> AsyncIterator[None]:
                del app
                async with sub_router.lifespan_context(inner_app):
                    yield

            lifespan = _combined_lifespan

        routes.append(Mount("/", app=mcp_app))

    return Starlette(routes=routes, lifespan=lifespan)
