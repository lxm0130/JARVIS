"""Background Agent worker attached to SessionHub supporting both OpenAI VLM and Antigravity CLI (`agy`)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette

from jarvis.brain.agent import AgentOrchestrator
from jarvis.brain.agy_runner import AgyCliRunner
from jarvis.brain.fast_path import FastPathRouter
from jarvis.brain.mcp_client import InProcessControlClient
from jarvis.brain.vlm_provider import OpenAICompatibleVLMProvider
from jarvis.config import JarvisSettings
from jarvis.hub.session_hub import SessionHub
from jarvis.mcp_server.server import AtomicControlService


def start_hub_agent_worker(
    app: Starlette,
    *,
    hub: SessionHub,
    service: AtomicControlService,
    settings: JarvisSettings,
) -> None:
    """Attach a background task to Starlette lifespan that executes phone-box user messages."""
    vlm = (
        OpenAICompatibleVLMProvider(
            api_key=settings.vlm_api_key,
            model=settings.vlm_model,
            base_url=settings.vlm_base_url,
            timeout=settings.vlm_timeout_seconds,
        )
        if settings.brain_backend == "openai" and settings.vlm_api_key
        else None
    )
    agy_runner = (
        AgyCliRunner(
            command=settings.agy_command,
            timeout_seconds=settings.agy_timeout_seconds,
            hub=hub,
        )
        if settings.brain_backend == "agy"
        else None
    )
    fast_path = FastPathRouter()

    async def _worker_loop() -> None:
        client = InProcessControlClient(service)
        orchestrator = AgentOrchestrator(
            client=client,
            vlm=vlm,
            hub=hub,
            max_steps=settings.max_steps,
            stuck_threshold=settings.stuck_threshold,
            min_dhash_diff=settings.min_dhash_diff,
            post_action_wait_ms=settings.post_action_wait_ms,
            enable_fast_path=settings.enable_fast_path,
        )
        while True:
            msg = await hub.wait_for_user_message(timeout_seconds=60.0)
            if msg is None:
                continue
            try:
                if agy_runner is not None:
                    # Keep sub-second Fast-Path even when using Antigravity CLI backend
                    if settings.enable_fast_path and fast_path.match(msg.text) is not None:
                        await orchestrator.run(msg.text)
                    else:
                        await agy_runner.run(msg.text)
                else:
                    await orchestrator.run(msg.text)
            except Exception as exc:
                await hub.post_assistant_reply(f"执行出错：{exc}", kind="alert")

    prev_lifespan: Any = app.router.lifespan_context

    @asynccontextmanager
    async def _wrapped_lifespan(starlette_app: Starlette) -> AsyncIterator[None]:
        async with prev_lifespan(starlette_app):
            task = asyncio.create_task(_worker_loop(), name="jarvis-hub-agent-worker")
            try:
                yield
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app.router.lifespan_context = _wrapped_lifespan
