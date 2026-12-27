from unittest.mock import AsyncMock, Mock

import pytest

from jarvis.brain.calculator import ACTIVITY, PACKAGE, calculate
from jarvis.brain.hub_worker import dispatch_hub_message
from jarvis.config import JarvisSettings
from jarvis.executor.mock_driver import MockDriver
from jarvis.mcp_server.server import create_mcp_server


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("用计算器计算20x99", ("20 × 99 = 1980", "20*99=")),
        ("请帮我打开计算器，计算一下 0.1＋0.2", ("0.1 + 0.2 = 0.3", "0.1+0.2=")),
        ("计算 8 除以 2", ("8 ÷ 2 = 4", None)),
        ("用计算器计算20/0", ("除数不能为零。", None)),
        ("用计算器计算20*99并发送", None),
        ("用计算器计算1;id", None),
        ("用计算器计算1234567890123x2", None),
    ],
)
def test_math_grammar(goal, expected):
    assert calculate(goal) == expected


@pytest.mark.parametrize("decision", ["allow", "deny", "switch", "limit"])
async def test_whole_expression_is_one_guarded_input(monkeypatch, decision):
    driver = MockDriver()
    cfg = JarvisSettings(_env_file=None, phone_keys=True, max_steps=1 if decision == "limit" else 2)
    _, svc = create_mcp_server(cfg, driver=driver)
    registry = Mock()
    start = driver.start_activity

    async def launch(target):
        result = await start(target)
        driver.state.activity = ACTIVITY
        return result

    async def approve(**kwargs):
        assert kwargs["action"] == "input_text" and kwargs["args"]["package"] == PACKAGE
        assert "text" not in kwargs["args"]
        if decision == "switch":
            driver.state.package = "other"
        return decision != "deny"

    monkeypatch.setattr(driver, "start_activity", launch)
    prompt = AsyncMock(side_effect=approve)
    monkeypatch.setattr(svc.hub, "request_approval", prompt)
    await dispatch_hub_message(
        "用计算器计算20x99", hub=svc.hub, service=svc, settings=cfg, registry=registry
    )
    assert not registry.mock_calls
    assert prompt.await_count == int(decision != "limit")
    assert driver.state.history == [{"action": "start_activity", "target": PACKAGE}] + (
        [{"action": "input_text", "text": "20*99="}] if decision == "allow" else []
    )
    assert not svc.hub.running_goal
