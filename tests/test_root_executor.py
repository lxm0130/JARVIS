"""Unit tests for RootExecutor command whitelisting and injection prevention."""

import pytest

from jarvis.executor.root_executor import RootAction, RootExecutor, RootSecurityError
from jarvis.models.actions import AllowedKeyCode


def test_whitelisted_commands_build_safely() -> None:
    ex = RootExecutor(adb_path="adb", serial="192.168.1.157:5555", use_root=True)
    assert ex.build_remote_command(RootAction.INPUT_TAP, x=120, y=340) == "input tap 120 340"
    assert (
        ex.build_remote_command(RootAction.INPUT_SWIPE, x1=10, y1=20, x2=30, y2=40, duration_ms=250)
        == "input swipe 10 20 30 40 250"
    )
    assert ex.build_remote_command(RootAction.INPUT_KEYEVENT, code=AllowedKeyCode.BACK) == "input keyevent 4"
    assert (
        ex.build_remote_command(RootAction.START_ACTIVITY_COMPONENT, component="com.android.settings/.Settings")
        == "am start -n com.android.settings/.Settings"
    )
    argv = ex.build_host_argv(RootAction.INPUT_TAP, x=10, y=20)
    assert argv[:4] == ["adb", "-s", "192.168.1.157:5555", "shell"]
    assert "su -c" in argv[4]


@pytest.mark.parametrize(
    "bad_component",
    [
        "com.example/.Act; rm -rf /",
        "com.example/.Act && id",
        "$(reboot)",
        "not_a_package",
    ],
)
def test_rejects_component_injection(bad_component: str) -> None:
    ex = RootExecutor()
    with pytest.raises(RootSecurityError):
        ex.build_remote_command(RootAction.START_ACTIVITY_COMPONENT, component=bad_component)


@pytest.mark.parametrize(
    "bad_uri",
    [
        "https://example.com;id",
        "https://example.com`whoami`",
        "javascript:alert(1)",
        "http://example.com/a|b",
    ],
)
def test_rejects_uri_injection(bad_uri: str) -> None:
    ex = RootExecutor()
    with pytest.raises(RootSecurityError):
        ex.build_remote_command(RootAction.START_ACTIVITY_URI, uri=bad_uri)


def test_rejects_shell_metachars_in_ascii_text() -> None:
    ex = RootExecutor()
    with pytest.raises(RootSecurityError):
        ex.build_remote_command(RootAction.INPUT_ASCII_TEXT, text="hello; rm -rf /")


def test_rejects_non_enum_action_and_unwhitelisted_query() -> None:
    ex = RootExecutor()
    with pytest.raises(RootSecurityError):
        ex.build_remote_command("rm -rf /")  # type: ignore[arg-type]
    with pytest.raises(RootSecurityError):
        ex.run_readonly_adb_query(["shell", "setenforce", "0"])
