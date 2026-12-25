#!/usr/bin/env bash
# Launch the lightweight JARVIS on-device Root REST daemon directly on a rooted Android phone
# (e.g., via Termux + Magisk su) bound strictly to the phone's Tailscale IP.
# Eliminates wireless ADB port 5555 for long-term stealth and stability.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

PORT="${JARVIS_DAEMON_PORT:-9009}"

# Detect phone Tailscale IPv4 address (100.x.y.z) if JARVIS_DAEMON_HOST is not explicitly provided
HOST="${JARVIS_DAEMON_HOST:-}"
if [[ -z "$HOST" ]]; then
  if command -v ip >/dev/null 2>&1; then
    HOST="$(ip -4 addr show 2>/dev/null | awk '/inet 100\./ {sub(/\/.*/, "", $2); print $2; exit}' || true)"
  fi
fi
if [[ -z "$HOST" ]]; then
  echo "[!] Could not auto-detect phone Tailscale IP (100.x.y.z)."
  echo "    Pass it explicitly: JARVIS_DAEMON_HOST=100.x.y.z bash deploy/start_on_device_daemon.sh"
  exit 1
fi

TOKEN_FILE="${PROJECT_DIR}/.daemon_token"
TOKEN="${JARVIS_DAEMON_TOKEN:-}"
if [[ -z "$TOKEN" ]]; then
  if [[ -f "$TOKEN_FILE" ]]; then
    TOKEN="$(cat "$TOKEN_FILE")"
  else
    TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
    printf '%s' "$TOKEN" > "$TOKEN_FILE"
    chmod 600 "$TOKEN_FILE"
    echo "[+] Generated persistent strong token at ${TOKEN_FILE} (chmod 600)."
  fi
fi

PYTHON_BIN="${PROJECT_DIR}/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

cat <<EOF
====================================================================
JARVIS On-Device Daemon Starting (NO ADB port 5555 required)
  Bind : http://${HOST}:${PORT}
  Auth : Bearer token enabled

Configure your VPS / PC .env with:
  JARVIS_DRIVER=daemon
  JARVIS_DAEMON_BASE_URL=http://${HOST}:${PORT}
  JARVIS_DAEMON_TOKEN=${TOKEN}
====================================================================
EOF

exec "$PYTHON_BIN" -m jarvis.cli daemon \
  --host "$HOST" \
  --port "$PORT" \
  --token "$TOKEN" \
  --driver local
