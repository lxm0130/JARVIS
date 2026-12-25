"""Starlette HTTP + WebSocket routes for the JARVIS Mobile PWA Interaction Box."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.types import ASGIApp
from starlette.websockets import WebSocket, WebSocketDisconnect

from jarvis.hub.session_hub import SessionHub
from jarvis.hub.voice import VoiceTranscriber

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_MAX_VOICE_BYTES = 10 * 1024 * 1024  # 10 MB safety cap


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
    phone_registry: Any = None,
    vision_driver: Any = None,
    voice_transcriber: VoiceTranscriber | None = None,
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

    async def get_models(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return JSONResponse(
            {
                "active_model_id": hub.active_model_id,
                "models": [m.model_dump() for m in hub.available_models],
            }
        )

    from jarvis.brain.phone_cli import GoogleLogin, login_state

    google = GoogleLogin()

    def phone_denied(request: Request) -> bool:
        return (not phone_registry or not auth_token or not request.client
                or request.client.host != "127.0.0.1"
                or not _token_valid(request.headers.get("authorization", ""), "Bearer " + auth_token))

    async def phone_cli(request: Request) -> JSONResponse:
        if phone_denied(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if request.method == "POST":
            url = await google.start()
            return JSONResponse({"url":url}, status_code=200 if url else 409,
                                headers={"Cache-Control":"no-store"})
        return JSONResponse({k:await login_state(k) for k in ("codex","agy")},
                            headers={"Cache-Control":"no-store"})

    async def phone_provider(request: Request) -> JSONResponse:
        if phone_denied(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) - {"provider", "model", "key", "remove"}:
                raise ValueError
            fields = [body.get(k, "") for k in ("provider", "model", "key")]
            if not all(isinstance(v, str) for v in fields):
                raise ValueError
            selected = phone_registry.configure_phone(*fields, remove=body.get("remove") is True)
            await hub.refresh_phone_models(phone_registry.list_public_info(), selected)
        except (ValueError, OSError):
            return JSONResponse({"error": "Invalid provider settings"}, status_code=400)
        return await get_models(request)

    from pydantic import ValidationError

    from jarvis.executor.vision_config import VisionEngineConfig

    def _vision_editable(request: Request) -> bool:
        return not phone_denied(request) and vision_driver is not None

    def _unknown_vision_payload(editable: bool, reason: str = "") -> dict[str, Any]:
        return {
            "mode": "unknown",
            "actual_source": "unknown",
            "available": False,
            "started": False,
            "live": False,
            "keyframe_filter": False,
            "keyframes": 0,
            "duplicates": 0,
            "fallback": 0,
            "recent_keyframes_1m": 0,
            "recent_duplicates_1m": 0,
            "last_frame_age_ms": None,
            "degrade_reason": reason,
            "fallback_always_on": True,
            "editable": editable,
        }

    async def get_vision(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        editable = _vision_editable(request)
        if vision_driver is None:
            return JSONResponse(
                _unknown_vision_payload(False, "driver_unavailable"),
                headers={"Cache-Control": "no-store"},
            )
        try:
            data = dict(await vision_driver.get_vision_status())
            data["editable"] = editable
            return JSONResponse(data, headers={"Cache-Control": "no-store"})
        except Exception:
            return JSONResponse(
                _unknown_vision_payload(editable, "daemon_unreachable"),
                headers={"Cache-Control": "no-store"},
            )

    async def post_vision_config(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if not _vision_editable(request):
            return JSONResponse(
                {"error": "Vision settings are read-only outside local phone Termux mode"},
                status_code=403,
            )
        try:
            raw = await request.json()
            if not isinstance(raw, dict):
                raise ValueError("JSON object expected")
            validated = VisionEngineConfig.model_validate(raw)
        except (ValueError, ValidationError) as exc:
            return JSONResponse({"error": f"Invalid vision config: {exc}"}, status_code=400)
        try:
            data = dict(await vision_driver.update_vision_config(validated.model_dump()))
            data["editable"] = True
            return JSONResponse(data, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    async def post_vision_stop(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if not _vision_editable(request):
            return JSONResponse(
                {"error": "Vision control is read-only outside local phone Termux mode"},
                status_code=403,
            )
        try:
            data = dict(await vision_driver.stop_vision_capture())
            data["editable"] = True
            return JSONResponse(data, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    async def post_vision_reset(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if not _vision_editable(request):
            return JSONResponse(
                {"error": "Vision settings are read-only outside local phone Termux mode"},
                status_code=403,
            )
        try:
            data = dict(await vision_driver.reset_vision_config())
            data["editable"] = True
            return JSONResponse(data, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    async def post_select_model(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await request.json()
        custom_model = str(body.get("custom_model", "")).strip()
        provider = str(body.get("provider", "")).strip().lower()
        model_id = str(body.get("model_id", "")).strip()

        try:
            if custom_model and (provider in ("", "openrouter")):
                selected = await hub.select_custom_openrouter_model(custom_model)
            elif model_id:
                selected = await hub.set_active_model(model_id)
            else:
                return JSONResponse({"error": "model_id or custom_model is required"}, status_code=400)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        return JSONResponse(
            {
                "ok": True,
                "active_model_id": selected.id,
                "model": selected.model_dump(),
                "models": [m.model_dump() for m in hub.available_models],
            }
        )

    async def get_openrouter_models(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        q = request.query_params.get("q", "").strip()
        vision_only = request.query_params.get("vision_only", "true").lower() != "false"
        force_refresh = request.query_params.get("refresh", "false").lower() == "true"
        try:
            limit = int(request.query_params.get("limit", "30"))
        except ValueError:
            limit = 30
        try:
            items = await hub.search_openrouter_models(
                query=q,
                vision_only=vision_only,
                limit=limit,
                force_refresh=force_refresh,
            )
        except Exception as exc:
            return JSONResponse({"error": f"拉取 OpenRouter 模型目录失败：{exc}"}, status_code=502)
        return JSONResponse({"count": len(items), "models": items})

    async def post_voice(request: Request) -> JSONResponse:
        if not _token_valid(_extract_http_token(request), auth_token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if voice_transcriber is None:
            return JSONResponse(
                {
                    "error": (
                        "Voice transcription backend not configured "
                        "(set JARVIS_STT_API_KEY and JARVIS_STT_BASE_URL in .env)"
                    )
                },
                status_code=501,
            )

        content_type = request.headers.get("content-type", "")
        filename = "voice.m4a"
        mime_type = "audio/mp4"
        if "multipart/form-data" in content_type.lower():
            form = await request.form()
            upload = form.get("file")
            if not isinstance(upload, UploadFile):
                return JSONResponse({"error": "multipart form field 'file' is required"}, status_code=400)
            audio_bytes = await upload.read(_MAX_VOICE_BYTES + 1)
            filename = upload.filename or filename
            mime_type = upload.content_type or mime_type
        else:
            audio_bytes = await request.body()
            if content_type.lower().startswith("audio/"):
                mime_type = content_type.split(";", 1)[0].strip()

        if not audio_bytes:
            return JSONResponse({"error": "empty audio payload"}, status_code=400)
        if len(audio_bytes) > _MAX_VOICE_BYTES:
            return JSONResponse({"error": "audio payload exceeds 10 MB limit"}, status_code=413)

        try:
            transcript = (
                await voice_transcriber.transcribe(
                    audio_bytes,
                    filename=filename,
                    content_type=mime_type,
                )
            ).strip()
        except Exception as exc:
            return JSONResponse({"error": f"transcription failed: {exc}"}, status_code=502)

        if not transcript:
            return JSONResponse({"error": "no speech detected in audio"}, status_code=422)

        auto_submit = request.query_params.get("auto_submit", "true").lower() != "false"
        if auto_submit:
            msg = await hub.post_user_message(transcript, source="voice")
            return JSONResponse({"ok": True, "text": transcript, "message": msg.model_dump()})
        return JSONResponse({"ok": True, "text": transcript})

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
                elif msg_type == "select_model":
                    try:
                        custom_slug = str(data.get("custom_model", "")).strip()
                        if custom_slug:
                            await hub.select_custom_openrouter_model(custom_slug)
                        elif data.get("model_id"):
                            await hub.set_active_model(str(data["model_id"]))
                    except ValueError as exc:
                        await hub.post_assistant_reply(f"切换模型失败：{exc}", kind="alert")
        except WebSocketDisconnect:
            pass
        finally:
            hub.unregister_ws(websocket)

    routes: list[Route | WebSocketRoute | Mount] = [
        Route("/", index, methods=["GET"]),
        Route("/manifest.json", manifest, methods=["GET"]),
        Route("/api/health", health, methods=["GET"]),
        Route("/api/snapshot", get_snapshot, methods=["GET"]),
        Route("/api/phone/cli", phone_cli, methods=["GET", "POST"]),
        Route("/api/phone/provider", phone_provider, methods=["POST"]),
        Route("/api/vision", get_vision, methods=["GET"]),
        Route("/api/vision/config", post_vision_config, methods=["POST"]),
        Route("/api/vision/stop", post_vision_stop, methods=["POST"]),
        Route("/api/vision/reset", post_vision_reset, methods=["POST"]),
        Route("/api/models", get_models, methods=["GET"]),
        Route("/api/model", post_select_model, methods=["POST"]),
        Route("/api/openrouter/models", get_openrouter_models, methods=["GET"]),
        Route("/api/messages", post_message, methods=["POST"]),
        Route("/api/voice", post_voice, methods=["POST"]),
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
