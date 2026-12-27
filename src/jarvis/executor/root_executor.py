"""Whitelisted RootExecutor adapter: encapsulates su commands without exposing raw shell."""

from __future__ import annotations

import base64
import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from enum import Enum
from typing import Any

from jarvis.models.actions import AllowedKeyCode


class RootSecurityError(ValueError):
    """Raised when a command or argument violates RootExecutor's strict whitelist."""


class RootAction(str, Enum):
    """Strictly enumerated operations permitted through RootExecutor."""

    CHECK_ROOT_ID = "check_root_id"
    GET_SELINUX_MODE = "get_selinux_mode"
    SCREENCAP_PNG = "screencap_png"
    DISPLAY_SIZE = "display_size"
    DISPLAY_INPUT = "display_input"
    LOCAL_VIDEO_PIPE = "local_video_pipe"
    SCREENRECORD_H264 = "screenrecord_h264"
    DUMPSYS_TOP_ACTIVITY = "dumpsys_top_activity"
    FOCUSED_WINDOW = "focused_window"
    INPUT_TAP = "input_tap"
    INPUT_SWIPE = "input_swipe"
    INPUT_KEYEVENT = "input_keyevent"
    INPUT_ASCII_TEXT = "input_ascii_text"
    SET_CLIPBOARD_TEXT = "set_clipboard_text"
    WRITE_OVERLAY_CLIP = "write_overlay_clip"
    START_ACTIVITY_COMPONENT = "start_activity_component"
    START_ACTIVITY_URI = "start_activity_uri"
    RESOLVE_LAUNCHER = "resolve_launcher"
    LAUNCH_PACKAGE = "launch_package"


# Strict validation regexes to prevent command/shell metacharacter injection
_PACKAGE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+$")
_COMPONENT_RE = re.compile(
    r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+/\.?[a-zA-Z0-9_.$]+$"
)
_URI_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://[^\s'\"`$;|&<>\\\x00-\x1f]+$")
_SAFE_ASCII_TEXT_RE = re.compile(r"^[\x20-\x7e]+$")
_FORBIDDEN_SHELL_CHARS = re.compile(r"[\x00\r\n`$;|&<>]")


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def stdout_text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace").strip()

    @property
    def stderr_text(self) -> str:
        return self.stderr.decode("utf-8", errors="replace").strip()


class RootExecutor:
    """Executes strictly whitelisted Android commands via ADB + `su -c`.

    Never accepts arbitrary shell strings from callers or LLMs.
    Does not modify global debug properties, SELinux state, or system partitions.
    """

    def __init__(
        self,
        adb_path: str = "adb",
        serial: str | None = None,
        use_root: bool = True,
        timeout: float = 15.0,
    ) -> None:
        self.adb_path = adb_path
        self.serial = serial
        self.use_root = use_root
        self.timeout = timeout

    def _adb_prefix(self) -> list[str]:
        cmd = [self.adb_path]
        if self.serial:
            cmd.extend(["-s", self.serial])
        return cmd

    def build_remote_command(self, action: RootAction, **params: Any) -> str:
        """Build a strictly validated Android shell command from a whitelisted RootAction."""
        if not isinstance(action, RootAction):
            raise RootSecurityError(f"Action must be a RootAction enum, got: {action!r}")

        if action == RootAction.CHECK_ROOT_ID:
            return "id"

        if action == RootAction.DISPLAY_SIZE:
            return "/system/bin/wm size"
        if action == RootAction.DISPLAY_INPUT:
            return "/system/bin/dumpsys input"

        if action == RootAction.GET_SELINUX_MODE:
            return "getenforce"

        if action == RootAction.SCREENCAP_PNG:
            # Disable PTY ONLCR (\n -> \r\n) translation under Magisk/KernelSU su and stream PNG to stdout
            return "stty -onlcr 2>/dev/null; screencap -p"

        if action == RootAction.LOCAL_VIDEO_PIPE:
            # A Termux uid cannot signal a root-owned recorder. The fixed supervisor
            # owns exactly its own child; stdin carries EOF/stop, never a command.
            time_limit = self._require_int_range(params.get("time_limit", 15), "time_limit", 5, 180)
            record = self.build_remote_command(
                RootAction.SCREENRECORD_H264, **{**params, "time_limit": time_limit}
            )
            return (
                f"{record} </dev/null & child=$!; "
                f"exec >/dev/null; read -r -t {time_limit} unused; "
                'kill -INT "$child" 2>/dev/null; '
                'i=0; while kill -0 "$child" 2>/dev/null && [ "$i" -lt 10 ]; '
                'do sleep 0.1; i=$((i+1)); done; '
                'kill -KILL "$child" 2>/dev/null; wait "$child" 2>/dev/null'
            )

        if action == RootAction.SCREENRECORD_H264:
            width = self._require_int_range(params.get("width"), "width", 128, 4096)
            height = self._require_int_range(params.get("height"), "height", 128, 4096)
            bit_rate = self._require_int_range(
                params.get("bit_rate", 4_000_000), "bit_rate", 500_000, 20_000_000
            )
            time_limit = self._require_int_range(params.get("time_limit", 180), "time_limit", 5, 180)
            return (
                "stty -onlcr 2>/dev/null; "
                f"screenrecord --output-format=h264 --size {width}x{height} "
                f"--bit-rate {bit_rate} --time-limit {time_limit} -"
            )

        if action == RootAction.DUMPSYS_TOP_ACTIVITY:
            return "dumpsys activity activities"

        if action == RootAction.FOCUSED_WINDOW:
            return "dumpsys window | grep -E 'mCurrentFocus=|isKeyguardShowing=|mDreamingLockscreen=|mScreenOnFully='"

        if action == RootAction.INPUT_TAP:
            x = self._require_non_neg_int(params.get("x"), "x")
            y = self._require_non_neg_int(params.get("y"), "y")
            return f"input tap {x} {y}"

        if action == RootAction.INPUT_SWIPE:
            x1 = self._require_non_neg_int(params.get("x1"), "x1")
            y1 = self._require_non_neg_int(params.get("y1"), "y1")
            x2 = self._require_non_neg_int(params.get("x2"), "x2")
            y2 = self._require_non_neg_int(params.get("y2"), "y2")
            duration_ms = self._require_int_range(params.get("duration_ms"), "duration_ms", 50, 3000)
            return f"input swipe {x1} {y1} {x2} {y2} {duration_ms}"

        if action == RootAction.INPUT_KEYEVENT:
            code = params.get("code")
            if not isinstance(code, AllowedKeyCode):
                raise RootSecurityError(f"Keycode must be an AllowedKeyCode enum, got: {code!r}")
            return f"input keyevent {code.android_code}"

        if action == RootAction.INPUT_ASCII_TEXT:
            text = str(params.get("text", ""))
            if not text or not _SAFE_ASCII_TEXT_RE.match(text):
                raise RootSecurityError("INPUT_ASCII_TEXT only accepts non-empty printable ASCII")
            if _FORBIDDEN_SHELL_CHARS.search(text):
                raise RootSecurityError("Text contains forbidden shell metacharacters")
            # Android `input text` treats %s as space; wrap safely with shlex.quote
            encoded = text.replace(" ", "%s")
            return f"input text {shlex.quote(encoded)}"

        if action == RootAction.WRITE_OVERLAY_CLIP:
            text = params.get("text")
            if not isinstance(text, str) or not 1 <= len(text) <= 500 or re.search(r"[\x00-\x1f\x7f-\x9f]", text):
                raise RootSecurityError("Expected 1..500 printable Unicode characters")
            payload = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")
            return (
                "am broadcast --user current --receiver-foreground "
                "-n com.jarvis.overlay/.ClipboardReceiver -a com.jarvis.overlay.WRITE_CLIP "
                f"--es payload {shlex.quote(payload)}"
            )

        if action == RootAction.SET_CLIPBOARD_TEXT:
            text = str(params.get("text", ""))
            if not text or "\x00" in text:
                raise RootSecurityError("Clipboard text must be non-empty and free of NUL bytes")
            # Legacy ROMs only. Some devices print "No shell command implementation" and exit 0.
            return f"cmd clipboard set text {shlex.quote(text)}"

        if action == RootAction.START_ACTIVITY_COMPONENT:
            component = str(params.get("component", "")).strip()
            if not _COMPONENT_RE.match(component):
                raise RootSecurityError(f"Invalid Android component name: {component!r}")
            return f"am start -n {shlex.quote(component)}"

        if action == RootAction.START_ACTIVITY_URI:
            uri = str(params.get("uri", "")).strip()
            if not _URI_RE.match(uri):
                raise RootSecurityError(f"Invalid or unsafe URI: {uri!r}")
            return f"am start -a android.intent.action.VIEW -d {shlex.quote(uri)}"

        if action == RootAction.RESOLVE_LAUNCHER:
            package = str(params.get("package", "")).strip()
            if not _PACKAGE_RE.match(package):
                raise RootSecurityError(f"Invalid Android package name: {package!r}")
            return f"cmd package resolve-activity --brief {shlex.quote(package)}"

        if action == RootAction.LAUNCH_PACKAGE:
            package = str(params.get("package", "")).strip()
            if not _PACKAGE_RE.match(package):
                raise RootSecurityError(f"Invalid Android package name: {package!r}")
            return f"monkey -p {shlex.quote(package)} -c android.intent.category.LAUNCHER 1"

        raise RootSecurityError(f"Unhandled RootAction: {action}")

    def build_host_argv(
        self,
        action: RootAction,
        *,
        binary_stdout: bool = False,
        force_no_root: bool = False,
        **params: Any,
    ) -> list[str]:
        """Build the host subprocess argument vector (no host shell=True)."""
        remote_cmd = self.build_remote_command(action, **params)
        subcmd = "exec-out" if binary_stdout else "shell"
        if self.use_root and not force_no_root:
            # Wrap in single-quoted su -c argument for Android sh
            return [*self._adb_prefix(), subcmd, f"su -c {shlex.quote(remote_cmd)}"]
        return [*self._adb_prefix(), subcmd, remote_cmd]

    def _is_tcp_serial(self) -> bool:
        return bool(self.serial and ":" in self.serial)

    def _reconnect_tcp_if_needed(self) -> None:
        if self._is_tcp_serial() and self.serial:
            subprocess.run(
                [self.adb_path, "connect", self.serial],
                capture_output=True,
                timeout=8.0,
                check=False,
            )

    def _run_with_tcp_retry(self, argv: list[str], timeout: float) -> CommandResult:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout, check=False)
        res = CommandResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
        if (
            res.returncode != 0
            and self._is_tcp_serial()
            and ("not found" in res.stderr_text.lower() or "offline" in res.stderr_text.lower())
        ):
            self._reconnect_tcp_if_needed()
            proc = subprocess.run(argv, capture_output=True, timeout=timeout, check=False)
            res = CommandResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
        return res

    def execute(
        self,
        action: RootAction,
        *,
        binary_stdout: bool = False,
        force_no_root: bool = False,
        timeout: float | None = None,
        **params: Any,
    ) -> CommandResult:
        """Execute a whitelisted action on the connected Android device."""
        argv = self.build_host_argv(
            action,
            binary_stdout=binary_stdout,
            force_no_root=force_no_root,
            **params,
        )
        return self._run_with_tcp_retry(argv, timeout=timeout or self.timeout)

    def run_readonly_adb_query(self, query_args: list[str], timeout: float = 10.0) -> CommandResult:
        """Execute a fixed read-only ADB query (for diagnostics only, never LLM-supplied)."""
        allowed_prefixes = {
            ("devices",),
            ("shell", "wm", "size"),
            ("shell", "dumpsys", "input"),
            ("shell", "getprop", "ro.product.model"),
            ("shell", "getprop", "ro.build.version.release"),
            ("shell", "getprop", "ro.build.version.sdk"),
            ("forward", "--list"),
            ("reverse", "--list"),
        }
        if tuple(query_args) not in allowed_prefixes:
            raise RootSecurityError(f"Read-only ADB query not in whitelist: {query_args!r}")
        argv = [*self._adb_prefix(), *query_args]
        return self._run_with_tcp_retry(argv, timeout=timeout)

    @staticmethod
    def _require_non_neg_int(val: Any, name: str) -> int:
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise RootSecurityError(f"Parameter '{name}' must be a non-negative int, got {val!r}")
        return val

    @staticmethod
    def _require_int_range(val: Any, name: str, lo: int, hi: int) -> int:
        if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi):
            raise RootSecurityError(f"Parameter '{name}' must be int in [{lo}, {hi}], got {val!r}")
        return val


class LocalRootExecutor(RootExecutor):
    """On-device whitelisted RootExecutor running directly on Android without ADB.

    Reuses the exact `RootAction` command whitelist and strict parameter validation of
    `RootExecutor`, executing commands directly via `su -c` (e.g. from Termux) or
    `/system/bin/sh -c` (when already running as uid 0 under Magisk).
    """

    _LOCAL_READONLY_QUERIES = {
        ("shell", "wm", "size"): ["wm", "size"],
        ("shell", "dumpsys", "input"): ["dumpsys", "input"],
        ("shell", "getprop", "ro.product.model"): ["getprop", "ro.product.model"],
        ("shell", "getprop", "ro.build.version.release"): ["getprop", "ro.build.version.release"],
        ("shell", "getprop", "ro.build.version.sdk"): ["getprop", "ro.build.version.sdk"],
    }

    def __init__(
        self,
        *,
        use_root: bool = True,
        already_root: bool | None = None,
        su_path: str = "su",
        shell_path: str = "/system/bin/sh",
        timeout: float = 15.0,
    ) -> None:
        super().__init__(adb_path="", serial="on-device-local", use_root=use_root, timeout=timeout)
        if already_root is None:
            geteuid = getattr(os, "geteuid", None)
            self.already_root = bool(geteuid() == 0) if callable(geteuid) else False
        else:
            self.already_root = already_root
        self.su_path = su_path
        self.shell_path = shell_path

    def build_host_argv(
        self,
        action: RootAction,
        *,
        binary_stdout: bool = False,
        force_no_root: bool = False,
        **params: Any,
    ) -> list[str]:
        del binary_stdout
        remote_cmd = self.build_remote_command(action, **params)
        if self.use_root and not force_no_root and not self.already_root:
            return [self.su_path, "-c", remote_cmd]
        return [self.shell_path, "-c", remote_cmd]

    def _run_with_tcp_retry(self, argv: list[str], timeout: float) -> CommandResult:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout, check=False)
        return CommandResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)

    def run_readonly_adb_query(self, query_args: list[str], timeout: float = 10.0) -> CommandResult:
        key = tuple(query_args)
        if self.use_root and key in (("shell", "wm", "size"), ("shell", "dumpsys", "input")):
            action = RootAction.DISPLAY_SIZE if key[1] == "wm" else RootAction.DISPLAY_INPUT
            return self._run_with_tcp_retry(self.build_host_argv(action), timeout)
        local_argv = self._LOCAL_READONLY_QUERIES.get(key)
        if local_argv is None:
            raise RootSecurityError(f"Read-only local query not in whitelist: {query_args!r}")
        return self._run_with_tcp_retry(local_argv, timeout=timeout)
