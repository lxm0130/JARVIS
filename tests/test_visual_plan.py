from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from jarvis.brain.hub_worker import dispatch_hub_message
from jarvis.brain.visual_plan import PACKAGE, TASK, LabPlan, PlanStopped, border, route
from jarvis.config import JarvisSettings
from jarvis.hub.session_hub import SessionHub


def test_explicit_only():
    assert LabPlan.accepts(PACKAGE, TASK)
    assert not LabPlan.accepts("", TASK)
    assert not LabPlan.accepts(PACKAGE, TASK + " Stop.")
    base = SimpleNamespace(id="agy-default")
    fast = SimpleNamespace(backend="agy", model="gemini-4-hydrogen-low")
    registry = Mock()
    registry.get_profile.return_value = fast
    assert route(base, registry, TASK) == (base, TASK)
    assert route(base, registry, "/auto " + TASK) == (fast, TASK)
    assert route(base, registry, "/auto 描述当前屏幕并操作")[0] is base
    fast.backend = "codex"
    assert route(base, registry, "/auto " + TASK)[0] is base


def test_compressed_focus_is_not_success():
    im = Image.new("RGB", (590, 1280), (91, 176, 217))
    assert border(im) and not border(im, True)
    im.paste((112, 220, 162), (0, 0, *im.size))
    assert not border(im) and border(im, True)


@pytest.mark.asyncio
async def test_plan_rejects_injected_action():
    steps = SimpleNamespace(
        planning=True,
        target=(PACKAGE, "Lab"),
        generation=1,
        refresh_required=False,
        tap=AsyncMock(),
    )
    with pytest.raises(PlanStopped, match="format"):
        await LabPlan(steps).execute("1234 120 200; BACK")
    steps.tap.assert_not_awaited()


@pytest.mark.asyncio
async def test_ready_probe_only_reused_after_success(monkeypatch):
    probe = AsyncMock(return_value="ready")
    monkeypatch.setattr("jarvis.brain.phone_cli.login_state", probe)
    registry = Mock()
    registry.get_profile.return_value = SimpleNamespace(
        id="agy-default", backend="agy", label="Agy"
    )
    registry.check_availability.return_value = (True, "")
    registry.create_cli_runner.return_value.run = AsyncMock(
        side_effect=[SimpleNamespace(ok=v) for v in (True, False, True)]
    )
    hub = SessionHub()
    service = SimpleNamespace()
    for _ in range(3):
        await dispatch_hub_message(
            "Describe this screen",
            hub=hub,
            service=service,
            settings=JarvisSettings(phone_keys=True),
            registry=registry,
        )
    assert probe.await_count == 2
