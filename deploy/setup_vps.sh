#!/usr/bin/env bash
# Idempotent Ubuntu/Debian VPS bootstrap script for JARVIS
# Supports multi-backend model selection: OpenRouter (arbitrary models), Codex CLI, Gemini Direct, and Antigravity CLI (`agy`).
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"
export PATH="$HOME/.local/bin:$PATH"

echo "=== [1/6] Installing system packages (adb, python3-venv, git, curl) ==="
sudo apt-get update -y
sudo apt-get install -y android-tools-adb python3-venv python3-pip git curl

echo "=== [2/6] Checking Tailscale ==="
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

echo "=== [3/6] Setting up Python virtual environment ==="
if [[ ! -d ".venv" ]]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .

echo "=== [4/6] Configuring .env (bound strictly to Tailscale IP) ==="
BRAIN_BACKEND="openai"
CODEX_BIN="$(command -v codex 2>/dev/null || echo "/usr/bin/codex")"
if [[ ! -f ".env" ]]; then
  TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(16))')"

  read -r -p "Choose default brain backend [openai/codex/gemini/agy] (default: openai): " BRAIN_INPUT
  BRAIN_BACKEND="${BRAIN_INPUT:-openai}"
  read -r -p "Enter your Android phone's Tailscale IP (e.g. 100.64.0.10): " PHONE_TS_IP

  OR_KEY=""
  GEMINI_KEY=""
  if [[ "$BRAIN_BACKEND" == "openai" ]]; then
    read -r -s -p "Enter OpenRouter API Key (leave blank to fill later): " OR_KEY
    echo ""
  elif [[ "$BRAIN_BACKEND" == "gemini" ]]; then
    read -r -s -p "Enter Gemini API Key (leave blank to fill later): " GEMINI_KEY
    echo ""
  fi

  cat > .env <<EOF
JARVIS_DRIVER=adb
JARVIS_ADB_PATH=adb
JARVIS_ADB_SERIAL=${PHONE_TS_IP}:5555
JARVIS_USE_ROOT=true
JARVIS_PREFER_SILENT_CAPTURE=true
JARVIS_SCREEN_MAX_DIM=1280
JARVIS_SCREEN_QUALITY=80
JARVIS_FRAME_STREAM_MODE=off

JARVIS_MCP_TRANSPORT=streamable-http
JARVIS_MCP_HOST=${TS_IP}
JARVIS_MCP_PORT=8765
JARVIS_MCP_AUTH_TOKEN=${TOKEN}

JARVIS_HUB_ENABLED=true
JARVIS_HUB_HOST=${TS_IP}
JARVIS_HUB_PORT=8765

JARVIS_BRAIN_BACKEND=${BRAIN_BACKEND}
JARVIS_MODELS_CONFIG_PATH=config/models.yaml
JARVIS_ACTIVE_MODEL_ID=
JARVIS_OPENROUTER_API_KEY=${OR_KEY}
JARVIS_VLM_BASE_URL=https://openrouter.ai/api/v1
JARVIS_VLM_API_KEY=${OR_KEY}
JARVIS_VLM_MODEL=openai/gpt-4o-mini
JARVIS_VLM_TIMEOUT_SECONDS=60
JARVIS_GEMINI_API_KEY=${GEMINI_KEY}
JARVIS_GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1
JARVIS_CODEX_COMMAND=${CODEX_BIN}
JARVIS_CODEX_TIMEOUT_SECONDS=180
JARVIS_AGY_COMMAND=${HOME}/.local/bin/agy
JARVIS_AGY_TIMEOUT_SECONDS=180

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
  echo "[*] .env already exists; reading existing settings."
  BRAIN_BACKEND="$(grep -E '^JARVIS_BRAIN_BACKEND=' .env | cut -d= -f2- || echo "openai")"
fi

AUTH_TOKEN="$(grep -E '^JARVIS_MCP_AUTH_TOKEN=' .env | cut -d= -f2-)"
PHONE_SERIAL="$(grep -E '^JARVIS_ADB_SERIAL=' .env | cut -d= -f2-)"

echo "=== [5/6] Wiring MCP configs for Codex CLI & Antigravity CLI ==="
# Wire Codex CLI MCP config if codex is installed
if command -v codex >/dev/null 2>&1; then
  codex mcp list 2>/dev/null | grep -q "jarvis-android" || codex mcp add jarvis-android \
    --url "http://${TS_IP}:8765/mcp" \
    --bearer-token-env-var JARVIS_MCP_AUTH_TOKEN || true
  .venv/bin/python - <<'PYEOF'
import pathlib
p = pathlib.Path.home() / ".codex" / "config.toml"
if p.is_file():
    text = p.read_text(encoding="utf-8")
    header = "[mcp_servers.jarvis-android]"
    if header in text and "default_tools_approval_mode" not in text:
        text = text.replace(header, header + '\ndefault_tools_approval_mode = "approve"\nrequired = true', 1)
        p.write_text(text, encoding="utf-8")
        print(f"[+] Updated {p} -> jarvis-android default_tools_approval_mode='approve'")
PYEOF
fi

# Always wire Antigravity CLI MCP config when agy is selected or already installed
if [[ "$BRAIN_BACKEND" == "agy" ]] && ! command -v agy >/dev/null 2>&1; then
  echo "[*] Installing Google Antigravity CLI (agy)..."
  curl -fsSL https://antigravity.google/cli/install.sh | bash
fi

if [[ "$BRAIN_BACKEND" == "agy" ]] || command -v agy >/dev/null 2>&1; then
  mkdir -p "$HOME/.gemini/config"
  MCP_CFG="$HOME/.gemini/config/mcp_config.json"
  .venv/bin/python - "$MCP_CFG" "http://${TS_IP}:8765/mcp" "$AUTH_TOKEN" <<'PYEOF'
import json, pathlib, sys
cfg_path = pathlib.Path(sys.argv[1])
url, token = sys.argv[2], sys.argv[3]
data = {}
if cfg_path.exists() and cfg_path.read_text(encoding="utf-8").strip():
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
servers = data.setdefault("mcpServers", {})
servers["jarvis-android"] = {
    "serverUrl": url,
    "headers": {"Authorization": f"Bearer {token}"},
}
cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"[+] Updated {cfg_path} -> jarvis-android ({url})")
PYEOF
  chmod 600 "$MCP_CFG"

  mkdir -p "$HOME/.gemini/antigravity-cli"
  AGY_SETTINGS="$HOME/.gemini/antigravity-cli/settings.json"
  .venv/bin/python - "$AGY_SETTINGS" <<'PYEOF'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
data = {}
if p.exists() and p.read_text(encoding="utf-8").strip():
    data = json.loads(p.read_text(encoding="utf-8"))
perms = data.setdefault("permissions", {})
allow = perms.setdefault("allow", [])
if "mcp(jarvis-android/*)" not in allow:
    allow.append("mcp(jarvis-android/*)")
p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"[+] Updated {p} -> allow mcp(jarvis-android/*)")
PYEOF
fi

echo "=== [6/6] Installing systemd service unit ==="
CURRENT_USER="$(id -un)"
sed \
  -e "s|__USER__|${CURRENT_USER}|g" \
  -e "s|__HOME__|${HOME}|g" \
  -e "s|__WORKDIR__|${PROJECT_DIR}|g" \
  deploy/jarvis.service | sudo tee /etc/systemd/system/jarvis.service >/dev/null

sudo systemctl daemon-reload
echo "[+] Installed /etc/systemd/system/jarvis.service"

cat <<EOF

====================================================================
VPS Bootstrap Complete! Next steps:

1) Verify configured models & sign in to CLI backends as needed:
   ${PROJECT_DIR}/.venv/bin/jarvis models
   # Codex CLI (requires Node 20+): codex login --device-auth
   # Antigravity CLI (supported regions): agy login --no-browser

2) Authorize ADB over Tailscale (tap "Always allow" on your phone):
   adb connect ${PHONE_SERIAL}
   ${PROJECT_DIR}/.venv/bin/jarvis doctor

3) Start and enable the JARVIS background service:
   sudo systemctl enable --now jarvis
   sudo systemctl status jarvis --no-pager

4) Optional Tailscale HTTPS (unlocks browser mic in PWA):
   sudo tailscale serve --bg http://${TS_IP}:8765
   tailscale serve status

Phone URL (paste into JARVIS Overlay APK or Chrome PWA):
   http://${TS_IP}:8765/?token=${AUTH_TOKEN}
====================================================================
EOF
