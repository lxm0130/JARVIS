"""Configuration management for JARVIS using pydantic-settings."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class JarvisSettings(BaseSettings):
    """Runtime settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_prefix="JARVIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Execution layer
    driver: Literal["mock", "adb", "daemon"] = "mock"
    adb_path: str = "adb"
    adb_serial: str | None = None
    use_root: bool = True
    prefer_silent_capture: bool = True
    screen_max_dim: int = Field(default=1280, ge=256, le=4096)
    screen_quality: int = Field(default=80, ge=30, le=95)
    vision_mode: Literal["snapshot", "hybrid", "stream"] = "snapshot"
    vision_idle_seconds: float = Field(default=10, ge=1, le=120)
    vision_burst_seconds: float = Field(default=3, ge=0.1, le=30)
    vision_keyframe_filter: bool = True
    vision_keyframe_diff: int = Field(default=3, ge=0, le=64)
    frame_stream_mode: Literal["off", "scrcpy", "screenrecord"] = "off"
    scrcpy_server_path: str = ""
    scrcpy_server_version: str = "2.7"
    ffmpeg_path: str = "ffmpeg"
    stream_max_fps: int = Field(default=15, ge=1, le=60)
    stream_bit_rate: int = Field(default=4_000_000, ge=500_000, le=20_000_000)
    daemon_base_url: str = "http://127.0.0.1:9009"
    daemon_token: str = ""

    # MCP server transport & auth
    mcp_transport: Literal["stdio", "streamable-http"] = "streamable-http"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8765, ge=1024, le=65535)
    mcp_auth_token: str = ""

    # Mobile PWA Session Hub (shared by Method B agent worker & Method C stdio MCP)
    hub_enabled: bool = True
    hub_host: str = "127.0.0.1"
    hub_port: int = Field(default=8765, ge=1024, le=65535)

    # Optional server-side voice transcription (/api/voice fallback)
    stt_base_url: str = "https://api.openai.com/v1"
    stt_api_key: str = ""
    stt_model: str = "whisper-1"
    stt_language: str = "zh"

    # Brain layer: "openai" (OpenRouter/OpenAI), "gemini" (direct Interactions API), "codex" (Codex CLI), or "agy"
    brain_backend: Literal["openai", "gemini", "codex", "agy"] = "openai"
    models_config_path: Path = Path("config/models.yaml")
    phone_keys: bool = False
    phone_cli_effort: Literal["default", "low", "medium", "high"] = "low"
    # Optional, single foreground package for supervised phone automation. Never a glob.
    phone_touch_package: str = Field(
        default="", pattern=r"^(?:[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z][A-Za-z0-9_]*)+)?$"
    )
    model_state_path: Path = Path(".jarvis_model_state.json")
    active_model_id: str = ""
    agy_command: str = "agy"
    agy_timeout_seconds: float = Field(default=180.0, ge=15.0, le=900.0)
    codex_command: str = "codex"
    codex_timeout_seconds: float = Field(default=180.0, ge=15.0, le=900.0)
    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1"
    openrouter_api_key: str = ""
    vlm_base_url: str = "https://openrouter.ai/api/v1"
    vlm_api_key: str = ""
    vlm_model: str = "openai/gpt-4o-mini"
    vlm_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)

    # Guardrails & loop controls
    safety_policy_path: Path = Path("config/safety_policy.yaml")
    max_steps: int = Field(default=25, ge=1, le=200)
    stuck_threshold: int = Field(default=3, ge=2, le=20)
    min_dhash_diff: int = Field(default=3, ge=0, le=64)
    post_action_wait_ms: int = Field(default=900, ge=0, le=10000)
    enable_fast_path: bool = True

    def resolve_policy_path(self) -> Path:
        """Resolve policy file relative to current working directory or project root."""
        return self._resolve_repo_path(self.safety_policy_path)

    def resolve_models_path(self) -> Path:
        """Resolve models catalog YAML relative to current working directory or project root."""
        return self._resolve_repo_path(self.models_config_path)

    @staticmethod
    def _resolve_repo_path(path: Path) -> Path:
        if path.is_absolute():
            return path
        cwd_candidate = Path.cwd() / path
        if cwd_candidate.exists():
            return cwd_candidate
        project_root = Path(__file__).resolve().parents[2]
        return project_root / path
