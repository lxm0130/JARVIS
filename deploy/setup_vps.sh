#!/usr/bin/env bash
# Idempotent Ubuntu/Debian VPS bootstrap script for JARVIS (Tailscale + ADB + Mobile PWA Hub)
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "=== [1/5] Installing system packages (adb, python3-venv, git, curl) ==="
sudo apt-get update -y
sudo apt-get install -y android-tools-adb python3-venv python3-pip git curl

echo "=== [2/5] Checking Tailscale ==="
if ! command -v tailscale >/dev/null 2>&1; then
  echo "[*] Installing Tailscale..."
  curl -fsSL https://tailscale.com/install.sh | sh
fi

TS_IP="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
if [[ -z "$TS_IP" ]]; then
  echo "[!] Tailscale is not logged in yet. Run: sudo tailscale up"
  echo "    Then re-run this script: bash deploy/setup_vps.sh"
  exit 1
fi
echo "[+] Detected VPS Tailscale IP: $TS_IP"

echo "=== [3/5] Setting up Python virtual environment ==="
if [[ ! -d ".venv" ]]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .

echo "=== [4/5] Configuring .env (bound strictly to Tailscale IP) ==="
if [[ ! -f ".env" ]]; then
  cp .env.example .env
  TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(16))')"

  read -r -p "Enter your Android phone's Tailscale IP (e.g. 100.64.0.10): " PHONE_TS_IP
  read -r -p "Enter VLM Base URL [https://openrouter.ai/api/v1]: " VLM_URL
  VLM_URL="${VLM_URL:-https://openrouter.ai/api/v1}"
  read -r -p "Enter VLM Model [google/gemini-2.5-flash]: " VLM_MODEL
  VLM_MODEL="${VLM_MODEL:-google/gemini-2.5-flash}"
  read -r -s -p "Enter VLM API Key (leave blank to configure later): " VLM_KEY
  echo ""

  cat > .env <<EOF
JARVIS_DRIVER=adb
JARVIS_ADB_PATH=adb
JARVIS_ADB_SERIAL=${PHONE_TS_IP}:5555
JARVIS_USE_ROOT=true
JARVIS_PREFER_SILENT_CAPTURE=true
JARVIS_SCREEN_MAX_DIM=1280
JARVIS_SCREEN_QUALITY=80

JARVIS_MCP_TRANSPORT=streamable-http
JARVIS_MCP_HOST=${TS_IP}
JARVIS_MCP_PORT=8765
JARVIS_MCP_AUTH_TOKEN=${TOKEN}

JARVIS_HUB_ENABLED=true
JARVIS_HUB_HOST=${TS_IP}
JARVIS_HUB_PORT=8765

JARVIS_VLM_BASE_URL=${VLM_URL}
JARVIS_VLM_API_KEY=${VLM_KEY}
JARVIS_VLM_MODEL=${VLM_MODEL}
JARVIS_VLM_TIMEOUT_SECONDS=60

JARVIS_SAFETY_POLICY_PATH=config/safety_policy.yaml
JARVIS_MAX_STEPS=25
JARVIS_STUCK_THRESHOLD=3
JARVIS_MIN_DHASH_DIFF=3
JARVIS_POST_ACTION_WAIT_MS=900
JARVIS_ENABLE_FAST_PATH=true
EOF
  chmod 600 .env
  echo "[+] Generated .env (chmod 600) with strong random token."
else
  echo "[*] .env already exists; keeping existing configuration."
fi

echo "=== [5/5] Installing systemd service unit ==="
CURRENT_USER="$(id -un)"
sed \
  -e "s|__USER__|${CURRENT_USER}|g" \
  -e "s|__WORKDIR__|${PROJECT_DIR}|g" \
  deploy/jarvis.service | sudo tee /etc/systemd/system/jarvis.service >/dev/null

sudo systemctl daemon-reload
echo "[+] Installed /etc/systemd/system/jarvis.service"

AUTH_TOKEN="$(grep -E '^JARVIS_MCP_AUTH_TOKEN=' .env | cut -d= -f2-)"
PHONE_SERIAL="$(grep -E '^JARVIS_ADB_SERIAL=' .env | cut -d= -f2-)"

cat <<EOF

====================================================================
VPS Bootstrap Complete! Next 3 steps:

1) Authorize ADB over Tailscale (tap "Always allow" on your phone):
   adb connect ${PHONE_SERIAL}
   ${PROJECT_DIR}/.venv/bin/jarvis doctor

2) Start and enable the JARVIS background service:
   sudo systemctl enable --now jarvis
   sudo systemctl status jarvis --no-pager

3) Enable Tailscale HTTPS (unlocks native browser mic button on phone):
   sudo tailscale serve --bg http://${TS_IP}:8765
   tailscale serve status

Direct Tailscale HTTP URL (if not using tailscale serve):
   http://${TS_IP}:8765/?token=${AUTH_TOKEN}
====================================================================
EOF
