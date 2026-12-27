"""The capsule must acknowledge the exact write path before Android gets PASTE."""

import base64
import shlex
from unittest.mock import Mock

import pytest

from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.root_executor import (
    CommandResult,
    LocalRootExecutor,
    RootAction,
    RootExecutor,
    RootSecurityError,
)
from jarvis.models.actions import AllowedKeyCode

FOCUS = (
    b"mCurrentFocus=Window{123abc u0 com.test/.Test}\nmScreenOnFully=true\nisKeyguardShowing=false"
)
ACK = b"Broadcast completed: result=2052"


def ok(payload):
    return CommandResult(0, payload, b"")


def driver_for(*responses):
    ex = LocalRootExecutor(already_root=False)
    ex.execute = Mock(side_effect=responses)
    return AdbRootDriver(ex)


def test_fixed_private_receiver_and_literal_unicode_payload():
    ex = LocalRootExecutor(already_root=False)
    text = "你好，世界 1234 %s '$(x)' ;|& 🐱"
    argv = ex.build_host_argv(RootAction.WRITE_OVERLAY_CLIP, text=text)
    assert argv[:2] == ["su", "-c"]
    cmd = shlex.split(argv[-1])
    assert cmd[cmd.index("-n") + 1] == "com.jarvis.overlay/.ClipboardReceiver"
    assert text not in argv[-1]
    assert base64.urlsafe_b64decode(cmd[-1]).decode() == text
    for invalid in (None, "", "x" * 501, "x\x00", "a\n", "\r"):
        with pytest.raises(RootSecurityError):
            ex.build_remote_command(RootAction.WRITE_OVERLAY_CLIP, text=invalid)


@pytest.mark.parametrize("text", ["你好，世界 1234", "50%s", "甲 & 乙 🐱"])
async def test_unicode_pastes_once_after_ack_and_same_focus(text):
    driver = driver_for(ok(FOCUS), ok(ACK), ok(FOCUS), ok(b""))
    result = await driver.input_text(text)
    assert result.ok and text not in str(result)
    calls = driver.executor.execute.call_args_list
    assert [c.args[0] for c in calls] == [
        RootAction.FOCUSED_WINDOW,
        RootAction.WRITE_OVERLAY_CLIP,
        RootAction.FOCUSED_WINDOW,
        RootAction.INPUT_KEYEVENT,
    ]
    assert calls[-1].kwargs["code"] == AllowedKeyCode.PASTE


@pytest.mark.parametrize(
    "ack",
    [
        b"Broadcast completed: result=0",
        b"Broadcast completed: result=20520",
        b"No shell command implementation.",
        b"",
    ],
)
async def test_never_paste_stale_clip_on_false_success(ack):
    driver = driver_for(ok(FOCUS), ok(ack))
    result = await driver.input_text("中文")
    assert not result.ok and driver.executor.execute.call_count == 2


async def test_unsupported_legacy_clipboard_and_lost_focus():
    ex = RootExecutor()
    ex.execute = Mock(
        side_effect=[
            ok(b"mResumedActivity: ActivityRecord{1234 u0 com.test/.Test t42}"),
            ok(b"No shell command implementation."),
        ]
    )
    assert not (await AdbRootDriver(ex).input_text("中文")).ok
    assert ex.execute.call_count == 2
    driver = driver_for(ok(FOCUS), ok(ACK), ok(FOCUS.replace(b".Test", b".Other")))
    assert not (await driver.input_text("中文")).ok
    assert driver.executor.execute.call_count == 3


@pytest.mark.parametrize(
    "status",
    [
        b"isKeyguardShowing=true",
        b"mDreamingLockscreen=true",
        b"mScreenOnFully=false",
        b"mCurrentFocus=null",
    ],
)
async def test_locked_phone_not_treated_as_resumed_app(status):
    driver = driver_for(ok(status if b"null" in status else FOCUS + b"\n" + status))
    assert not (await driver.input_text("中文")).ok
    driver.executor.execute.assert_called_once_with(RootAction.FOCUSED_WINDOW)
