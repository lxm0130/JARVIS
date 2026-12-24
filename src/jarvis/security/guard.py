"""Execution-layer and orchestration-layer sensitive operation safety guard."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any

import yaml

from jarvis.models.actions import AllowedKeyCode
from jarvis.models.policy import PendingApproval, RiskAssessment, SafetyPolicyConfig
from jarvis.models.screen import ForegroundInfo


class SafetyGuard:
    """Evaluates atomic actions for sensitive context/content and enforces one-time approvals."""

    def __init__(self, policy: SafetyPolicyConfig | None = None) -> None:
        self.policy = policy or SafetyPolicyConfig()
        self._pending: dict[str, PendingApproval] = {}
        self._activity_regexes = [re.compile(p) for p in self.policy.sensitive_activity_patterns]
        self._uri_regexes = [re.compile(p, re.IGNORECASE) for p in self.policy.sensitive_uri_patterns]

    @classmethod
    def from_yaml(cls, path: Path) -> SafetyGuard:
        if not path.exists():
            return cls(SafetyPolicyConfig())
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls(SafetyPolicyConfig.model_validate(raw))

    def _prune_expired(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._pending.items() if v.expires_at <= now]
        for key in expired:
            del self._pending[key]

    @staticmethod
    def _fingerprint(action: str, args: dict[str, Any]) -> str:
        # Exclude volatile confirmation fields from the canonical action hash
        canonical = {k: v for k, v in sorted(args.items()) if k not in {"approval_id", "intent_summary"}}
        payload = json.dumps({"action": action, "args": canonical}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def issue_approval(self, action: str, args: dict[str, Any], reason: str) -> str:
        """Create a short-lived one-time approval token bound to this exact action."""
        self._prune_expired()
        approval_id = f"appr_{secrets.token_hex(8)}"
        self._pending[approval_id] = PendingApproval(
            approval_id=approval_id,
            action=action,
            fingerprint=self._fingerprint(action, args),
            reason=reason,
            expires_at=time.monotonic() + self.policy.approval_ttl_seconds,
        )
        return approval_id

    def consume_approval(self, approval_id: str, action: str, args: dict[str, Any]) -> bool:
        """Validate and consume a one-time approval token if it matches the exact action."""
        self._prune_expired()
        pending = self._pending.get(approval_id)
        if not pending:
            return False
        if pending.action != action or pending.fingerprint != self._fingerprint(action, args):
            return False
        del self._pending[approval_id]
        return True

    def validate_keycode(self, code: str | int) -> AllowedKeyCode | None:
        """Validate that a keycode is in the strict allowlist."""
        allowed_names = (
            set(self.policy.allowed_keycodes)
            if self.policy.allowed_keycodes
            else {k.value for k in AllowedKeyCode}
        )
        if isinstance(code, int):
            from jarvis.models.actions import INT_TO_KEYCODE

            key = INT_TO_KEYCODE.get(code)
            if key and key.value in allowed_names:
                return key
            return None

        normalized = str(code).strip().upper()
        if normalized.startswith("KEYCODE_"):
            normalized = normalized[len("KEYCODE_") :]
        if normalized.isdigit():
            return self.validate_keycode(int(normalized))
        if normalized not in allowed_names:
            return None
        try:
            return AllowedKeyCode(normalized)
        except ValueError:
            return None

    def evaluate(
        self,
        action: str,
        args: dict[str, Any],
        foreground: ForegroundInfo | None = None,
        intent_summary: str = "",
        approval_id: str | None = None,
    ) -> RiskAssessment:
        """Evaluate whether an action may execute, requires confirmation, or must be denied."""
        # Hard technical bounds first (cannot be bypassed even with approval)
        if action == "swipe":
            duration_ms = int(args.get("duration_ms", 0))
            if (
                duration_ms < self.policy.limits.swipe_min_duration_ms
                or duration_ms > self.policy.limits.swipe_max_duration_ms
            ):
                return RiskAssessment(
                    decision="deny",
                    reason=(
                        f"swipe duration_ms={duration_ms} out of bounds "
                        f"[{self.policy.limits.swipe_min_duration_ms}, {self.policy.limits.swipe_max_duration_ms}]"
                    ),
                    matched_rules=["limit:swipe_duration"],
                )

        if action == "input_text":
            text = str(args.get("text", ""))
            if len(text) > self.policy.limits.max_text_length:
                return RiskAssessment(
                    decision="deny",
                    reason=f"input_text length {len(text)} exceeds limit {self.policy.limits.max_text_length}",
                    matched_rules=["limit:max_text_length"],
                )

        if action == "keyevent":
            if self.validate_keycode(args.get("code", "")) is None:
                return RiskAssessment(
                    decision="deny",
                    reason=f"keyevent '{args.get('code')}' is not in the allowed keycode whitelist",
                    matched_rules=["whitelist:keycode"],
                )

        # Sensitive context & content checks (require human confirmation)
        matched: list[str] = []

        if foreground is not None and action in {"tap", "swipe", "input_text", "keyevent"}:
            if foreground.package in self.policy.sensitive_packages:
                matched.append(f"sensitive_package:{foreground.package}")
            for regex in self._activity_regexes:
                if regex.search(foreground.activity) or regex.search(foreground.raw_component):
                    matched.append(f"sensitive_activity:{regex.pattern}")
                    break

        if action == "start_activity":
            target = str(args.get("component_or_uri", ""))
            for pkg in self.policy.sensitive_packages:
                if target == pkg or target.startswith(f"{pkg}/"):
                    matched.append(f"sensitive_target_package:{pkg}")
                    break
            for regex in self._uri_regexes:
                if regex.search(target):
                    matched.append(f"sensitive_uri:{regex.pattern}")
                    break

        # Keyword check across input text, target URI, and planner's declared intent
        haystack_parts = [intent_summary]
        if action == "input_text":
            haystack_parts.append(str(args.get("text", "")))
        elif action == "start_activity":
            haystack_parts.append(str(args.get("component_or_uri", "")))
        haystack = " ".join(p for p in haystack_parts if p).lower()

        for kw in self.policy.sensitive_keywords:
            if kw.lower() in haystack:
                matched.append(f"sensitive_keyword:{kw}")
                break

        if not matched:
            return RiskAssessment(decision="allow")

        if approval_id and self.consume_approval(approval_id, action, args):
            return RiskAssessment(
                decision="allow",
                reason="Approved via valid one-time human confirmation token",
                matched_rules=matched,
            )

        reason = f"Sensitive operation intercepted ({', '.join(matched)}); explicit human confirmation required."
        new_approval_id = self.issue_approval(action, args, reason)
        return RiskAssessment(
            decision="confirm",
            reason=reason,
            matched_rules=matched,
            approval_id=new_approval_id,
        )
