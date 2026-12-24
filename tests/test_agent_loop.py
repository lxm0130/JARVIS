"""End-to-end unit tests for AgentOrchestrator loop, Fast-Path, HITL confirmation, and deadlock breaker."""

from pathlib import Path
from typing import Any

from jarvis.brain.agent import AgentOrchestrator
from jarvis.brain.mcp_client import InProcessControlClient
from jarvis.brain.vlm_provider import PlannedStep, VLMProvider
from jarvis.config import JarvisSettings
from jarvis.executor.mock_driver import MockDeviceState, MockDriver
from jarvis.mcp_server.server import create_mcp_server
from jarvis.models.screen import ForegroundInfo, ScreenCapture
from jarvis.security.guard import SafetyGuard

POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "safety_policy.yaml"


class ScriptedVLM(VLMProvider):
    def __init__(self, steps: list[PlannedStep]) -> None:
        self._steps = list(steps)
        self.calls = 0

    async def plan_next_step(
        self,
        goal: str,
        screen: ScreenCapture,
        foreground: ForegroundInfo,
        history: list[dict[str, Any]],
        feedback: str = "",
    ) -> PlannedStep:
        del goal, screen, foreground, history, feedback
        idx = min(self.calls, len(self._steps) - 1)
        self.calls += 1
        return self._steps[idx]


async def test_agent_completes_multi_step_task() -> None:
    driver = MockDriver(MockDeviceState())
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard)
    client = InProcessControlClient(service)

    vlm = ScriptedVLM(
        [
            PlannedStep(
                thought="Open settings app",
                intent_summary="Open Android Settings",
                action="start_activity",
                args={"component_or_uri": "com.android.settings/.Settings"},
            ),
            PlannedStep(
                thought="Tap Wi-Fi item",
                intent_summary="Tap Wi-Fi menu",
                action="tap",
                args={"x": 500, "y": 300},
            ),
            PlannedStep(
                thought="Done",
                action="done",
                args={"summary": "Opened Settings and tapped Wi-Fi"},
            ),
        ]
    )

    orchestrator = AgentOrchestrator(client=client, vlm=vlm, post_action_wait_ms=10)
    result = await orchestrator.run("Open Settings and check Wi-Fi")
    assert result.success is True
    assert result.stopped_reason == "done"
    assert result.steps_taken == 3
    assert driver.state.package == "com.android.settings"


async def test_agent_fast_path_bypasses_vlm() -> None:
    driver = MockDriver(MockDeviceState(package="com.android.settings", activity=".Settings"))
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard)
    client = InProcessControlClient(service)

    vlm = ScriptedVLM([PlannedStep(action="done", args={"summary": "should not run"})])
    orchestrator = AgentOrchestrator(client=client, vlm=vlm, enable_fast_path=True)
    result = await orchestrator.run("回到桌面")

    assert result.success is True
    assert result.stopped_reason == "fast_path_completed"
    assert vlm.calls == 0
    assert driver.state.package == "com.android.launcher3"


async def test_agent_breaks_deadlock_when_screen_frozen() -> None:
    driver = MockDriver(MockDeviceState(freeze_screen=True))
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard)
    client = InProcessControlClient(service)

    vlm = ScriptedVLM(
        [
            PlannedStep(
                thought="Keep tapping same button",
                intent_summary="Tap frozen button",
                action="tap",
                args={"x": 400, "y": 400},
            )
        ]
    )

    orchestrator = AgentOrchestrator(
        client=client,
        vlm=vlm,
        max_steps=10,
        stuck_threshold=3,
        post_action_wait_ms=10,
    )
    result = await orchestrator.run("Tap unresponsive screen")
    assert result.success is False
    assert result.stopped_reason == "deadlock_detected"
    assert result.steps_taken == 3


async def test_agent_pauses_and_requests_human_confirmation() -> None:
    driver = MockDriver(MockDeviceState(package="com.eg.android.AlipayGphone", activity=".CashierActivity"))
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard)
    client = InProcessControlClient(service)

    confirmations: list[str] = []

    async def fake_confirm(action: str, args: dict[str, Any], reason: str) -> bool:
        del args
        confirmations.append(f"{action}:{reason}")
        return True

    vlm = ScriptedVLM(
        [
            PlannedStep(
                thought="Tap pay button",
                intent_summary="Tap confirm payment",
                risk_level="low",
                action="tap",
                args={"x": 500, "y": 850},
            ),
            PlannedStep(action="done", args={"summary": "Payment confirmed by human"}),
        ]
    )

    orchestrator = AgentOrchestrator(client=client, vlm=vlm, confirm_fn=fake_confirm, post_action_wait_ms=10)
    result = await orchestrator.run("Complete checkout")
    assert result.success is True
    assert len(confirmations) == 1
