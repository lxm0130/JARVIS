"""Safety policy configuration and approval token models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PolicyLimits(BaseModel):
    max_steps: int = 25
    stuck_threshold: int = 3
    min_dhash_diff: int = 3
    swipe_min_duration_ms: int = 50
    swipe_max_duration_ms: int = 3000
    max_text_length: int = 500


class SafetyPolicyConfig(BaseModel):
    """YAML-backed safety guardrail rules."""

    approval_ttl_seconds: int = Field(default=120, ge=10, le=600)
    limits: PolicyLimits = Field(default_factory=PolicyLimits)
    sensitive_packages: list[str] = Field(default_factory=list)
    sensitive_activity_patterns: list[str] = Field(default_factory=list)
    sensitive_keywords: list[str] = Field(default_factory=list)
    sensitive_uri_patterns: list[str] = Field(default_factory=list)
    allowed_keycodes: list[str] = Field(default_factory=list)


class RiskAssessment(BaseModel):
    """Outcome of evaluating an atomic action against safety guardrails."""

    decision: Literal["allow", "confirm", "deny"]
    reason: str = ""
    matched_rules: list[str] = Field(default_factory=list)
    approval_id: str | None = None


class PendingApproval(BaseModel):
    """One-time confirmation token bound to an exact action fingerprint."""

    approval_id: str
    action: str
    fingerprint: str
    reason: str
    expires_at: float
