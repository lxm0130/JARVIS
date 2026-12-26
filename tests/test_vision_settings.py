"""Offline tests for Vision Engine config validation, daemon hot-reload, and Hub proxy routes."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from pydantic import ValidationError

from jarvis.brain.model_registry import ModelRegistry
from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.daemon_driver import OnDeviceDaemonDriver
from jarvis.executor.daemon_server import build_daemon_app
from jarvis.executor.mobile_vision import MobileVisionDriver
from jarvis.executor.root_executor import LocalRootExecutor
from jarvis.executor.vision_config import (
    RECOMMENDED_VISION_DEFAULTS,
    PhoneVisionStore,
    VisionEngineConfig,
)
from jarvis.hub.session_hub import SessionHub
from jarvis.hub.web import build_hub_app
from jarvis.mcp_server.server import create_mcp_server


def test_vision_config_rejects_unknown_fields_commands_and_bad_ranges(tmp_path) -> None:
    cfg = VisionEngineConfig()
    assert cfg.mode == "snapshot"
    assert cfg.stream_max_fps == 15
    assert cfg.screen_max_dim == 1280
    assert cfg.screen_quality == 80
    assert cfg.keyframe_filter is True
    assert cfg.keyframe_diff == 3
    assert cfg.idle_seconds == 10.0
    assert cfg.burst_seconds == 3.0

    for bad in (
        {"mode": "raw_shell"},
        {"ffmpeg_path": "/system/bin/sh"},
        {"fallback_always_on": False},
        {"unknown_key": 1},
        {"stream_max_fps": 0},
        {"stream_max_fps": 61},
        {"stream_max_fps": True},
        {"screen_max_dim": 100},
        {"screen_quality": 20},
        {"keyframe_filter": "yes"},
        {"keyframe_diff": -1},
        {"keyframe_diff": 65},
        {"idle_seconds": 0.5},
        {"burst_seconds": 60},
    ):
        with pytest.raises(ValidationError):
            VisionEngineConfig.model_validate(bad)

    store = PhoneVisionStore(tmp_path / ".phone-vision.json")
    assert store.load() is None
    store.save(RECOMMENDED_VISION_DEFAULTS)
    loaded = store.load()
    assert loaded == RECOMMENDED_VISION_DEFAULTS

    # Corrupted file degrades safely to None rather than crashing daemon startup
    (tmp_path / ".phone-vision.json").write_text('{"mode":"hybrid","cmd":"id"}', encoding="utf-8")
    assert store.load() is None


async def test_hub_to_daemon_vision_config_hot_reload_stop_reset_and_readonly(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("jarvis.executor.mobile_vision.shutil.which", lambda _: "/usr/bin/ffmpeg")

    daemon_token = "daemon-vision-secret-token-0123456789abcdef"
    hub_token = "hub-vision-secret-token-fedcba9876543210"
    store = PhoneVisionStore(tmp_path / ".phone-vision.json")

    # Start daemon in legacy default snapshot mode (AdbRootDriver + LocalRootExecutor)
    initial_driver = AdbRootDriver(
        executor=LocalRootExecutor(use_root=True, already_root=False),
        screen_max_dim=1280,
        screen_quality=80,
    )
    daemon_app = build_daemon_app(
        initial_driver,
        auth_token=daemon_token,
        host="127.0.0.1",
        vision_settings=JarvisSettings(_env_file=None, phone_keys=True, vision_mode="snapshot"),
        vision_store=store,
    )
    client_driver = OnDeviceDaemonDriver(
        base_url="http://127.0.0.1:9009",
        token=daemon_token,
        transport=httpx.ASGITransport(app=daemon_app),
    )

    cfg = JarvisSettings(_env_file=None, phone_keys=True, model_state_path=tmp_path / "state.json")
    registry = ModelRegistry.from_settings(cfg)
    hub = SessionHub()
    hub_app = build_hub_app(
        hub,
        auth_token=hub_token,
        phone_registry=registry,
        vision_driver=client_driver,
    )
    headers = {"Authorization": f"Bearer {hub_token}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=hub_app, client=("127.0.0.1", 43210)),
        base_url="http://127.0.0.1:8765",
    ) as client:
        # 1. Unauthorized rejected
        assert (await client.get("/api/vision")).status_code == 401
        assert (await client.post("/api/vision/config", json={"mode": "hybrid"})).status_code == 401

        client.headers.update(headers)

        # 2. Initial snapshot status is readable & editable on local phone
        r0 = await client.get("/api/vision")
        assert r0.status_code == 200
        d0 = r0.json()
        assert d0["mode"] == "snapshot"
        assert d0["editable"] is True
        assert d0["fallback_always_on"] is True
        assert daemon_token not in r0.text

        # 3. Unknown / command fields rejected with 400
        bad = await client.post(
            "/api/vision/config",
            json={"mode": "hybrid", "ffmpeg_path": "/bin/sh"},
        )
        assert bad.status_code == 400

        # 4. Hot-upgrade snapshot -> hybrid with custom settings & atomic persistence
        custom = {
            "mode": "hybrid",
            "stream_max_fps": 20,
            "screen_max_dim": 1080,
            "screen_quality": 75,
            "keyframe_filter": True,
            "keyframe_diff": 5,
            "idle_seconds": 12,
            "burst_seconds": 4,
        }
        r1 = await client.post("/api/vision/config", json=custom)
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["mode"] == "hybrid"
        assert d1["available"] is True
        assert d1["started"] is False
        assert d1["actual_source"] == "idle"
        assert d1["config"]["stream_max_fps"] == 20
        assert d1["config"]["keyframe_diff"] == 5
        assert store.load() == VisionEngineConfig.model_validate(custom)

        # 5. Stop capture endpoint returns clean idle state
        r_stop = await client.post("/api/vision/stop")
        assert r_stop.status_code == 200
        assert r_stop.json()["started"] is False
        assert r_stop.json()["actual_source"] == "idle"

        # 6. Reset restores recommended defaults (15 FPS / 1280 px / 80% / keyframe on / 10s idle)
        r_reset = await client.post("/api/vision/reset")
        assert r_reset.status_code == 200
        d_reset = r_reset.json()
        assert d_reset["config"] == RECOMMENDED_VISION_DEFAULTS.model_dump()
        assert store.load() == RECOMMENDED_VISION_DEFAULTS

    # 7. Remote VPS or non-loopback client is strictly read-only (GET editable=False, POST 403)
    remote_hub = build_hub_app(
        hub,
        auth_token=hub_token,
        phone_registry=None,
        vision_driver=client_driver,
    )
    for app_target, host in [(hub_app, "100.64.0.9"), (remote_hub, "127.0.0.1")]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_target, client=(host, 5555)),
            base_url="http://100.64.0.9:8765",
            headers=headers,
        ) as remote_client:
            rv = await remote_client.get("/api/vision")
            assert rv.status_code == 200
            assert rv.json()["editable"] is False
            assert (await remote_client.post("/api/vision/config", json=custom)).status_code == 403
            assert (await remote_client.post("/api/vision/stop")).status_code == 403
            assert (await remote_client.post("/api/vision/reset")).status_code == 403


@pytest.mark.parametrize("operation", ["config", "reset"])
async def test_mobile_vision_save_failure_keeps_running_and_stored_config(
    tmp_path, monkeypatch, operation
) -> None:
    settings = JarvisSettings(_env_file=None, vision_mode="hybrid", stream_max_fps=22)
    driver = MobileVisionDriver(LocalRootExecutor(), settings)
    original = driver.current_vision_config()
    original_buffer = driver.frame_buffer
    store = PhoneVisionStore(tmp_path / ".phone-vision.json")
    store.save(original)
    app = build_daemon_app(driver, vision_settings=settings, vision_store=store)
    change = (
        RECOMMENDED_VISION_DEFAULTS
        if operation == "reset"
        else VisionEngineConfig(mode="snapshot", screen_max_dim=960, idle_seconds=28)
    )
    path = f"/v1/vision/{operation}"
    payload = None if operation == "reset" else change.model_dump()

    def fail_save(config: VisionEngineConfig) -> None:
        assert config == change
        raise OSError("simulated storage failure")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        with monkeypatch.context() as patch:
            patch.setattr(store, "save", fail_save)
            failed = await client.post(path, json=payload)
            assert failed.status_code == 409
            assert "simulated storage failure" in failed.json()["error"]
        assert store.load() == original
        assert driver.current_vision_config() == original
        assert driver.frame_buffer is original_buffer
        assert (await client.get("/v1/vision")).json()["config"] == original.model_dump()

        retry = await client.post(path, json=payload)
        assert retry.status_code == 200
        assert (await client.get("/v1/vision")).json()["config"] == change.model_dump()
        assert store.load() == change


async def test_snapshot_settings_survive_refresh_and_stop(tmp_path) -> None:
    store = PhoneVisionStore(tmp_path / ".phone-vision.json")
    app = build_daemon_app(
        AdbRootDriver(LocalRootExecutor()),
        vision_settings=JarvisSettings(_env_file=None, vision_mode="snapshot"),
        vision_store=store,
    )
    config = VisionEngineConfig(
        mode="snapshot",
        stream_max_fps=23,
        screen_max_dim=960,
        screen_quality=70,
        keyframe_filter=False,
        keyframe_diff=6,
        idle_seconds=28,
        burst_seconds=4.5,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        saved = await client.post("/v1/vision/config", json=config.model_dump())
        assert saved.status_code == 200
        assert saved.json()["config"] == config.model_dump()
        assert store.load() == config
        for response in (await client.get("/v1/vision"), await client.post("/v1/vision/stop")):
            assert response.status_code == 200
            assert response.json()["config"] == config.model_dump()
            assert response.json()["keyframe_filter"] is False


async def test_mobile_vision_config_rollback_and_11_mcp_tools_invariant(monkeypatch) -> None:
    monkeypatch.setattr("jarvis.executor.mobile_vision.shutil.which", lambda _: "/usr/bin/ffmpeg")

    driver = MobileVisionDriver(
        LocalRootExecutor(already_root=False),
        JarvisSettings(_env_file=None, vision_mode="hybrid", stream_max_fps=15),
    )

    # Simulate failure during buffer rebuild -> previous config must be rolled back cleanly
    def _boom(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("simulated reconfigure failure")

    monkeypatch.setattr(driver, "_build_buffer", _boom)
    with pytest.raises(RuntimeError, match="simulated reconfigure failure"):
        await driver.apply_vision_config(VisionEngineConfig(mode="stream", stream_max_fps=30))
    assert driver.mode == "hybrid"
    assert driver.stream_max_fps == 15

    # Verify strict 11-tool MCP invariant is untouched
    mcp, _ = create_mcp_server(JarvisSettings(_env_file=None, driver="mock"))
    tools = await mcp.list_tools()
    assert len(tools) == 11
    await asyncio.sleep(0)
