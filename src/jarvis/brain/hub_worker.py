"""Background Agent worker attached to SessionHub with dynamic runtime model selection.

Supports live switching between:
- Direct Gemini Interactions API (`gemini`)
- OpenRouter / OpenAI-compatible VLM (`openai`)
- OpenAI Codex CLI headless (`codex`)
- Google Antigravity CLI headless (`agy`)
while preserving zero-LLM millisecond Fast-Path execution for simple navigation commands.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette

from jarvis.brain.agent import AgentOrchestrator
from jarvis.brain.fast_path import FastPathRouter
from jarvis.brain.mcp_client import InProcessControlClient
from jarvis.brain.model_registry import ModelRegistry
from jarvis.brain.visual_plan import PlanStopped
from jarvis.config import JarvisSettings
from jarvis.hub.session_hub import SessionHub
from jarvis.mcp_server.server import AtomicControlService


async def dispatch_hub_message(
    text: str,
    *,
    hub: SessionHub,
    service: AtomicControlService,
    settings: JarvisSettings,
    registry: ModelRegistry,
) -> None:
    """Route a single phone-box user instruction via Fast-Path or the currently selected model."""
    client = InProcessControlClient(service)
    fast_path = FastPathRouter()
    if settings.phone_keys and settings.enable_fast_path:
        from jarvis.brain import calculator

        calculation = calculator.calculate(text)
        if calculation:
            await calculator.dispatch(text, calculation, service, hub)
            return

    # Keep sub-second Fast-Path regardless of which LLM backend is selected
    if settings.enable_fast_path and fast_path.match(text) is not None:
        orchestrator = AgentOrchestrator(
            client=client,
            vlm=None,
            hub=hub,
            max_steps=settings.max_steps,
            stuck_threshold=settings.stuck_threshold,
            min_dhash_diff=settings.min_dhash_diff,
            post_action_wait_ms=settings.post_action_wait_ms,
            enable_fast_path=True,
        )
        await orchestrator.run(text)
        return

    active_id = hub.active_model_id or registry.resolve_initial_model_id()
    profile = registry.get_profile(active_id)
    if profile is None:
        await hub.post_assistant_reply(
            "未选择有效模型配置，请在界面顶部先选择一个可用模型。",
            kind="alert",
        )
        return

    avail, reason = registry.check_availability(profile)
    if not avail:
        await hub.post_assistant_reply(
            f"当前模型 [{profile.label}] 不可用（{reason}）。"
            "请在界面顶部切换其他已就绪模型，或在服务端 .env 补齐对应配置。",
            kind="alert",
        )
        return

    if profile.backend in ("codex", "agy"):
        plan = None
        if settings.phone_keys:
            from jarvis.brain.phone_cli import login_state
            from jarvis.brain.visual_plan import LabPlan, route

            profile, text = route(profile, registry, text)
            if LabPlan.accepts(settings.phone_touch_package, text):
                plan = LabPlan(service.phone_steps)
            # Reuse only a recent successful login probe for this Hub/profile.
            # Never reuse model context, MCP permissions, or an old task's output.
            previous, until = getattr(service, "_cli_ready", (None, 0))
            warm = previous == profile.id and time.monotonic() < until
            state = "ready" if warm else await login_state(profile.backend)
            service._cli_ready = (None, 0)
            if state != "ready":
                message = {
                    "network": "无法检查账号，请检查 Termux 网络及后台联网权限，再刷新账号。",
                    "missing": "本机未安装对应 CLI，请检查 Termux 部署。",
                    "login": "请在胶囊「模型 → CLI 账号」中完成登录。",
                }.get(state, "暂时无法检查 CLI 账号状态，请稍后刷新。")
                await hub.post_assistant_reply(message, kind="alert")
                return
        runner = registry.create_cli_runner(profile.id, hub=hub)
        if plan:
            runner.visual_plan = plan
            plan.steps.planning = True
        try:
            if settings.phone_keys and text.startswith("/plan "):
                from jarvis.brain.dynamic_plan import execute

                await execute(service, settings, profile, runner, text)
                service._cli_ready = (profile.id, until if warm else time.monotonic() + 60)
                return
            if getattr(service, "planner_host", None):
                await service.planner_host.close()
            result = await runner.run(text, model_label=profile.label)
            if settings.phone_keys and result.ok:
                service._cli_ready = (profile.id, until if warm else time.monotonic() + 60)
        except PlanStopped as exc:
            await hub.post_assistant_reply(
                f"视觉验证未通过（{exc}），已停止。请检查页面，不要重复执行。", kind="alert"
            )
        finally:
            if plan:
                plan.steps.planning = False
        return

    vlm = registry.get_vlm_provider(profile.id)
    await hub.post_assistant_reply(f"正在使用 [{profile.label}] 处理：{text}", kind="step")
    orchestrator = AgentOrchestrator(
        client=client,
        vlm=vlm,
        hub=hub,
        max_steps=settings.max_steps,
        stuck_threshold=settings.stuck_threshold,
        min_dhash_diff=settings.min_dhash_diff,
        post_action_wait_ms=settings.post_action_wait_ms,
        enable_fast_path=False,
    )
    await orchestrator.run(text)


def start_hub_agent_worker(
    app: Starlette,
    *,
    hub: SessionHub,
    service: AtomicControlService,
    settings: JarvisSettings,
    registry: ModelRegistry | None = None,
) -> None:
    """Attach a background task to Starlette lifespan that executes phone-box user messages."""
    resolved_registry = registry or ModelRegistry.from_settings(settings)
    if not hub.available_models:
        hub.configure_models(
            resolved_registry.list_public_info(),
            resolved_registry.resolve_initial_model_id(),
            on_model_changed=resolved_registry.save_persisted_model_id,
            custom_openrouter_resolver=resolved_registry.register_custom_openrouter_model,
            openrouter_catalog_search=resolved_registry.search_openrouter_models,
        )

    async def _worker_loop() -> None:
        while True:
            msg = await hub.wait_for_user_message(timeout_seconds=60.0)
            if msg is None:
                continue
            try:
                await dispatch_hub_message(
                    msg.text,
                    hub=hub,
                    service=service,
                    settings=settings,
                    registry=resolved_registry,
                )
            except Exception as exc:
                await hub.post_assistant_reply(f"执行出错：{type(exc).__name__}，请检查模型、密钥和网络。" if settings.phone_keys else f"执行出错：{exc}", kind="alert")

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
                if getattr(service, "planner_host", None):
                    await service.planner_host.close()

    app.router.lifespan_context = _wrapped_lifespan
