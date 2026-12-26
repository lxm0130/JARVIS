"""Cross-loop-safe real-time Session Hub connecting Mobile PWA, AgentOrchestrator, and MCP tools."""

from __future__ import annotations

import asyncio
import secrets
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from starlette.websockets import WebSocket

from jarvis.hub.models import ApprovalItem, ChatMessage, HubSnapshot, ModelProfileInfo


class SessionHub:
    """Central interaction broker for chat messages, voice transcripts, approvals, and abort signals.

    Safely bridges calls across event loops (e.g., MCP `stdio` running on the main thread
    while the embedded Mobile PWA Hub's `uvicorn` server runs on a background thread).
    """

    def __init__(self, max_messages: int = 200) -> None:
        self._messages: deque[ChatMessage] = deque(maxlen=max_messages)
        self._unread_user_ids: deque[str] = deque()
        self._msg_by_id: dict[str, ChatMessage] = {}
        self._waiters: set[asyncio.Future[ChatMessage]] = set()

        self._approvals: dict[str, ApprovalItem] = {}
        self._approval_futures: dict[str, asyncio.Future[bool]] = {}

        self._clients: dict[WebSocket, asyncio.AbstractEventLoop] = {}
        self._running_goal: str | None = None
        self._goal_generation = 0
        self._abort_requested: bool = False
        self._available_models: list[ModelProfileInfo] = []
        self._active_model_id: str = ""
        self._on_model_changed: Callable[[str], None] | None = None
        self._custom_openrouter_resolver: Callable[[str], ModelProfileInfo] | None = None
        self._openrouter_catalog_search: Callable[..., Awaitable[list[dict[str, Any]]]] | None = None

    @property
    def abort_requested(self) -> bool:
        return self._abort_requested

    @property
    def running_goal(self) -> str | None:
        return self._running_goal

    @property
    def goal_generation(self) -> int:
        """Identify the current task even when the next instruction has identical text."""
        return self._goal_generation

    @property
    def active_model_id(self) -> str:
        return self._active_model_id

    @property
    def available_models(self) -> list[ModelProfileInfo]:
        return list(self._available_models)

    def configure_models(
        self,
        models: list[ModelProfileInfo],
        active_model_id: str = "",
        *,
        on_model_changed: Callable[[str], None] | None = None,
        custom_openrouter_resolver: Callable[[str], ModelProfileInfo] | None = None,
        openrouter_catalog_search: Callable[..., Awaitable[list[dict[str, Any]]]] | None = None,
    ) -> None:
        """Configure selectable model profiles exposed to PWA & Android overlay."""
        self._available_models = list(models)
        self._on_model_changed = on_model_changed
        self._custom_openrouter_resolver = custom_openrouter_resolver
        self._openrouter_catalog_search = openrouter_catalog_search
        valid_ids = {m.id for m in self._available_models}
        if active_model_id and active_model_id in valid_ids:
            self._active_model_id = active_model_id
        elif self._active_model_id not in valid_ids:
            self._active_model_id = self._available_models[0].id if self._available_models else ""

    def _upsert_model_info(self, info: ModelProfileInfo) -> None:
        for idx, existing in enumerate(self._available_models):
            if existing.id == info.id:
                self._available_models[idx] = info
                return
        # Insert right after existing OpenRouter entries when possible
        insert_at = len(self._available_models)
        last_or = -1
        for idx, existing in enumerate(self._available_models):
            if existing.provider == "openrouter":
                last_or = idx
        if last_or >= 0:
            insert_at = last_or + 1
        self._available_models.insert(insert_at, info)

    async def refresh_phone_models(self, models: list[ModelProfileInfo], selected: str) -> None:
        self._available_models = models
        if any(m.id == selected and m.available for m in models):
            await self.set_active_model(selected)
        else:
            self._active_model_id = ""
            await self.broadcast({"type": "snapshot", "data": self.snapshot().model_dump()})

    async def select_custom_openrouter_model(self, raw_slug: str) -> ModelProfileInfo:
        """Dynamically register and switch to ANY OpenRouter model slug (e.g. `google/gemini-3-flash-preview`)."""
        if self._custom_openrouter_resolver is None:
            raise ValueError("服务端未启用自定义 OpenRouter 模型注册")
        info = self._custom_openrouter_resolver(raw_slug)
        if not info.available:
            reason = f"（{info.unavailable_reason}）" if info.unavailable_reason else ""
            raise ValueError(f"模型 [{info.label}] 当前不可用{reason}")
        self._upsert_model_info(info)
        return await self.set_active_model(info.id)

    async def search_openrouter_models(
        self,
        *,
        query: str = "",
        vision_only: bool = True,
        limit: int = 30,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        if self._openrouter_catalog_search is None:
            return []
        return await self._openrouter_catalog_search(
            query=query,
            vision_only=vision_only,
            limit=limit,
            force_refresh=force_refresh,
        )

    async def set_active_model(self, model_id: str) -> ModelProfileInfo:
        """Switch the active brain model profile and broadcast the change to all connected clients."""
        clean_id = model_id.strip()
        target = next((m for m in self._available_models if m.id == clean_id), None)
        if target is None and clean_id.startswith("openrouter:") and self._custom_openrouter_resolver is not None:
            resolved = self._custom_openrouter_resolver(clean_id)
            self._upsert_model_info(resolved)
            target = resolved
        if target is None:
            raise ValueError(f"未知模型配置：{clean_id}")
        if not target.available:
            reason = f"（{target.unavailable_reason}）" if target.unavailable_reason else ""
            raise ValueError(f"模型 [{target.label}] 当前不可用{reason}")

        self._active_model_id = target.id
        if self._on_model_changed is not None:
            self._on_model_changed(target.id)

        suffix = "（下一条指令生效）" if self._running_goal else ""
        msg = self._append_message(
            role="system",
            text=f"已切换模型为：{target.label}{suffix}",
            source="system",
            kind="step",
            metadata={"active_model_id": target.id},
        )
        await self.broadcast(
            {
                "type": "model_changed",
                "data": {
                    "active_model_id": target.id,
                    "model": target.model_dump(),
                    "available_models": [m.model_dump() for m in self._available_models],
                },
            }
        )
        await self.broadcast({"type": "message", "data": msg.model_dump()})
        return target

    def snapshot(self) -> HubSnapshot:
        pending = [item for item in self._approvals.values() if item.status == "pending"]
        return HubSnapshot(
            running_goal=self._running_goal,
            abort_requested=self._abort_requested,
            connected_clients=len(self._clients),
            active_model_id=self._active_model_id,
            available_models=list(self._available_models),
            messages=list(self._messages),
            pending_approvals=pending,
        )

    async def register_ws(self, ws: WebSocket) -> None:
        loop = asyncio.get_running_loop()
        self._clients[ws] = loop
        await ws.send_json({"type": "snapshot", "data": self.snapshot().model_dump()})

    def unregister_ws(self, ws: WebSocket) -> None:
        self._clients.pop(ws, None)

    async def _send_ws_safe(self, ws: WebSocket, event: dict[str, Any]) -> None:
        try:
            await ws.send_json(event)
        except Exception:
            self._clients.pop(ws, None)

    async def broadcast(self, event: dict[str, Any]) -> None:
        current_loop = asyncio.get_running_loop()
        for ws, ws_loop in list(self._clients.items()):
            if ws_loop.is_closed():
                self._clients.pop(ws, None)
                continue
            if ws_loop is current_loop:
                await self._send_ws_safe(ws, event)
            else:
                asyncio.run_coroutine_threadsafe(self._send_ws_safe(ws, event), ws_loop)

    async def set_overlay_hidden(self, hidden: bool) -> None:
        """Ask connected native overlays to temporarily hide during screenshot capture."""
        if not self._clients:
            return
        await self.broadcast({"type": "capture_visibility", "data": {"hidden": hidden}})

    async def set_running_goal(self, goal: str | None) -> None:
        self._goal_generation += 1
        self._running_goal = goal
        if goal is not None:
            self._abort_requested = False
        await self.broadcast(
            {
                "type": "status",
                "data": {
                    "running_goal": self._running_goal,
                    "abort_requested": self._abort_requested,
                },
            }
        )

    async def request_abort(self) -> None:
        self._goal_generation += 1
        self._abort_requested = True
        msg = self._append_message(
            role="system",
            text="已触发急停（Abort），正在中止当前任务。",
            source="system",
            kind="alert",
        )
        await self.broadcast({"type": "message", "data": msg.model_dump()})
        await self.broadcast(
            {
                "type": "status",
                "data": {
                    "running_goal": self._running_goal,
                    "abort_requested": True,
                },
            }
        )

    def clear_abort(self) -> None:
        self._abort_requested = False

    def _append_message(
        self,
        *,
        role: Literal["user", "assistant", "system"],
        text: str,
        source: Literal["text", "voice", "system"] = "text",
        kind: Literal["message", "step", "reply", "alert"] = "message",
        metadata: dict[str, Any] | None = None,
    ) -> ChatMessage:
        msg = ChatMessage(
            id=f"msg_{secrets.token_hex(6)}",
            role=role,
            text=text.strip(),
            source=source,
            kind=kind,
            metadata=metadata or {},
        )
        self._messages.append(msg)
        self._msg_by_id[msg.id] = msg
        return msg

    async def post_user_message(
        self,
        text: str,
        *,
        source: Literal["text", "voice"] = "text",
    ) -> ChatMessage:
        msg = self._append_message(role="user", text=text, source=source, kind="message")
        self._unread_user_ids.append(msg.id)
        for fut in list(self._waiters):
            self._waiters.discard(fut)
            if not fut.done():
                fut.get_loop().call_soon_threadsafe(fut.set_result, msg)
        await self.broadcast({"type": "message", "data": msg.model_dump()})
        return msg

    async def post_assistant_reply(
        self,
        text: str,
        *,
        kind: Literal["reply", "step", "alert"] = "reply",
        metadata: dict[str, Any] | None = None,
    ) -> ChatMessage:
        role: Literal["assistant", "system"] = "system" if kind == "step" else "assistant"
        msg = self._append_message(
            role=role,
            text=text,
            source="system",
            kind=kind,
            metadata=metadata,
        )
        await self.broadcast({"type": "message", "data": msg.model_dump()})
        return msg

    def pop_unread_user_messages(self, *, mark_read: bool = True) -> list[ChatMessage]:
        items: list[ChatMessage] = []
        if mark_read:
            while self._unread_user_ids:
                mid = self._unread_user_ids.popleft()
                if mid in self._msg_by_id:
                    items.append(self._msg_by_id[mid])
        else:
            for mid in self._unread_user_ids:
                if mid in self._msg_by_id:
                    items.append(self._msg_by_id[mid])
        return items

    async def wait_for_user_message(self, timeout_seconds: float = 30.0) -> ChatMessage | None:
        """Wait until the user sends an instruction from the phone interaction box."""
        existing = self.pop_unread_user_messages(mark_read=True)
        if existing:
            return existing[-1]

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[ChatMessage] = loop.create_future()
        self._waiters.add(fut)
        try:
            msg = await asyncio.wait_for(fut, timeout=timeout_seconds)
            self.pop_unread_user_messages(mark_read=True)
            return msg
        except asyncio.TimeoutError:
            self._waiters.discard(fut)
            return None

    async def request_approval(
        self,
        action: str,
        args: dict[str, Any],
        reason: str,
        *,
        approval_id: str | None = None,
        timeout_seconds: float = 120.0,
    ) -> bool:
        """Push an interactive high-risk confirmation card to the phone UI and await response."""
        aid = approval_id or f"hub_appr_{secrets.token_hex(6)}"
        if aid in self._approvals:
            return False
        item = ApprovalItem(approval_id=aid, action=action, args=args, reason=reason, status="pending")
        self._approvals[aid] = item
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._approval_futures[aid] = fut

        try:
            await self.broadcast({"type": "approval_required", "data": item.model_dump()})
            approved = await asyncio.wait_for(fut, timeout=timeout_seconds)
            return bool(approved)
        except asyncio.TimeoutError:
            return False
        finally:
            self._approval_futures.pop(aid, None)
            self._approvals.pop(aid, None)
            if item.status == "pending":
                item.status = "expired"
                await self.broadcast({"type": "approval_resolved", "data": item.model_dump()})

    async def resolve_approval(self, approval_id: str, approved: bool) -> ApprovalItem | None:
        item = self._approvals.get(approval_id)
        fut = self._approval_futures.get(approval_id)
        if item is None or item.status != "pending" or fut is None or fut.done():
            return None
        item.status = "approved" if approved else "rejected"

        def deliver() -> None:
            if not fut.done():
                fut.set_result(approved)

        fut.get_loop().call_soon_threadsafe(deliver)
        await self.broadcast({"type": "approval_resolved", "data": item.model_dump()})
        return item
