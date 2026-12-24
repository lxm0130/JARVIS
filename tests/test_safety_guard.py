"""Unit tests for SafetyGuard sensitive action interception and one-time approvals."""

from pathlib import Path

from jarvis.models.screen import ForegroundInfo
from jarvis.security.guard import SafetyGuard

POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "safety_policy.yaml"


def test_allows_safe_tap_on_launcher() -> None:
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    fg = ForegroundInfo(package="com.android.launcher3", activity=".Launcher")
    res = guard.evaluate("tap", {"x": 500, "y": 500, "coord_space": "normalized"}, foreground=fg)
    assert res.decision == "allow"


def test_intercepts_sensitive_payment_package_and_consumes_onetime_token() -> None:
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    fg = ForegroundInfo(package="com.eg.android.AlipayGphone", activity=".CashierActivity")
    args = {"x": 500, "y": 800, "coord_space": "normalized"}

    first = guard.evaluate("tap", args, foreground=fg, intent_summary="Tap confirm")
    assert first.decision == "confirm"
    assert first.approval_id is not None

    # Token must NOT work for a different coordinate (tamper protection)
    tampered = guard.evaluate(
        "tap",
        {"x": 100, "y": 100, "coord_space": "normalized"},
        foreground=fg,
        approval_id=first.approval_id,
    )
    assert tampered.decision == "confirm"

    # Token works once for the exact original action
    approved = guard.evaluate("tap", args, foreground=fg, approval_id=first.approval_id)
    assert approved.decision == "allow"

    # Replaying the same token must be rejected
    replayed = guard.evaluate("tap", args, foreground=fg, approval_id=first.approval_id)
    assert replayed.decision == "confirm"


def test_intercepts_sensitive_keywords_and_uri() -> None:
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    fg = ForegroundInfo(package="com.example.chat", activity=".ChatActivity")

    text_check = guard.evaluate("input_text", {"text": "确认转账500元"}, foreground=fg)
    assert text_check.decision == "confirm"

    uri_check = guard.evaluate("start_activity", {"component_or_uri": "alipays://platformapi/startapp"}, foreground=fg)
    assert uri_check.decision == "confirm"


def test_denies_invalid_keycode_and_swipe_duration() -> None:
    guard = SafetyGuard.from_yaml(POLICY_PATH)
    assert guard.evaluate("keyevent", {"code": "POWER_OFF_SHELL"}).decision == "deny"
    assert guard.evaluate("swipe", {"duration_ms": 99999}).decision == "deny"
