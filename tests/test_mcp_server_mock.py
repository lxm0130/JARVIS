"""Unit tests for MCP Server atomic tools running in Mock / Dry-run mode."""

from pathlib import Path

import pytest

from jarvis.config import JarvisSettings
from jarvis.executor.mock_driver import MockDeviceState, MockDriver
from jarvis.mcp_server.auth import validate_network_binding
from jarvis.mcp_server.server import create_mcp_server
from jarvis.security.guard import SafetyGuard

POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "safety_policy.yaml"


async def test_mcp_mock_full_toolset() -> None:
    driver = MockDriver(MockDeviceState())
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    mcp, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard)

    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert {
        "get_screen",
        "wait_for_screen_settle",
        "get_foreground",
        "tap",
        "swipe",
        "input_text",
        "keyevent",
        "start_activity",
    }.issubset(tool_names)
    # Must NEVER expose raw shell execution
    assert "shell" not in tool_names
    assert "run_shell" not in tool_names

    screen1 = await service.get_screen()
    assert screen1["physical_width"] == 1080
    assert screen1["scaled_width"] == 540
    assert len(screen1["dhash"]) == 16

    tap_ok = await service.tap(500, 500)
    assert tap_ok["ok"] is True
    assert tap_ok["status"] == "executed"

    settle = await service.wait_for_screen_settle(previous_dhash=screen1["dhash"])
    assert settle["changed"] is True

    oob = await service.tap(1500, 500)
    assert oob["ok"] is False
    assert oob["status"] == "blocked"

    launch = await service.start_activity("com.android.settings/.Settings")
    assert launch["ok"] is True
    fg = await service.get_foreground()
    assert fg["package"] == "com.android.settings"


async def test_mcp_confirmation_flow_on_sensitive_screen() -> None:
    driver = MockDriver(MockDeviceState(package="com.eg.android.AlipayGphone", activity=".PayActivity"))
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="mock"), driver=driver, guard=guard)

    blocked = await service.tap(500, 800, intent_summary="Confirm payment")
    assert blocked["ok"] is False
    assert blocked["status"] == "confirmation_required"
    approval_id = blocked["approval_id"]
    assert approval_id

    approved = await service.tap(500, 800, intent_summary="Confirm payment", approval_id=approval_id)
    assert approved["ok"] is True
    assert approved["status"] == "executed"


def test_network_binding_requires_token_for_lan() -> None:
    validate_network_binding("127.0.0.1", "")
    validate_network_binding("100.64.0.10", "super-secret-tailscale-token")
    with pytest.raises(ValueError):
        validate_network_binding("0.0.0.0", "")
    with pytest.raises(ValueError):
        validate_network_binding("192.168.1.10", "change-me-to-a-strong-random-token")
