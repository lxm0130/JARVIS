"""Offline unit & round-trip tests for LocalRootExecutor and On-Device Daemon server."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from jarvis.config import JarvisSettings
from jarvis.executor.daemon_driver import OnDeviceDaemonDriver
from jarvis.executor.daemon_server import build_daemon_app
from jarvis.executor.mock_driver import MockDeviceState, MockDriver
from jarvis.executor.root_executor import LocalRootExecutor, RootAction, RootSecurityError
from jarvis.mcp_server.server import create_mcp_server
from jarvis.models.actions import AllowedKeyCode
from jarvis.security.guard import SafetyGuard

POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "safety_policy.yaml"


def test_local_root_executor_builds_no_adb_commands_and_enforces_whitelist() -> None:
    ex_su = LocalRootExecutor(use_root=True, already_root=False)
    argv_su = ex_su.build_host_argv(RootAction.INPUT_TAP, x=120, y=340)
    assert argv_su == ["su", "-c", "input tap 120 340"]
    assert "adb" not in argv_su[0].lower()

    ex_root = LocalRootExecutor(use_root=True, already_root=True)
    argv_root = ex_root.build_host_argv(RootAction.SCREENCAP_PNG, binary_stdout=True)
    assert argv_root[0] == "/system/bin/sh"
    assert argv_root[1] == "-c"
    assert "screencap -p" in argv_root[2]

    ex_noroot = LocalRootExecutor(use_root=False, already_root=False)
    argv_noroot = ex_noroot.build_host_argv(RootAction.INPUT_KEYEVENT, code=AllowedKeyCode.HOME)
    assert argv_noroot == ["/system/bin/sh", "-c", "input keyevent 3"]

    # Same injection defenses as ADB RootExecutor
    with pytest.raises(RootSecurityError):
        ex_su.build_host_argv(RootAction.START_ACTIVITY_COMPONENT, component="com.a/.B; id")
    with pytest.raises(RootSecurityError):
        ex_su.build_host_argv(RootAction.START_ACTIVITY_URI, uri="https://x.com`whoami`")
    with pytest.raises(RootSecurityError):
        ex_su.run_readonly_adb_query(["shell", "setenforce", "0"])


def test_daemon_app_network_binding_and_bearer_auth() -> None:
    driver = MockDriver(MockDeviceState())

    # Refuses non-local binding without a strong Bearer token
    with pytest.raises(ValueError):
        build_daemon_app(driver, auth_token="", host="100.64.0.10")
    with pytest.raises(ValueError):
        build_daemon_app(driver, auth_token="change-me-to-a-strong-random-token", host="0.0.0.0")

    token = "strong-tailscale-daemon-secret-99"
    app = build_daemon_app(driver, auth_token=token, host="100.64.0.10")
    client = TestClient(app)

    # Rejects missing or wrong Bearer token on all endpoints
    assert client.get("/v1/health").status_code == 401
    assert client.get("/v1/screen").status_code == 401
    assert client.post("/v1/tap", json={"x": 500, "y": 500}).status_code == 401
    assert client.get("/v1/health", headers={"Authorization": "Bearer wrong"}).status_code == 401

    ok_headers = {"Authorization": f"Bearer {token}"}
    health = client.get("/v1/health", headers=ok_headers)
    assert health.status_code == 200
    assert health.json()["ok"] is True

    # Invalid keycode & out-of-bounds tap return structured blocked ActionResult
    bad_key = client.post("/v1/keyevent", json={"code": "POWER"}, headers=ok_headers)
    assert bad_key.status_code == 200
    assert bad_key.json()["ok"] is False
    assert bad_key.json()["status"] == "blocked"

    oob_tap = client.post("/v1/tap", json={"x": 1500, "y": 500}, headers=ok_headers)
    assert oob_tap.status_code == 200
    assert oob_tap.json()["ok"] is False
    assert oob_tap.json()["status"] == "blocked"

    bad_swipe = client.post(
        "/v1/swipe",
        json={"x1": 100, "y1": 100, "x2": 200, "y2": 200, "duration_ms": 99999},
        headers=ok_headers,
    )
    assert bad_swipe.status_code == 200
    assert bad_swipe.json()["status"] == "blocked"


async def test_on_device_daemon_driver_full_roundtrip() -> None:
    state = MockDeviceState()
    backend_driver = MockDriver(state)
    token = "daemon-roundtrip-token-42"
    app = build_daemon_app(backend_driver, auth_token=token, host="100.64.0.22")

    transport = httpx.ASGITransport(app=app)
    client_driver = OnDeviceDaemonDriver(
        base_url="http://100.64.0.22:9009",
        token=token,
        transport=transport,
    )

    info = await client_driver.get_device_info()
    assert info.physical_width == 1080
    assert info.root_available is True

    screen1 = await client_driver.get_screen(allow_cached=False)
    assert screen1.physical_width == 1080
    assert len(screen1.dhash) == 16

    tap_res = await client_driver.tap(500, 500, coord_space="normalized")
    assert tap_res.ok is True
    assert tap_res.status == "executed"

    settled, changed = await client_driver.wait_for_screen_settle(screen1.dhash, max_wait_ms=600)
    assert changed is True
    assert settled.dhash != screen1.dhash

    swipe_res = await client_driver.swipe(500, 800, 500, 200, duration_ms=250)
    assert swipe_res.ok is True

    text_res = await client_driver.input_text("你好 JARVIS")
    assert text_res.ok is True
    assert state.last_text == "你好 JARVIS"

    key_res = await client_driver.keyevent(AllowedKeyCode.BACK)
    assert key_res.ok is True

    act_res = await client_driver.start_activity("com.android.settings/.Settings")
    assert act_res.ok is True
    fg = await client_driver.get_foreground()
    assert fg.package == "com.android.settings"
    assert fg.activity == ".Settings"

    # Out-of-bounds coordinate through client -> blocked cleanly
    oob_res = await client_driver.tap(9999, 500)
    assert oob_res.ok is False
    assert oob_res.status == "blocked"


async def test_mcp_server_guarded_over_on_device_daemon() -> None:
    state = MockDeviceState(package="com.eg.android.AlipayGphone", activity=".PayActivity")
    backend_driver = MockDriver(state)
    token = "daemon-mcp-secret"
    app = build_daemon_app(backend_driver, auth_token=token, host="100.64.0.22")

    daemon_driver = OnDeviceDaemonDriver(
        base_url="http://100.64.0.22:9009",
        token=token,
        transport=httpx.ASGITransport(app=app),
    )
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    _, service = create_mcp_server(JarvisSettings(driver="daemon"), driver=daemon_driver, guard=guard)

    # Sensitive payment screen MUST still be intercepted by execution-side SafetyGuard
    blocked = await service.tap(500, 800, intent_summary="Confirm transfer")
    assert blocked["ok"] is False
    assert blocked["status"] == "confirmation_required"
    approval_id = blocked["approval_id"]
    assert approval_id

    approved = await service.tap(500, 800, intent_summary="Confirm transfer", approval_id=approval_id)
    assert approved["ok"] is True
    assert approved["status"] == "executed"


def test_daemon_health_reports_vision_status() -> None:
    from jarvis.executor.mobile_vision import MobileVisionDriver

    token = "daemon-vision-health-token-1234567890"
    headers = {"Authorization": f"Bearer {token}"}

    # Default snapshot/mock driver reports minimal snapshot vision payload
    snap_app = build_daemon_app(MockDriver(MockDeviceState()), auth_token=token, host="127.0.0.1")
    snap_client = TestClient(snap_app)
    snap_resp = snap_client.get("/v1/health", headers=headers)
    assert snap_resp.status_code == 200
    assert snap_resp.json()["vision"] == {"mode": "snapshot"}

    # MobileVisionDriver reports full sanitized vision metrics without starting capture on boot
    mobile = MobileVisionDriver(
        LocalRootExecutor(already_root=False),
        JarvisSettings(vision_mode="hybrid", vision_keyframe_filter=True),
    )
    hybrid_app = build_daemon_app(mobile, auth_token=token, host="127.0.0.1")
    with TestClient(hybrid_app) as hybrid_client:
        resp = hybrid_client.get("/v1/health", headers=headers)
        assert resp.status_code == 200
        vision = resp.json()["vision"]
        assert vision["mode"] == "hybrid"
        assert vision["started"] is False
        assert vision["live"] is False
        assert vision["keyframe_filter"] is True
        assert vision["keyframes"] == 0
        assert vision["duplicates"] == 0
        assert vision["fallback"] == 0
