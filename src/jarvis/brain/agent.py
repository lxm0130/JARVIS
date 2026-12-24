"""Main visual agent loop: observe -> plan -> guard/confirm -> act -> settle/verify -> retry."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from jarvis.brain.fast_path import FastPathRouter
from jarvis.brain.grounding import GroundingProvider, PassthroughGrounding
from jarvis.brain.mcp_client import ControlClient
from jarvis.brain.vlm_provider import PlannedStep, VLMProvider
from jarvis.hub.session_hub import SessionHub
from jarvis.security.loop_guard import LoopGuard

ConfirmationCallback = Callable[[str, dict[str, Any], str], Awaitable[bool]]


async def default_cli_confirm(action: str, args: dict[str, Any], reason: str) -> bool:
    """Interactive terminal confirmation prompt for high-risk actions."""
    print("\n[SAFETY GUARD - HUMAN CONFIRMATION REQUIRED]")
    print(f"  Action : {action}")
    print(f"  Args   : {json.dumps(args, ensure_ascii=False)}")
    print(f"  Reason : {reason}")
    answer = await asyncio.to_thread(input, "Approve this action once? [y/N]: ")
    return answer.strip().lower() in {"y", "yes"}


@dataclass
class AgentRunResult:
    success: bool
    summary: str
    steps_taken: int
    stopped_reason: str
    trajectory: list[dict[str, Any]] = field(default_factory=list)


class AgentOrchestrator:
    """Orchestrates the vision-action-verification loop over an MCP ControlClient."""

    def __init__(
        self,
        client: ControlClient,
        vlm: VLMProvider | None,
        *,
        grounding: GroundingProvider | None = None,
        confirm_fn: ConfirmationCallback | None = None,
        hub: SessionHub | None = None,
        max_steps: int = 25,
        stuck_threshold: int = 3,
        min_dhash_diff: int = 3,
        post_action_wait_ms: int = 900,
        enable_fast_path: bool = True,
    ) -> None:
        self.client = client
        self.vlm = vlm
        self.grounding = grounding or PassthroughGrounding()
        self.hub = hub
        if confirm_fn is not None:
            self.confirm_fn = confirm_fn
        elif hub is not None:
            async def _hub_confirm(action: str, args: dict[str, Any], reason: str) -> bool:
                return await hub.request_approval(action=action, args=args, reason=reason)

            self.confirm_fn = _hub_confirm
        else:
            self.confirm_fn = default_cli_confirm
        self.max_steps = max_steps
        self.stuck_threshold = stuck_threshold
        self.min_dhash_diff = min_dhash_diff
        self.post_action_wait_ms = post_action_wait_ms
        self.enable_fast_path = enable_fast_path
        self.fast_path = FastPathRouter()

    async def _execute_with_confirmation(
        self,
        action: str,
        args: dict[str, Any],
        intent_summary: str,
        planner_high_risk: bool = False,
    ) -> tuple[bool, dict[str, Any], str]:
        """Dispatch an atomic tool call, pausing for human confirmation when intercepted."""
        payload = dict(args)
        payload["intent_summary"] = intent_summary

        # Orchestration-layer pre-check if the VLM itself flagged high risk
        if planner_high_risk:
            approved = await self.confirm_fn(
                action,
                args,
                f"Planner flagged high-risk intent: {intent_summary or action}",
            )
            if not approved:
                return False, {"status": "blocked"}, "User rejected high-risk action at orchestration layer."

        result = await self.client.execute_action(action, payload)
        if result.status == "confirmation_required" and result.approval_id:
            approved = await self.confirm_fn(
                action,
                args,
                result.risk_reason or result.message,
            )
            if not approved:
                return False, result.model_dump(), "User rejected sensitive action at execution safety guard."
            payload["approval_id"] = result.approval_id
            result = await self.client.execute_action(action, payload)

        return result.ok, result.model_dump(), result.message

    async def _notify_hub(self, text: str, kind: str = "step") -> None:
        if self.hub is not None:
            await self.hub.post_assistant_reply(text, kind=kind)  # type: ignore[arg-type]

    async def run(self, goal: str) -> AgentRunResult:
        """Execute a user goal end-to-end with safety guardrails and changed-frame verification."""
        trajectory: list[dict[str, Any]] = []
        if self.hub is not None:
            await self.hub.set_running_goal(goal)

        try:
            # Fast-Path: handle deterministic single-step instructions in ~1 round-trip without VLM
            if self.enable_fast_path:
                fp = self.fast_path.match(goal)
                if fp is not None:
                    ok, res_data, msg = await self._execute_with_confirmation(
                        fp.action, fp.args, fp.intent_summary
                    )
                    trajectory.append({"step": 1, "mode": "fast_path", "action": fp.action, "result": res_data})
                    await self._notify_hub(msg, kind="reply")
                    return AgentRunResult(
                        success=ok,
                        summary=msg,
                        steps_taken=1,
                        stopped_reason="fast_path_completed" if ok else "fast_path_blocked",
                        trajectory=trajectory,
                    )

            if self.vlm is None:
                no_vlm_msg = (
                    "未配置外部视觉模型 API Key（JARVIS_VLM_API_KEY），当前仅支持快路径命令"
                    "（如：回到桌面 / 返回 / 向下滑 / 打开 com.android.settings），"
                    "或通过 Antigravity MCP（方式 C）直接处理复杂指令。"
                )
                await self._notify_hub(no_vlm_msg, kind="reply")
                return AgentRunResult(
                    success=False,
                    summary=no_vlm_msg,
                    steps_taken=0,
                    stopped_reason="vlm_not_configured",
                    trajectory=trajectory,
                )

            loop_guard = LoopGuard(
                max_steps=self.max_steps,
                stuck_threshold=self.stuck_threshold,
                min_dhash_diff=self.min_dhash_diff,
            )

            screen = await self.client.get_screen(allow_cached=False)
            foreground = await self.client.get_foreground()
            loop_guard.record_observation(screen.dhash, f"{foreground.package}/{foreground.activity}")
            feedback = ""

            while True:
                if self.hub is not None and self.hub.abort_requested:
                    self.hub.clear_abort()
                    return AgentRunResult(
                        success=False,
                        summary="任务已被用户急停中止。",
                        steps_taken=loop_guard.state.step,
                        stopped_reason="user_aborted",
                        trajectory=trajectory,
                    )

                can_continue, limit_msg = loop_guard.begin_step()
                if not can_continue:
                    await self._notify_hub(limit_msg, kind="alert")
                    return AgentRunResult(
                        success=False,
                        summary=limit_msg,
                        steps_taken=loop_guard.state.step - 1,
                        stopped_reason="max_steps_exceeded",
                        trajectory=trajectory,
                    )

                step_num = loop_guard.state.step
                plan: PlannedStep = await self.vlm.plan_next_step(
                    goal=goal,
                    screen=screen,
                    foreground=foreground,
                    history=trajectory,
                    feedback=feedback,
                )

                if plan.action == "done":
                    summary = str(plan.args.get("summary") or plan.thought or "Task completed.")
                    trajectory.append({"step": step_num, "action": "done", "summary": summary})
                    await self._notify_hub(summary, kind="reply")
                    return AgentRunResult(
                        success=True,
                        summary=summary,
                        steps_taken=step_num,
                        stopped_reason="done",
                        trajectory=trajectory,
                    )

                if plan.action == "wait":
                    wait_ms = max(200, min(3000, int(plan.args.get("ms", 800))))
                    await asyncio.sleep(wait_ms / 1000.0)
                    screen = await self.client.get_screen(allow_cached=False)
                    foreground = await self.client.get_foreground()
                    _, should_abort, feedback = loop_guard.record_observation(
                        screen.dhash, f"{foreground.package}/{foreground.activity}", action_signature="wait"
                    )
                    trajectory.append({"step": step_num, "action": "wait", "ms": wait_ms})
                    if should_abort:
                        await self._notify_hub(feedback, kind="alert")
                        return AgentRunResult(
                            success=False,
                            summary=feedback,
                            steps_taken=step_num,
                            stopped_reason="deadlock_detected",
                            trajectory=trajectory,
                        )
                    continue

                action_args = dict(plan.args)
                if plan.action == "tap":
                    target_desc = str(action_args.pop("target_description", "")).strip()
                    fallback_xy = (
                        (float(action_args["x"]), float(action_args["y"]))
                        if "x" in action_args and "y" in action_args
                        else None
                    )
                    if target_desc:
                        grounded = await self.grounding.locate(screen, target_desc, fallback_xy=fallback_xy)
                        if grounded is not None:
                            action_args["x"] = grounded.x
                            action_args["y"] = grounded.y

                await self._notify_hub(
                    f"第 {step_num} 步：{plan.intent_summary or plan.action}",
                    kind="step",
                )

                prev_dhash = screen.dhash
                ok, res_data, msg = await self._execute_with_confirmation(
                    plan.action,
                    action_args,
                    intent_summary=plan.intent_summary or plan.thought,
                    planner_high_risk=(plan.risk_level == "high"),
                )

                action_sig = json.dumps({"a": plan.action, "args": action_args}, sort_keys=True, ensure_ascii=False)
                trajectory.append(
                    {
                        "step": step_num,
                        "thought": plan.thought,
                        "action": plan.action,
                        "args": action_args,
                        "ok": ok,
                        "message": msg,
                    }
                )

                if not ok and res_data.get("status") == "blocked":
                    feedback = f"Action blocked: {msg}. Adjust parameters or choose a safe alternative."
                    continue

                # Event-driven settle: returns early once screen changes and stabilizes
                screen, _ = await self.client.wait_for_screen_settle(
                    previous_dhash=prev_dhash,
                    max_wait_ms=self.post_action_wait_ms,
                )
                foreground = await self.client.get_foreground()
                _, should_abort, loop_feedback = loop_guard.record_observation(
                    screen.dhash,
                    f"{foreground.package}/{foreground.activity}",
                    action_signature=action_sig,
                )

                if should_abort:
                    await self._notify_hub(loop_feedback, kind="alert")
                    return AgentRunResult(
                        success=False,
                        summary=loop_feedback,
                        steps_taken=step_num,
                        stopped_reason="deadlock_detected",
                        trajectory=trajectory,
                    )

                feedback = loop_feedback if loop_feedback else ("" if ok else f"Previous action error: {msg}")
        finally:
            if self.hub is not None:
                await self.hub.set_running_goal(None)
