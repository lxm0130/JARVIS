"""Offline unit tests for ModelRegistry, GeminiDirectVLMProvider, CodexCliRunner, and Hub model selection."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from starlette.testclient import TestClient

from jarvis.brain.agy_runner import _format_agy_error
from jarvis.brain.codex_runner import CodexCliRunner
from jarvis.brain.hub_worker import dispatch_hub_message
from jarvis.brain.model_registry import ModelProfile, ModelRegistry
from jarvis.brain.vlm_provider import GeminiDirectVLMProvider, PlannedStep, VLMProvider
from jarvis.config import JarvisSettings
from jarvis.executor.mock_driver import MockDeviceState, MockDriver
from jarvis.hub.models import ModelProfileInfo
from jarvis.hub.session_hub import SessionHub
from jarvis.hub.web import build_hub_app
from jarvis.mcp_server.server import create_mcp_server
from jarvis.models.screen import ForegroundInfo, ScreenCapture
from jarvis.security.guard import SafetyGuard

POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "safety_policy.yaml"


def test_phone_agy_hydrogen_is_opt_in(tmp_path: Path) -> None:
    cfg = JarvisSettings(phone_keys=True, models_config_path=tmp_path / "missing.yaml")
    registry = ModelRegistry.from_settings(cfg, persist_state=False)
    assert registry.create_cli_runner("agy-default").model == "default"
    fast = registry.create_cli_runner("agy-hydrogen")
    assert fast.model == "gemini-4-hydrogen-low"
    assert fast.command == cfg.agy_command
    cfg.phone_keys = False
    assert ModelRegistry.from_settings(cfg, persist_state=False).get_profile("agy-hydrogen") is None


@pytest.mark.parametrize("model", ["default", "custom"])
def test_agy_preserves_operator_catalog(tmp_path: Path, model: str) -> None:
    path = tmp_path / "models.yaml"
    path.write_text(
        f"profiles:\n  - {{id: agy-default, backend: agy, model: {model}}}\n"
        + ("  - {id: agy-hydrogen, backend: agy, model: pinned}\n" if model == "default" else ""),
        encoding="utf-8",
    )
    cfg = JarvisSettings(phone_keys=True, models_config_path=path)
    registry = ModelRegistry.from_settings(cfg, persist_state=False)
    if model == "default":
        assert registry.create_cli_runner("agy-hydrogen").model == "pinned"
    else:
        assert registry.get_profile("agy-hydrogen") is None


def _dummy_screen() -> ScreenCapture:
    return ScreenCapture(
        image_base64="AAAA",
        mime_type="image/jpeg",
        physical_width=1080,
        physical_height=2340,
        scaled_width=540,
        scaled_height=1170,
        scale_x=0.5,
        scale_y=0.5,
        rotation=0,
        dhash="0123456789abcdef",
        capture_backend="mock",
    )


async def test_gemini_direct_vlm_provider_interactions_rest_schema() -> None:
    captured_req: dict = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_req["url"] = str(request.url)
        captured_req["api_key"] = request.headers.get("x-goog-api-key")
        captured_req["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "v1_test_123",
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {
                                        "thought": "Tap Settings icon",
                                        "intent_summary": "Open settings",
                                        "risk_level": "low",
                                        "action": "tap",
                                        "args": {"x": 500, "y": 420},
                                    }
                                ),
                            }
                        ],
                    }
                ],
            },
        )

    provider = GeminiDirectVLMProvider(
        api_key="gm-secret-test-key",
        model="gemini-helium",
        base_url="https://generativelanguage.googleapis.com/v1",
        transport=httpx.MockTransport(_handler),
    )
    step = await provider.plan_next_step(
        goal="Open Settings",
        screen=_dummy_screen(),
        foreground=ForegroundInfo(package="com.android.launcher3", activity=".Launcher"),
        history=[],
    )
    assert step.action == "tap"
    assert step.args == {"x": 500, "y": 420}
    assert captured_req["url"] == "https://generativelanguage.googleapis.com/v1/interactions"
    assert captured_req["api_key"] == "gm-secret-test-key"
    assert captured_req["body"]["model"] == "gemini-helium"
    assert captured_req["body"]["store"] is False
    assert "temperature" not in captured_req["body"]
    assert captured_req["body"]["response_format"] == {"type": "text", "mime_type": "application/json"}
    assert captured_req["body"]["input"][1]["type"] == "image"
    assert captured_req["body"]["input"][1]["data"] == "AAAA"


def test_model_registry_sanitizes_secrets_and_persists_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-key")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    state_file = tmp_path / "model_state.json"
    cfg = JarvisSettings(
        gemini_api_key="super-secret-gemini-key",
        vlm_api_key="",
        openrouter_api_key="",
        model_state_path=state_file,
    )
    with patch("jarvis.brain.model_registry.shutil.which", return_value=None):
        registry = ModelRegistry.from_settings(cfg)
        public = registry.list_public_info()

    # Never leak API keys into public metadata
    serialized = json.dumps([m.model_dump() for m in public], ensure_ascii=False)
    assert "super-secret-gemini-key" not in serialized

    by_id = {m.id: m for m in public}
    assert by_id["gemini-helium"].available is True
    assert by_id["openrouter-gpt4o-mini"].available is False
    assert "OPENROUTER_API_KEY" in by_id["openrouter-gpt4o-mini"].unavailable_reason
    assert by_id["codex-default"].available is False

    assert registry.resolve_initial_model_id() == "gemini-helium"
    registry.save_persisted_model_id("gemini-4-neon")
    with patch("jarvis.brain.model_registry.shutil.which", return_value=None):
        registry2 = ModelRegistry.from_settings(cfg)
        assert registry2.resolve_initial_model_id() == "gemini-4-neon"


async def test_codex_runner_executes_and_handles_missing_and_abort(tmp_path: Path) -> None:
    hub = SessionHub()

    # 1. Missing binary reports clear alert
    missing_runner = CodexCliRunner(command="nonexistent_codex_xyz", hub=hub)
    res_missing = await missing_runner.run("打开设置")
    assert res_missing.ok is False
    assert res_missing.stopped_reason == "codex_not_found"

    # 2. Fake codex executable writes clean final answer to `-o` file
    fake_codex = tmp_path / "fake_codex.py"
    fake_codex.write_text(
        "import sys, pathlib\n"
        "args = sys.argv[1:]\n"
        "assert 'exec' in args and '--sandbox' in args\n"
        "out_idx = args.index('-o') + 1\n"
        "pathlib.Path(args[out_idx]).write_text('已通过 Codex 完成操作', encoding='utf-8')\n"
        "print('noisy stdout log')\n",
        encoding="utf-8",
    )

    import sys

    class FakeCodexRunner(CodexCliRunner):
        def _resolve_binary(self) -> str | None:
            return sys.executable

        def build_argv(self, binary: str, output_file: Path) -> list[str]:
            return [binary, str(fake_codex), *super().build_argv("codex", output_file)[1:]]

    runner = FakeCodexRunner(model="gpt-5.3-codex", hub=hub)
    res_ok = await runner.run("打开设置", model_label="Codex (gpt-5.3-codex)")
    assert res_ok.ok is True
    assert res_ok.output == "已通过 Codex 完成操作"
    assert hub.snapshot().messages[-1].text == "已通过 Codex 完成操作"

    # 3. Abort terminates long-running codex subprocess promptly
    slow_script = tmp_path / "slow_codex.py"
    slow_script.write_text("import time; time.sleep(30)\n", encoding="utf-8")

    class SlowCodexRunner(CodexCliRunner):
        def _resolve_binary(self) -> str | None:
            return sys.executable

        def build_argv(self, binary: str, output_file: Path) -> list[str]:
            del output_file
            return [binary, str(slow_script)]

    slow = SlowCodexRunner(hub=hub, timeout_seconds=30.0)

    async def _abort_soon() -> None:
        await asyncio.sleep(0.15)
        await hub.request_abort()

    abort_task = asyncio.create_task(_abort_soon())
    res_aborted = await slow.run("长任务")
    await abort_task
    assert res_aborted.ok is False
    assert res_aborted.stopped_reason == "user_aborted"


def test_agy_error_formatter_friendly_messages() -> None:
    auth_msg = _format_agy_error("Authentication required. Please visit https://accounts.google.com/...", 1)
    assert "Keyring" in auth_msg and "accounts.google.com" not in auth_msg
    geo_msg = _format_agy_error("FAILED_PRECONDITION (code 400): User location is not supported", 1)
    assert "FAILED_PRECONDITION" in geo_msg


def test_hub_model_selection_rest_and_ws_sync() -> None:
    hub = SessionHub()
    models = [
        ModelProfileInfo(
            id="gemini-helium",
            label="Gemini Helium (直连)",
            provider="gemini",
            backend="gemini",
            model="gemini-helium",
            available=True,
        ),
        ModelProfileInfo(
            id="openrouter-gpt4o-mini",
            label="GPT-4o mini (OpenRouter)",
            provider="openrouter",
            backend="openai",
            model="openai/gpt-4o-mini",
            available=True,
        ),
        ModelProfileInfo(
            id="codex-default",
            label="Codex CLI",
            provider="codex",
            backend="codex",
            model="default",
            available=False,
            unavailable_reason="未安装 `codex` CLI",
        ),
    ]
    hub.configure_models(models, active_model_id="gemini-helium")

    app = build_hub_app(hub, auth_token="model-tok")
    client = TestClient(app)
    headers = {"Authorization": "Bearer model-tok"}

    # Auth required
    assert client.get("/api/models").status_code == 401
    assert client.post("/api/model", json={"model_id": "openrouter-gpt4o-mini"}).status_code == 401

    # List models
    listed = client.get("/api/models", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["active_model_id"] == "gemini-helium"
    assert len(listed.json()["models"]) == 3

    # Unavailable model rejected cleanly
    bad = client.post("/api/model", headers=headers, json={"model_id": "codex-default"})
    assert bad.status_code == 400

    # Valid switch via WebSocket broadcasts `model_changed`
    with client.websocket_connect("/ws?token=model-tok") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert snap["data"]["active_model_id"] == "gemini-helium"
        assert len(snap["data"]["available_models"]) == 3

        ws.send_json({"type": "select_model", "model_id": "openrouter-gpt4o-mini"})
        ev1 = ws.receive_json()
        assert ev1["type"] == "model_changed"
        assert ev1["data"]["active_model_id"] == "openrouter-gpt4o-mini"
        ev2 = ws.receive_json()
        assert ev2["type"] == "message"
        assert "GPT-4o mini" in ev2["data"]["text"]


async def test_dynamic_hub_worker_routes_by_selected_model() -> None:
    hub = SessionHub()
    driver = MockDriver(MockDeviceState())
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    settings = JarvisSettings(driver="mock", gemini_api_key="k1", openrouter_api_key="k2")
    _, service = create_mcp_server(settings, driver=driver, guard=guard, hub=hub)

    used_models: list[str] = []

    class StubVLM(VLMProvider):
        def __init__(self, tag: str) -> None:
            self.tag = tag

        async def plan_next_step(self, goal, screen, foreground, history, feedback=""):
            del goal, screen, foreground, history, feedback
            used_models.append(self.tag)
            return PlannedStep(action="done", args={"summary": f"done-by-{self.tag}"})

    profiles = [
        ModelProfile(
            id="gemini-helium",
            label="Gemini Helium",
            provider="gemini",
            backend="gemini",
            model="gemini-helium",
            api_key_env="GEMINI_API_KEY",
        ),
        ModelProfile(
            id="openrouter-gpt4o-mini",
            label="GPT-4o mini",
            provider="openrouter",
            backend="openai",
            model="openai/gpt-4o-mini",
            api_key_env="OPENROUTER_API_KEY",
        ),
    ]
    registry = ModelRegistry(settings, profiles, default_profile_id="gemini-helium")
    registry._vlm_cache["gemini-helium"] = StubVLM("gemini-helium")
    registry._vlm_cache["openrouter-gpt4o-mini"] = StubVLM("openrouter-gpt4o-mini")
    hub.configure_models(
        [
            ModelProfileInfo(
                id="gemini-helium",
                label="Gemini Helium",
                provider="gemini",
                backend="gemini",
                model="gemini-helium",
                available=True,
            ),
            ModelProfileInfo(
                id="openrouter-gpt4o-mini",
                label="GPT-4o mini",
                provider="openrouter",
                backend="openai",
                model="openai/gpt-4o-mini",
                available=True,
            ),
        ],
        active_model_id="gemini-helium",
    )

    await dispatch_hub_message("检查当前界面", hub=hub, service=service, settings=settings, registry=registry)
    await hub.set_active_model("openrouter-gpt4o-mini")
    await dispatch_hub_message("再次检查界面", hub=hub, service=service, settings=settings, registry=registry)

    assert used_models == ["gemini-helium", "openrouter-gpt4o-mini"]


async def test_custom_openrouter_arbitrary_model_persist_search_and_hub_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-live-test-key")
    state_file = tmp_path / "or_state.json"
    cfg = JarvisSettings(openrouter_api_key="or-live-test-key", model_state_path=state_file)
    registry = ModelRegistry.from_settings(cfg)

    # Rejects malformed OpenRouter slugs
    with pytest.raises(ValueError):
        registry.register_custom_openrouter_model("not-a-valid-slug")
    with pytest.raises(ValueError):
        registry.register_custom_openrouter_model("bad/model;rm -rf /")

    # Reuses preset profile when exact slug matches preset
    reused = registry.register_custom_openrouter_model("openai/gpt-4o-mini")
    assert reused.id == "openrouter-gpt4o-mini"

    # Dynamically registers arbitrary OpenRouter model & persists across reload
    added = registry.register_custom_openrouter_model("qwen/qwen2.5-vl-72b-instruct:free")
    assert added.id == "openrouter:qwen/qwen2.5-vl-72b-instruct:free"
    assert added.available is True
    registry.save_persisted_model_id(added.id)

    registry_reloaded = ModelRegistry.from_settings(cfg)
    assert registry_reloaded.resolve_initial_model_id() == "openrouter:qwen/qwen2.5-vl-72b-instruct:free"
    assert registry_reloaded.get_profile("openrouter:qwen/qwen2.5-vl-72b-instruct:free") is not None

    # Search OpenRouter live catalog with vision filtering & caching
    fetch_calls = 0

    def _or_handler(request: httpx.Request) -> httpx.Response:
        nonlocal fetch_calls
        fetch_calls += 1
        assert str(request.url) == "https://openrouter.ai/api/v1/models"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "qwen/qwen2.5-vl-72b-instruct:free",
                        "name": "Qwen 2.5 VL 72B (free)",
                        "context_length": 32768,
                        "architecture": {"input_modalities": ["text", "image"]},
                        "pricing": {"prompt": "0"},
                    },
                    {
                        "id": "deepseek/deepseek-r1",
                        "name": "DeepSeek R1 (text only)",
                        "context_length": 65536,
                        "architecture": {"input_modalities": ["text"]},
                        "pricing": {"prompt": "0.000001"},
                    },
                    {
                        "id": "meta-llama/llama-4-maverick",
                        "name": "Llama 4 Maverick Vision",
                        "context_length": 131072,
                        "architecture": {"modality": "text+image->text"},
                        "pricing": {"prompt": "0.0000002"},
                    },
                ]
            },
        )

    transport = httpx.MockTransport(_or_handler)
    vision_hits = await registry.search_openrouter_models(query="", vision_only=True, transport=transport)
    assert [m["id"] for m in vision_hits] == [
        "qwen/qwen2.5-vl-72b-instruct:free",
        "meta-llama/llama-4-maverick",
    ]
    # Second call hits in-memory cache (no second HTTP fetch)
    qwen_hits = await registry.search_openrouter_models(query="qwen", vision_only=True, transport=transport)
    assert len(qwen_hits) == 1 and qwen_hits[0]["id"] == "qwen/qwen2.5-vl-72b-instruct:free"
    assert fetch_calls == 1

    # Hub REST + WebSocket custom model selection & catalog endpoint
    hub = SessionHub()
    hub.configure_models(
        registry.list_public_info(),
        registry.resolve_initial_model_id(),
        on_model_changed=registry.save_persisted_model_id,
        custom_openrouter_resolver=registry.register_custom_openrouter_model,
        openrouter_catalog_search=lambda **kw: registry.search_openrouter_models(transport=transport, **kw),
    )
    app = build_hub_app(hub, auth_token="or-tok")
    client = TestClient(app)
    headers = {"Authorization": "Bearer or-tok"}

    assert client.get("/api/openrouter/models").status_code == 401
    cat_resp = client.get("/api/openrouter/models?q=llama&vision_only=true", headers=headers)
    assert cat_resp.status_code == 200
    assert cat_resp.json()["models"][0]["id"] == "meta-llama/llama-4-maverick"

    post_custom = client.post(
        "/api/model",
        headers=headers,
        json={"provider": "openrouter", "custom_model": "meta-llama/llama-4-maverick"},
    )
    assert post_custom.status_code == 200
    assert post_custom.json()["active_model_id"] == "openrouter:meta-llama/llama-4-maverick"

    with client.websocket_connect("/ws?token=or-tok") as ws:
        _ = ws.receive_json()  # initial snapshot
        ws.send_json(
            {
                "type": "select_model",
                "provider": "openrouter",
                "custom_model": "google/gemini-3-flash-preview",
            }
        )
        ev = ws.receive_json()
        assert ev["type"] == "model_changed"
        assert ev["data"]["active_model_id"] == "openrouter:google/gemini-3-flash-preview"
        assert any(
            m["id"] == "openrouter:google/gemini-3-flash-preview"
            for m in ev["data"]["available_models"]
        )
