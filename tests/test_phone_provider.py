"""Phone-only credential handling, isolated from the public model catalog."""

import httpx

from jarvis.brain.model_registry import ModelRegistry
from jarvis.config import JarvisSettings
from jarvis.hub.session_hub import SessionHub
from jarvis.hub.web import build_hub_app


async def test_phone_configuration(tmp_path):
    cfg = JarvisSettings(_env_file=None, phone_keys=True, model_state_path=tmp_path / "state.json")
    reg = ModelRegistry.from_settings(cfg)
    hub = SessionHub()
    hub.configure_models(reg.list_public_info(), on_model_changed=reg.save_persisted_model_id)
    app = build_hub_app(hub, auth_token="test", phone_registry=reg)
    url = "/api/phone/provider"
    payload = {"provider": "qwen", "model": "qwen-vl-max", "key": "temporary_test_value"}
    headers = {"Authorization": "Bearer test"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        assert (await c.post(url, json=payload)).status_code == 401
        assert (await c.post(url + "?token=test", json=payload)).status_code == 401
        c.headers.update(headers)
        for bad in (
            {"provider": "invalid"},
            {"base_url": "https://example.org"},
            {"model": "bad id"},
        ):
            assert (await c.post(url, json=payload | bad)).status_code == 400
        saved = await c.post(url, json=payload)
        assert saved.status_code == 200
        pid = "phone:qwen:qwen-vl-max"
        assert saved.json()["active_model_id"] == pid
        assert payload["key"] not in saved.text
        assert payload["key"] not in (await c.get("/api/snapshot")).text
        assert payload["key"] not in cfg.model_state_path.read_text()
        restored = ModelRegistry.from_settings(cfg)
        assert restored.resolve_initial_model_id() == pid
        assert restored.get_vlm_provider(pid).client.api_key == payload["key"]
        before = reg.get_vlm_provider(pid)
        assert (await c.post(url, json=payload | {"key": "rotated_example"})).status_code == 200
        assert reg.get_vlm_provider(pid) is not before
        assert reg.get_vlm_provider(pid).client.api_key == "rotated_example"
        assert (await c.post(url, json={"provider": "qwen", "model": "second"})).status_code == 200
        assert (await c.post(url, json={"provider": "qwen", "remove": True})).status_code == 200
        assert ModelRegistry.from_settings(cfg).get_profile(pid) is None
    for target, host in [(app, "10.0.0.1"), (build_hub_app(hub, auth_token="test"), "127.0.0.1")]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=target, client=(host, 1234)),
            base_url="http://localhost",
            headers=headers,
        ) as c:
            assert (await c.post(url, json=payload)).status_code == 401


async def test_catalog_beyond_first_hundred():
    registry = ModelRegistry(JarvisSettings(_env_file=None), [])
    rows = [{"id": f"org/model-{i}", "architecture": {"modality": "text->image"}} for i in range(489)]
    rows.append({"id": "org/end", "architecture": {"input_modalities": ["image"]}})
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"data": rows}))
    all_rows = await registry.search_openrouter_models(vision_only=False, limit=2000, transport=transport)
    assert len(all_rows) == 490
    assert [r["id"] for r in await registry.search_openrouter_models()] == ["org/end"]
