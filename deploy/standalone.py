"""Private, loopback-only Termux service pair. No PID-based signalling."""

import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".local/state/jarvis"
STOP = STATE / "stop"
ENV = STATE / ".env"
HOST = "127.0.0.1"
SERVICES = (
    (9009, "/v1/health", "JARVIS_DAEMON_TOKEN"),
    (8765, "/api/snapshot", "JARVIS_MCP_AUTH_TOKEN"),
)


def init():
    if not ENV.exists():
        with ENV.open("x", encoding="utf8") as out:
            for _, _, key in SERVICES:
                print(f"{key}={secrets.token_hex(32)}", file=out)
            print(
                "JARVIS_ACTIVE_MODEL_ID=openrouter-gpt4o-mini\nJARVIS_OPENROUTER_API_KEY=", file=out
            )
    print(f"Config: {ENV} (existing settings preserved)")


def environment():
    env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_")}
    cfg = dotenv_values(ENV, interpolate=False)
    tokens = [cfg.get(key) or "" for _, _, key in SERVICES]
    if len(set(tokens)) != 2 or min(map(len, tokens)) < 32:
        raise SystemExit("Configure two distinct tokens (32+ characters) in the phone .env")
    env.update({k: v for k, v in cfg.items() if k.startswith("JARVIS_") and v})
    env["PATH"] = str(STATE / "bin") + os.pathsep + env["PATH"]
    env.update(
        JARVIS_DAEMON_BASE_URL=f"http://{HOST}:9009",
        JARVIS_HUB_ENABLED="true",
        JARVIS_PHONE_KEYS="true",
        JARVIS_MODELS_CONFIG_PATH=str(ROOT / "config/models.yaml"),
        JARVIS_SAFETY_POLICY_PATH=str(ROOT / "config/safety_policy.yaml"),
        NO_PROXY="localhost,127.0.0.1",
        no_proxy="localhost,127.0.0.1",
    )
    return env


def probe(env, index, path=None):
    port, route, key = SERVICES[index]
    try:
        with httpx.Client(trust_env=False, timeout=5 if path else 1) as client:
            result = client.get(
                f"http://{HOST}:{port}{path or route}",
                headers={"Authorization": "Bearer " + env[key]},
            )
            if result.status_code != 200 or not isinstance(result.json(), dict):
                return False
            if path == "/v1/foreground":
                return result.json().get("package") not in (None, "", "unknown")
            return True
    except (httpx.HTTPError, ValueError):
        return False


def lock():
    handle = (STATE / "owner.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        handle.close()
        return None
    return handle


def running():
    handle = lock()
    if handle is None:
        return True
    handle.close()
    return False


def supervise(env, driver):
    owner = lock()
    if owner is None:
        return
    children = []
    signal.signal(signal.SIGTERM, lambda *_: STOP.touch())
    try:
        for i, args in enumerate(
            (
                ["daemon", "--driver", driver],
                ["serve", "--driver", "daemon", "--transport", "streamable-http", "--with-agent"],
            )
        ):
            cmd = [
                sys.executable,
                "-m",
                "jarvis.cli",
                *args,
                "--host",
                HOST,
                "--port",
                str(SERVICES[i][0]),
            ]
            children.append(subprocess.Popen(cmd, env=env))
            for _ in range(150):
                if STOP.exists() or any(p.poll() is not None for p in children):
                    return
                if probe(env, i):
                    break
                time.sleep(0.2)
            else:
                return
        while not STOP.exists() and all(p.poll() is None for p in children):
            time.sleep(0.25)
    finally:
        for p in reversed(children):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
        owner.close()


def main(action):
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    os.chdir(STATE)
    if action == "init":
        return init()
    if action in ("stop", "restart"):
        STOP.touch()
        for _ in range(80):
            if not running():
                break
            time.sleep(0.2)
        else:
            raise SystemExit("Stop timed out")
        print("Stopped")
        if action == "stop":
            return
    env = environment()
    if action in ("_local", "_mock"):
        return supervise(env, action[1:])
    if action in ("start", "restart", "test-start") and not running():
        # Never send a readiness token to an existing listener.
        for port, _, _ in SERVICES:
            with socket.socket() as sock:
                if os.name != "nt":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind((HOST, port))
                except OSError as exc:
                    raise SystemExit(f"Cannot bind {HOST}:{port}: {exc}") from exc
        STOP.unlink(missing_ok=True)
        mode = "_mock" if action == "test-start" else "_local"
        # CLI startup output can contain credentials. Never persist it.
        child = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), mode],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(300):
            if child.poll() is not None:
                raise SystemExit("Startup failed: check dependencies, config and port conflicts")
            if running() and probe(env, 0) and probe(env, 1):
                break
            time.sleep(0.2)
        else:
            STOP.touch()
            raise SystemExit("Startup timed out")
    if not running() or not all(probe(env, i) for i in range(2)):
        raise SystemExit("Stopped or unhealthy")
    print("Daemon + Hub ready (127.0.0.1:9009 / 8765)")
    if action == "check":
        if not probe(env, 0, "/v1/foreground"):
            raise SystemExit("Foreground probe failed; check Root authorization")
        print("Foreground endpoint OK")


if __name__ == "__main__":
    main(sys.argv[1])
