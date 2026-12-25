"""Data models for the JARVIS Session Hub and Mobile PWA interaction box."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    id: str
    role: Literal["user", "assistant", "system"]
    text: str
    source: Literal["text", "voice", "system"] = "text"
    kind: Literal["message", "step", "reply", "alert"] = "message"
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ApprovalItem(BaseModel):
    approval_id: str
    action: str
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str
    status: Literal["pending", "approved", "rejected", "expired"] = "pending"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ModelProfileInfo(BaseModel):
    """Sanitized model profile metadata exposed to PWA and Android overlay (never contains API keys)."""

    id: str
    label: str
    provider: str
    backend: Literal["openai", "gemini", "codex", "agy"]
    model: str
    available: bool = True
    unavailable_reason: str = ""


class HubSnapshot(BaseModel):
    running_goal: str | None = None
    abort_requested: bool = False
    connected_clients: int = 0
    active_model_id: str = ""
    available_models: list[ModelProfileInfo] = Field(default_factory=list)
    messages: list[ChatMessage] = Field(default_factory=list)
    pending_approvals: list[ApprovalItem] = Field(default_factory=list)
