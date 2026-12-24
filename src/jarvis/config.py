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

    # Brain layer: "openai" (OpenAI/OpenRouter API) or "agy" (Google Antigravity CLI headless)
    brain_backend: Literal["openai", "agy"] = "openai"
    agy_command: str = "agy"
    agy_timeout_seconds: float = Field(default=180.0, ge=15.0, le=900.0)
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
        if self.safety_policy_path.is_absolute():
            return self.safety_policy_path
        cwd_candidate = Path.cwd() / self.safety_policy_path
        if cwd_candidate.exists():
            return cwd_candidate
        project_root = Path(__file__).resolve().parents[2]
        return project_root / self.safety_policy_path
