"""Termux-only adapters. Never return CLI output, credentials or login codes."""

import asyncio
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

# Only the phone MCP wrappers accept these non-interactive calls. Mutating
# navigation is constrained there as well as by the normal SafetyGuard.
PHONE_TOOLS = ("get_foreground", "get_screen", "wait_for_screen_settle", "keyevent", "start_activity")
PHONE_RULES = """
For navigation use start_activity with a package name only, or keyevent HOME or BACK.
Do not retry a denied operation. Check the resulting foreground after navigation.
Return the result as plain output; do not call reply_to_user or other tools.
"""


def agy_settings() -> str:
    return json.dumps({"permissions": {"allow": [f"mcp(jarvis-android/{t})" for t in PHONE_TOOLS]}})


MCP = "http://127.0.0.1:8765/mcp"


def cli_env(kind: str) -> dict[str, str]:
    keep = (
        "HOME",
        "PATH",
        "PREFIX",
        "TMPDIR",
        "LANG",
        "TERM",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "ANDROID_ROOT",
        "ANDROID_DATA",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "CODEX_HOME",
    )
    env = {k: os.environ[k] for k in keep if k in os.environ}
    if kind == "agy":
        home = Path.home() / ".local/state/jarvis/agy-home"
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        env.update(HOME=str(home), BROWSER="/system/bin/false")
    return env


def agy_config(env: dict, token: str) -> Path:
    path = Path(env["HOME"]) / ".gemini/config/mcp_config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(
            {
                "mcpServers": {
                    "jarvis-android": {
                        "serverUrl": MCP,
                        "headers": {"Authorization": "Bearer " + token},
                    }
                }
            },
            f,
        )
    Path(f.name).replace(path)
    return path


async def login_state(kind: str) -> str:
    if kind not in ("codex", "agy") or not shutil.which(kind):
        return "missing"
    try:
        proc = await asyncio.create_subprocess_exec(
            kind,
            "login",
            "status" if kind == "codex" else "--status",
            env=cli_env(kind),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return "error"
    try:
        code = await asyncio.wait_for(proc.wait(), 6)
        return {0: "ready", 1: "login"}.get(code, "error")
    except TimeoutError:
        return "error"
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def google_authorization(line: str) -> str:
    for url in re.findall(r"https://accounts\.google\.com/[^\s\x1b]+", line):
        parsed = urlsplit(url)
        q = parse_qs(parsed.query)
        if (
            parsed.path not in ("/o/oauth2/auth", "/o/oauth2/v2/auth")
            or q.get("response_type") != ["code"]
            or not q.get("state")
            or not q.get("code_challenge")
            or q.get("code_challenge_method") != ["S256"]
            or len(q.get("redirect_uri", [])) != 1
            or parsed.fragment
            or set(q) & {"code", "access_token", "id_token", "client_secret", "refresh_token"}
        ):
            continue
        redirect = urlsplit(q["redirect_uri"][0])
        if redirect.scheme == "http" and redirect.hostname in ("localhost", "127.0.0.1"):
            return url
    return ""


class GoogleLogin:
    """One official CLI OAuth flow at a time; only the public PKCE start URL leaves the CLI."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.task = None
        self.url = ""

    async def start(self):
        async with self.lock:
            if self.task and not self.task.done():
                return self.url
            if await login_state("agy") != "login":
                return ""
            proc = await asyncio.create_subprocess_exec(
                "agy",
                "login",
                env=cli_env("agy"),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            try:
                self.url = await asyncio.wait_for(self._read(proc), 10)
            except (TimeoutError, ValueError):
                self.url = ""
            finally:
                if not self.url:
                    if proc.returncode is None:
                        proc.kill()
                    await proc.wait()
            if self.url:
                self.task = asyncio.create_task(self._finish(proc))
            return self.url

    async def _read(self, proc):
        async for line in proc.stdout:
            url = google_authorization(line.decode(errors="replace"))
            if url:
                return url
        return ""

    async def _finish(self, proc):
        try:
            await asyncio.wait_for(proc.communicate(), 180)
        except TimeoutError:
            pass
        finally:
            self.url = ""
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
