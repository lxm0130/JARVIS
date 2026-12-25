"""End-to-end standalone lifecycle using a disposable home and mock phone."""

import os
import socket
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values


def test_standalone_pair(tmp_path):
    script = Path(__file__).resolve().parents[1] / "deploy/standalone.py"
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path))
    config = tmp_path / ".local/state/jarvis/.env"

    def run(action, ok=True):
        result = subprocess.run(
            [sys.executable, str(script), action],
            env=env,
            capture_output=True,
            text=True,
            timeout=85,
        )
        assert (result.returncode == 0) == ok, result.stderr

    for port in (9009, 8765):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                pytest.skip("Local JARVIS ports occupied")
    run("init")
    original = config.read_bytes()
    run("init")
    assert config.read_bytes() == original
    config.write_text("JARVIS_DAEMON_TOKEN=short\n")
    run("test-start", False)
    config.write_bytes(original)
    cfg = dotenv_values(config)
    assert cfg["JARVIS_DAEMON_TOKEN"] != cfg["JARVIS_MCP_AUTH_TOKEN"]
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 8765))
        busy.listen()
        run("test-start", False)
        busy.settimeout(0.1)
        with pytest.raises(TimeoutError):
            busy.accept()
    try:
        run("test-start")
        run("test-start")
        run("status")
        run("check")
        with httpx.Client(trust_env=False) as client:
            for url in ("http://127.0.0.1:9009/v1/health", "http://127.0.0.1:8765/api/snapshot"):
                assert client.get(url).status_code in (401, 403)
    finally:
        run("stop")
    run("stop")
    run("status", False)
