"""Model catalog registry resolving OpenRouter, direct Gemini, Codex CLI, and Antigravity profiles.

Security guarantee:
- API keys are resolved strictly on the server from environment or an opt-in private phone store.
- `list_public_info()` only exposes sanitized metadata (`ModelProfileInfo`), never secrets.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml

from jarvis.brain.agy_runner import AgyCliRunner
from jarvis.brain.codex_runner import CodexCliRunner
from jarvis.brain.vlm_provider import (
    GeminiDirectVLMProvider,
    OpenAICompatibleVLMProvider,
    VLMProvider,
)
from jarvis.config import JarvisSettings
from jarvis.hub.models import ModelProfileInfo
from jarvis.hub.session_hub import SessionHub

BackendKind = Literal["openai", "gemini", "codex", "agy"]

_OPENROUTER_PREFIX = "openrouter:"
_OPENROUTER_SLUG_RE = re.compile(r"^[a-zA-Z0-9._-]+/[a-zA-Z0-9._:@-]+$")
_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_CATALOG_TTL_SECONDS = 600.0


def normalize_openrouter_slug(raw: str) -> str:
    """Validate and normalize an OpenRouter model slug (e.g. `google/gemini-3-flash-preview`)."""
    slug = raw.strip()
    if slug.startswith(_OPENROUTER_PREFIX):
        slug = slug[len(_OPENROUTER_PREFIX) :].strip()
    if not slug or len(slug) > 120 or not _OPENROUTER_SLUG_RE.match(slug):
        raise ValueError(
            f"无效的 OpenRouter 模型 ID：{raw!r}（应为 `提供商/模型名`，例如 `openai/gpt-4o-mini` 或 `qwen/qwen2.5-vl-72b-instruct:free`）"
        )
    return slug


@dataclass(frozen=True)
class ModelProfile:
    """Internal server-side model profile specification."""

    id: str
    label: str
    provider: str
    backend: BackendKind
    model: str
    base_url: str = ""
    api_key_env: str = ""
    command: str = ""


PHONE_ENDPOINTS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1",
    "openai": "https://api.openai.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "deepseek": "https://api.deepseek.com",
}


class ModelRegistry:
    """Loads `config/models.yaml`, checks runtime availability, persists selection, and builds runners."""

    def __init__(
        self,
        settings: JarvisSettings,
        profiles: list[ModelProfile],
        *,
        default_profile_id: str = "",
        state_path: Path | None = None,
    ) -> None:
        self.settings = settings
        self._profiles: dict[str, ModelProfile] = {p.id: p for p in profiles}
        self._order: list[str] = [p.id for p in profiles]
        self._default_profile_id = default_profile_id
        self._state_path = state_path
        self._vlm_cache: dict[str, VLMProvider] = {}
        self._custom_openrouter_slugs: list[str] = []
        self._or_catalog_cache: list[dict[str, Any]] | None = None
        self._or_catalog_fetched_at: float = 0.0
        self._load_persisted_custom_models()
        self.phone_path = (state_path.with_name(".phone-providers.json")
                           if settings.phone_keys and state_path else None)
        self._phone: dict[str, dict] = {}
        if self.phone_path and self.phone_path.exists():
            self._phone = json.loads(self.phone_path.read_text(encoding="utf8"))
            self._refresh_phone_models()

    def _refresh_phone_models(self):
        self._vlm_cache.clear()
        for pid in list(self._order):
            if pid.startswith("phone:"):
                self._order.remove(pid)
                del self._profiles[pid]
        for name, item in self._phone.items():
            for model in item["models"]:
                pid = f"phone:{name}:{model}"
                self._profiles[pid] = ModelProfile(
                    id=pid, label=f"{name} · {model}", provider=name, model=model,
                    backend="gemini" if name == "gemini" else "openai", base_url=PHONE_ENDPOINTS[name])
                self._order.insert(0, pid)

    def configure_phone(self, name: str, model: str, key: str, remove: bool = False) -> str:
        import tempfile
        if not self.phone_path or name not in PHONE_ENDPOINTS:
            raise ValueError
        updated = self._phone.copy()
        if remove:
            updated.pop(name, None)
        else:
            previous = updated.get(name, {})
            key = key or previous.get("key", "")
            if (not re.fullmatch(r"[!-~]{8,512}", key)
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,119}", model)
                or key in model or model.startswith(("sk-", "AIza"))):
                raise ValueError
            models = [m for m in previous.get("models", []) if m != model] + [model]
            if len(models) > 50:
                raise ValueError
            updated[name] = {"models": models, "key": key}
        with tempfile.NamedTemporaryFile(mode="w", dir=self.phone_path.parent, delete=False) as out:
            temp = Path(out.name)
            json.dump(updated, out)
        temp.replace(self.phone_path)
        self._phone = updated
        self._refresh_phone_models()
        return self.resolve_initial_model_id() if remove else f"phone:{name}:{model}"


    @classmethod
    def from_settings(cls, settings: JarvisSettings, *, persist_state: bool = True) -> ModelRegistry:
        """Load model catalog from `config/models.yaml` and merge `.env` defaults."""
        profiles: list[ModelProfile] = []
        default_id = ""
        cfg_path = settings.resolve_models_path()

        if cfg_path.is_file():
            raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            default_id = str(raw.get("default_profile", "")).strip()
            for item in raw.get("profiles", []):
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                backend = str(item.get("backend", "openai")).strip()
                if backend not in ("openai", "gemini", "codex", "agy"):
                    continue
                profiles.append(
                    ModelProfile(
                        id=str(item["id"]).strip(),
                        label=str(item.get("label") or item["id"]).strip(),
                        provider=str(item.get("provider") or backend).strip(),
                        backend=backend,  # type: ignore[arg-type]
                        model=str(item.get("model") or "default").strip(),
                        base_url=str(item.get("base_url") or "").strip(),
                        api_key_env=str(item.get("api_key_env") or "").strip(),
                        command=str(item.get("command") or "").strip(),
                    )
                )

        # Ensure custom `.env` VLM model is always selectable even if not listed in models.yaml
        existing_openai_models = {
            (p.base_url.rstrip("/"), p.model) for p in profiles if p.backend == "openai"
        }
        env_pair = (settings.vlm_base_url.rstrip("/"), settings.vlm_model)
        if settings.vlm_api_key and env_pair not in existing_openai_models:
            profiles.insert(
                0,
                ModelProfile(
                    id="env-vlm-custom",
                    label=f"{settings.vlm_model} (.env)",
                    provider="custom",
                    backend="openai",
                    model=settings.vlm_model,
                    base_url=settings.vlm_base_url,
                    api_key_env="JARVIS_VLM_API_KEY",
                ),
            )

        if not profiles:
            profiles = [
                ModelProfile(
                    id="gemini-helium",
                    label="Gemini Helium (直连)",
                    provider="gemini",
                    backend="gemini",
                    model="gemini-helium",
                    base_url=settings.gemini_base_url,
                    api_key_env="GEMINI_API_KEY",
                ),
                ModelProfile(
                    id="openrouter-gpt4o-mini",
                    label="GPT-4o mini (OpenRouter)",
                    provider="openrouter",
                    backend="openai",
                    model=settings.vlm_model,
                    base_url=settings.vlm_base_url,
                    api_key_env="OPENROUTER_API_KEY",
                ),
                ModelProfile(
                    id="codex-default",
                    label="Codex CLI (默认)",
                    provider="codex",
                    backend="codex",
                    model="default",
                ),
                ModelProfile(
                    id="agy-default",
                    label="Antigravity CLI (agy)",
                    provider="antigravity",
                    backend="agy",
                    model="default",
                ),
            ]

        if settings.phone_keys and not any(p.id == "agy-hydrogen" for p in profiles):
            base = next((p for p in profiles if p.id == "agy-default" and p.backend == "agy"
                         and p.model == "default"), None)
            if base:
                profiles.append(replace(
                    base, id="agy-hydrogen", label="Agy · Hydrogen Low",
                    model="gemini-4-hydrogen-low",
                ))

        state_path = settings.model_state_path if persist_state else None
        return cls(
            settings=settings,
            profiles=profiles,
            default_profile_id=default_id,
            state_path=state_path,
        )

    def _resolve_api_key(self, profile: ModelProfile) -> str:
        if profile.provider in self._phone and profile.base_url == PHONE_ENDPOINTS[profile.provider]:
            return self._phone[profile.provider]["key"]
        if profile.api_key_env:
            env_val = os.environ.get(profile.api_key_env, "").strip()
            if env_val:
                return env_val

        if profile.backend == "gemini":
            return (
                self.settings.gemini_api_key.strip()
                or os.environ.get("GEMINI_API_KEY", "").strip()
                or os.environ.get("GOOGLE_API_KEY", "").strip()
            )

        if profile.provider == "openrouter":
            return (
                self.settings.openrouter_api_key.strip()
                or os.environ.get("OPENROUTER_API_KEY", "").strip()
                or self.settings.vlm_api_key.strip()
            )

        return self.settings.vlm_api_key.strip()

    def _resolve_cli_command(self, profile: ModelProfile) -> str:
        if profile.command:
            return profile.command
        if profile.backend == "codex":
            return self.settings.codex_command
        if profile.backend == "agy":
            return self.settings.agy_command
        return ""

    def check_availability(self, profile: ModelProfile) -> tuple[bool, str]:
        if profile.backend in ("openai", "gemini"):
            key = self._resolve_api_key(profile)
            if not key or key == "your-api-key-here":
                hint = profile.api_key_env or (
                    "GEMINI_API_KEY" if profile.backend == "gemini" else "JARVIS_VLM_API_KEY"
                )
                return False, f"未配置 {hint}"
            return True, ""

        cmd = self._resolve_cli_command(profile)
        if not cmd or shutil.which(cmd) is None:
            return False, f"未安装 `{cmd or profile.backend}` CLI"
        return True, ""

    def _read_state_json(self) -> dict[str, Any]:
        if self._state_path is None or not self._state_path.is_file():
            return {}
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_state_json(self, *, active_model_id: str | None = None) -> None:
        if self._state_path is None:
            return
        state = self._read_state_json()
        if active_model_id is not None:
            state["active_model_id"] = active_model_id
        state["custom_openrouter_models"] = list(self._custom_openrouter_slugs)
        try:
            self._state_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def _load_persisted_custom_models(self) -> None:
        state = self._read_state_json()
        raw_list = state.get("custom_openrouter_models")
        if not isinstance(raw_list, list):
            return
        for raw in raw_list:
            if not isinstance(raw, str):
                continue
            try:
                self._add_openrouter_profile_internal(normalize_openrouter_slug(raw), persist=False)
            except ValueError:
                continue

    def _add_openrouter_profile_internal(self, slug: str, *, persist: bool) -> ModelProfile:
        # Reuse existing OpenRouter profile if exact slug is already registered
        for pid in self._order:
            p = self._profiles[pid]
            if p.provider == "openrouter" and p.model == slug:
                return p

        pid = f"{_OPENROUTER_PREFIX}{slug}"
        profile = ModelProfile(
            id=pid,
            label=f"{slug} (OpenRouter)",
            provider="openrouter",
            backend="openai",
            model=slug,
            base_url=_OPENROUTER_BASE_URL,
            api_key_env="OPENROUTER_API_KEY",
        )
        self._profiles[pid] = profile
        # Insert custom OpenRouter profiles right after preset OpenRouter profiles (or at front)
        insert_at = 0
        for idx, existing_id in enumerate(self._order):
            if self._profiles[existing_id].provider == "openrouter":
                insert_at = idx + 1
        self._order.insert(insert_at, pid)
        if slug not in self._custom_openrouter_slugs:
            self._custom_openrouter_slugs.append(slug)
        if persist:
            self._write_state_json()
        return profile

    def register_custom_openrouter_model(self, raw_slug: str) -> ModelProfileInfo:
        """Register (or reuse) any OpenRouter model slug dynamically at runtime."""
        slug = normalize_openrouter_slug(raw_slug)
        profile = self._add_openrouter_profile_internal(slug, persist=True)
        avail, reason = self.check_availability(profile)
        return ModelProfileInfo(
            id=profile.id,
            label=profile.label,
            provider=profile.provider,
            backend=profile.backend,
            model=profile.model,
            available=avail,
            unavailable_reason=reason,
        )

    def get_profile(self, profile_id: str) -> ModelProfile | None:
        profile = self._profiles.get(profile_id)
        if profile is not None:
            return profile
        if profile_id.startswith(_OPENROUTER_PREFIX):
            slug = normalize_openrouter_slug(profile_id)
            return self._add_openrouter_profile_internal(slug, persist=True)
        return None

    async def search_openrouter_models(
        self,
        *,
        query: str = "",
        vision_only: bool = True,
        limit: int = 30,
        force_refresh: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> list[dict[str, Any]]:
        """Query and cache OpenRouter's live model catalog for manual picking."""
        now = time.monotonic()
        if (
            force_refresh
            or self._or_catalog_cache is None
            or (now - self._or_catalog_fetched_at) > _CATALOG_TTL_SECONDS
        ):
            api_key = (
                self._phone.get("openrouter", {}).get("key") or self.settings.openrouter_api_key.strip()
                or os.environ.get("OPENROUTER_API_KEY", "").strip()
                or self.settings.vlm_api_key.strip()
            )
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
                resp = await client.get(f"{_OPENROUTER_BASE_URL}/models", headers=headers)
                resp.raise_for_status()
                raw_data = resp.json().get("data", [])

            parsed: list[dict[str, Any]] = []
            for item in raw_data:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                arch = item.get("architecture") or {}
                modalities = arch.get("input_modalities") or []
                modality_str = str(arch.get("modality") or "")
                supports_vision = (
                    "image" in [str(m).lower() for m in modalities]
                    or "image" in modality_str.partition("->")[0].lower()
                )
                pricing = item.get("pricing") or {}
                parsed.append(
                    {
                        "id": str(item["id"]),
                        "name": str(item.get("name") or item["id"]),
                        "context_length": int(item.get("context_length") or 0),
                        "supports_vision": supports_vision,
                        "prompt_price": str(pricing.get("prompt") or ""),
                    }
                )
            self._or_catalog_cache = parsed
            self._or_catalog_fetched_at = now

        q = query.strip().lower()
        results: list[dict[str, Any]] = []
        for entry in self._or_catalog_cache or []:
            if vision_only and not entry["supports_vision"]:
                continue
            if q and q not in entry["id"].lower() and q not in entry["name"].lower():
                continue
            results.append(entry)
            if len(results) >= max(1, min(2000, limit)):
                break
        return results

    def list_public_info(self) -> list[ModelProfileInfo]:
        items: list[ModelProfileInfo] = []
        for pid in self._order:
            p = self._profiles[pid]
            avail, reason = self.check_availability(p)
            items.append(
                ModelProfileInfo(
                    id=p.id,
                    label=p.label,
                    provider=p.provider,
                    backend=p.backend,
                    model=p.model,
                    available=avail,
                    unavailable_reason=reason,
                )
            )
        return items

    def load_persisted_model_id(self) -> str:
        return str(self._read_state_json().get("active_model_id", "")).strip()

    def save_persisted_model_id(self, model_id: str) -> None:
        self._write_state_json(active_model_id=model_id)

    def resolve_initial_model_id(self) -> str:
        """Pick initial active model: persisted choice -> explicit env -> matching available backend -> default."""
        infos = {m.id: m for m in self.list_public_info()}

        persisted = self.load_persisted_model_id()
        if persisted and persisted in infos and infos[persisted].available:
            return persisted

        if self.settings.active_model_id and self.settings.active_model_id in infos:
            return self.settings.active_model_id

        # Prefer an available profile matching configured `JARVIS_BRAIN_BACKEND`
        for pid in self._order:
            info = infos[pid]
            if info.backend == self.settings.brain_backend and info.available:
                return pid

        # Otherwise fall back to default_profile if available, or first available profile
        if self._default_profile_id in infos and infos[self._default_profile_id].available:
            return self._default_profile_id

        for pid in self._order:
            if infos[pid].available:
                return pid

        if self._default_profile_id in infos:
            return self._default_profile_id
        return self._order[0] if self._order else ""

    def get_vlm_provider(self, profile_id: str) -> VLMProvider:
        """Build or return cached VLMProvider for `openai` (OpenRouter/custom) or `gemini` direct."""
        profile = self.get_profile(profile_id)
        if profile is None:
            raise ValueError(f"Unknown model profile: {profile_id!r}")
        if profile.backend not in ("openai", "gemini"):
            raise ValueError(f"Profile '{profile_id}' uses CLI backend '{profile.backend}', not VLMProvider")

        cached = self._vlm_cache.get(profile.id)
        if cached is not None:
            return cached

        api_key = self._resolve_api_key(profile)
        if not api_key or api_key == "your-api-key-here":
            hint = profile.api_key_env or "JARVIS_VLM_API_KEY"
            raise ValueError(f"模型 [{profile.label}] 尚未配置密钥（请设置 {hint}）")

        provider: VLMProvider
        if profile.backend == "gemini":
            provider = GeminiDirectVLMProvider(
                api_key=api_key,
                model=profile.model,
                base_url=profile.base_url or self.settings.gemini_base_url,
                timeout=self.settings.vlm_timeout_seconds,
            )
        else:
            provider = OpenAICompatibleVLMProvider(
                api_key=api_key,
                model=profile.model,
                base_url=profile.base_url or self.settings.vlm_base_url,
                timeout=self.settings.vlm_timeout_seconds,
            )

        self._vlm_cache[profile.id] = provider
        return provider

    def create_cli_runner(
        self,
        profile_id: str,
        *,
        hub: SessionHub | None = None,
    ) -> AgyCliRunner | CodexCliRunner:
        """Build a headless CLI runner (`codex` or `agy`) for the given profile."""
        profile = self._profiles.get(profile_id)
        if profile is None:
            raise ValueError(f"Unknown model profile: {profile_id!r}")
        cmd = self._resolve_cli_command(profile)
        if profile.backend == "codex":
            return CodexCliRunner(
                command=cmd or self.settings.codex_command,
                model=profile.model,
                timeout_seconds=self.settings.codex_timeout_seconds,
                phone_effort=self.settings.phone_cli_effort,
                phone_token=self.settings.mcp_auth_token if self.settings.phone_keys else "",
                hub=hub,
            )
        if profile.backend == "agy":
            return AgyCliRunner(
                command=cmd or self.settings.agy_command,
                model=profile.model,
                timeout_seconds=self.settings.agy_timeout_seconds,
                phone_effort=self.settings.phone_cli_effort,
                phone_token=self.settings.mcp_auth_token if self.settings.phone_keys else "",
                hub=hub,
            )
        raise ValueError(f"Profile '{profile_id}' is not a CLI backend (backend={profile.backend})")
