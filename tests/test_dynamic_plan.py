"""Offline checks for phone grounding, host isolation and fail-closed parsing."""

import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from jarvis.brain.dynamic_plan import aligned, parse, request, square_input, validate
from jarvis.brain.planner_host import PlannerHost
from jarvis.brain.visual_plan import PlanStopped, route


def test_ordered_labels_and_bounds():
    pkg, labels = request("/plan org.example.pad 蓝色 | 3 | +")
    assert pkg == "org.example.pad"
    rows = [["蓝色", 12, 23], ["3", 38, 22], ["+", 45, 17]]
    assert parse(json.dumps(rows), labels, 50, 50) == rows
    for bad in (
        rows[::-1],
        rows[:-1],
        rows + [["x", 1, 1]],
        [[labels[0], 50, 12], *rows[1:]],
        [[labels[0], True, 12], *rows[1:]],
        [[labels[0], 1, 2, "approve"], *rows[1:]],
    ):
        with pytest.raises(PlanStopped):
            parse(json.dumps(bad), labels, 50, 50)


@pytest.mark.parametrize(
    "goal", ["/plan bad 1", "/plan com.x a||b", "/plan com.x a|b|c|d|e|f|g", "/plan com.x a;swipe"]
)
def test_invalid_requests(goal):
    with pytest.raises(PlanStopped):
        request(goal)


def test_target_drift():
    base = Image.new("RGB", (200, 300))
    now = base.copy()
    now.paste("white", (0, 0, 15, 15))
    validate(base, now, 100, 100)
    now.paste("white", (96, 92, 104, 108))
    with pytest.raises(PlanStopped):
        validate(base, now, 100, 100)


def test_natural_goal_has_bounded_model_generated_actions():
    assert request("/plan org.example.app ?Choose two visible options")[1] is None
    rows = [["one", 12, 33], ["two", 48, 32]]
    assert parse(json.dumps(rows), None, 50, 50) == rows
    for bad in (rows * 3, [], [["", 3, 5]], [["a", 3, 5, "swipe"]]):
        with pytest.raises(PlanStopped):
            parse(json.dumps(bad), None, 50, 50)


def test_only_one_column_padding_tolerated():
    base = Image.new("RGB", (591, 1280))
    assert aligned(base, Image.new("RGB", (592, 1280))).size == base.size
    for size in ((593, 1280), (591, 1279), (1280, 591)):
        with pytest.raises(PlanStopped):
            aligned(base, Image.new("RGB", size))


@pytest.mark.parametrize("size", [(591, 1280), (1280, 591)])
def test_square_input_rejects_padding_before_acting(size):
    block, unpad = square_input(Image.new("RGB", size))
    assert block.mime_type == "image/jpeg"
    _, x, y = unpad([["center", 500, 500]])[0]
    assert abs(x - size[0] / 2) < 2 and abs(y - size[1] / 2) < 2
    with pytest.raises(PlanStopped):
        unpad([["center", 500, 500], ["padding", 10, 10]])


def test_short_plan_routes_without_persisting():
    reg = Mock()
    fast = reg.get_profile.return_value = NS(backend="agy", model="gemini-4-hydrogen-low")
    base = NS(id="agy-default")
    goal = "/plan com.example.app a|b|c|d"
    assert route(base, reg, goal) == (fast, goal)
    assert route(base, reg, goal + "|e")[0] is base
    codex = NS(id="codex-default")
    assert route(codex, reg, goal) == (codex, goal)
    reg.save_persisted_model_id.assert_not_called()


@pytest.mark.asyncio
async def test_abort_discards_host():
    host = PlannerHost()
    host._turn = AsyncMock()
    host.close = AsyncMock()
    with pytest.raises(PlanStopped):
        await host.ask("agy", NS(timeout_seconds=1), "task", None, lambda: False)
    host.close.assert_awaited_once()
    assert host.session is None and host.answer is None


@pytest.mark.asyncio
async def test_acp_ignores_other_session():
    host = PlannerHost()
    host.proc = NS(stdin=NS(write=Mock(), drain=AsyncMock()))
    host.session = "new"
    host.answer = ""

    def chunk(s):
        return {
            "method": "session/update",
            "params": {
                "sessionId": s,
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": s}},
            },
        }

    host._read = AsyncMock(side_effect=[chunk("old"), chunk("new"), {"id": 1, "result": {}}])
    await host.rpc("session/prompt", {})
    assert host.answer == "new"
