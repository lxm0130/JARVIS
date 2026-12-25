# JARVIS VPS 远程部署与多模型配置指南（Tailscale 加密内网）

本指南帮助你在 Ubuntu / Debian VPS 上部署 **JARVIS**，并在同一台服务器上同时支持 **OpenRouter（任意模型自选）**、**OpenAI Codex CLI**、**Gemini 直连** 与 **Google Antigravity CLI（`agy`，保留路径随时可迁至支持地区服务器）**，配合手机端 **原生悬浮框 APK** 或 **PWA** 实时切换模型与远程控屏。

```text
[手机原生悬浮框 APK / PWA] ──(Tailscale 内网)──▶ [VPS: JARVIS Hub + MCP (:8765)]
                                                        │ 按手机选中模型动态路由
                         ┌──────────────────────────────┼──────────────────────────────┐
                         ▼                              ▼                              ▼
               [OpenRouter 任意视觉模型]       [Codex CLI (codex exec)]     [Gemini 直连 / agy CLI]
                         └──────────────────────────────┬──────────────────────────────┘
                                                        │ 调用 jarvis-android 11 个原子 MCP 工具
                                                        ▼
                                       [手机 Root ADB (:5555) 或 On-Device Daemon (:9009)]
```

---

## 1. 基础环境：Tailscale + 仓库拉取
1. 手机与 VPS 均加入同一个 **Tailscale** 网络，记下手机的 `100.x.y.z` 内网 IP。
2. 在 VPS 上克隆仓库或拉取最新代码：
   ```bash
   # 首次部署
   git clone https://github.com/lxm0130/JARVIS.git
   cd JARVIS
   bash deploy/setup_vps.sh

   # 已有部署升级到最新版
   cd /root/JARVIS/JARVIS
   git pull origin main
   .venv/bin/pip install -e .
   ```

---

## 2. 配置 OpenAI Codex CLI（推荐在 VPS 上与 OpenRouter 共存）

### 2.1 安装系统级 Node.js 22 LTS（避免 Ubuntu 默认 Node 12 报错）
`@openai/codex` 需要 Node.js 20+（不要用 `nvm`，确保 `systemd` 能直接找到二进制）：
```bash
# 若系统有旧版 apt Node 12 头文件冲突，先清理旧包
sudo apt-get remove -y libnode-dev libnode72 nodejs-doc || true
sudo apt-get autoremove -y

curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt-get install -y nodejs

# 清理可能残留的旧 /usr/local/bin/codex，带可选原生依赖重装
rm -rf /usr/local/bin/codex /usr/local/lib/node_modules/@openai/codex
npm install -g @openai/codex@latest --include=optional
hash -r
which codex && codex --version
```

### 2.2 无头登录 Codex
```bash
# 方式 A：ChatGPT 订阅账号（无浏览器设备码）
codex login --device-auth

# 方式 B：OpenAI API Key
printf '%s' 'sk-你的OpenAI_Key' | codex login --with-api-key

# 检查登录状态
codex login status
```

### 2.3 注册本地 `jarvis-android` MCP 并开启无头工具自动放行（关键！）
```bash
TS_IP="$(tailscale ip -4 | head -n 1)"
codex mcp add jarvis-android \
  --url "http://${TS_IP}:8765/mcp" \
  --bearer-token-env-var JARVIS_MCP_AUTH_TOKEN
```
> **关键一步**：`codex exec` 在非交互模式下默认阻止需要确认的 MCP 写入工具（否则会回复「无法获取手机操作授权」）。务必在 `~/.codex/config.toml` 的 `[mcp_servers.jarvis-android]` 下添加 `default_tools_approval_mode = "approve"` 与 `required = true`：

```bash
python3 - <<'PY'
from pathlib import Path
p = Path.home() / ".codex" / "config.toml"
text = p.read_text(encoding="utf-8")
header = "[mcp_servers.jarvis-android]"
assert header in text, "请先运行 codex mcp add jarvis-android ..."
if "default_tools_approval_mode" not in text:
    text = text.replace(header, header + '\ndefault_tools_approval_mode = "approve"\nrequired = true', 1)
    p.write_text(text, encoding="utf-8")
print(p.read_text(encoding="utf-8"))
PY
```
> **安全边界说明**：`default_tools_approval_mode = "approve"` 仅免除 Codex 本地终端确认；Codex 本身仍在 `--sandbox read-only` 沙箱中运行，且高危手机动作（支付/转账/删除/权限弹窗/外发消息）仍由 JARVIS 执行层 `SafetyGuard` 硬拦截并在手机弹窗确认。

---

## 3. 配置 `/root/JARVIS/JARVIS/.env`（多后端共存，保留 `agy` 路径）
编辑 `.env`（`chmod 600 .env`，绝不提交到 Git）：

```env
# === Execution Driver ===
JARVIS_DRIVER=adb
JARVIS_ADB_PATH=adb
JARVIS_ADB_SERIAL=<手机Tailscale_IP>:5555
JARVIS_USE_ROOT=true
JARVIS_PREFER_SILENT_CAPTURE=true
JARVIS_SCREEN_MAX_DIM=1280
JARVIS_SCREEN_QUALITY=80
# 可选：开启 L2 低延迟连续帧流（需 VPS 安装 ffmpeg：sudo apt install -y ffmpeg）
JARVIS_FRAME_STREAM_MODE=off

# === MCP & Hub（严格绑定 VPS Tailscale IP + 强随机 Token）===
JARVIS_MCP_TRANSPORT=streamable-http
JARVIS_MCP_HOST=<VPS_Tailscale_IP>
JARVIS_MCP_PORT=8765
JARVIS_MCP_AUTH_TOKEN=<强随机Token>
JARVIS_HUB_ENABLED=true
JARVIS_HUB_HOST=<VPS_Tailscale_IP>
JARVIS_HUB_PORT=8765

# === Brain Layer（多模型共存，手机端随时一键切换）===
JARVIS_BRAIN_BACKEND=codex
JARVIS_MODELS_CONFIG_PATH=config/models.yaml
# 启动默认模型（预设 ID 如 codex-default / openrouter-gpt4o-mini，或任意 openrouter:<slug>）
JARVIS_ACTIVE_MODEL_ID=codex-default

# 1) OpenRouter：只需填这一个 Key，手机端可手动输入任意模型 ID 或在线搜视觉模型库
JARVIS_OPENROUTER_API_KEY=sk-or-v1-你的OpenRouterKey
JARVIS_VLM_BASE_URL=https://openrouter.ai/api/v1
JARVIS_VLM_API_KEY=sk-or-v1-你的OpenRouterKey
JARVIS_VLM_MODEL=openai/gpt-4o-mini
JARVIS_VLM_TIMEOUT_SECONDS=60

# 2) Codex CLI（填入 `which codex` 打印的绝对路径，如 /usr/bin/codex）
JARVIS_CODEX_COMMAND=/usr/bin/codex
JARVIS_CODEX_TIMEOUT_SECONDS=180

# 3) Gemini 直连（Interactions API v1，支持地区填入即可启用）
JARVIS_GEMINI_API_KEY=
JARVIS_GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1

# 4) 保留 Antigravity CLI 路径（不删配置，未来迁移到支持地区服务器可直接使用）
JARVIS_AGY_COMMAND=/root/.local/bin/agy
JARVIS_AGY_TIMEOUT_SECONDS=180

# 可选：手机端无 Google 语音识别时的服务端语音转写（/api/voice）
JARVIS_STT_BASE_URL=https://api.openai.com/v1
JARVIS_STT_API_KEY=
JARVIS_STT_MODEL=whisper-1
JARVIS_STT_LANGUAGE=zh
```

---

## 4. 启动服务与全链路自检
```bash
cd /root/JARVIS/JARVIS

# 1) 检查所有模型后端的就绪状态（OpenRouter / Codex 应显示 READY）
.venv/bin/jarvis models

# 2) 连接手机 Tailscale ADB 并健康检查（确认 SELinux Enforcing + Root uid=0）
adb connect <手机Tailscale_IP>:5555
.venv/bin/jarvis doctor

# 3) 启动 / 重启 systemd 常驻服务
sudo systemctl enable --now jarvis
sudo systemctl restart jarvis
sudo systemctl status jarvis --no-pager

# 4) 验证 OpenRouter 视觉模型目录搜索接口
set -a && source .env && set +a
curl -sS -H "Authorization: Bearer ${JARVIS_MCP_AUTH_TOKEN}" \
  "http://${JARVIS_MCP_HOST}:8765/api/openrouter/models?q=qwen&vision_only=true&limit=5"
echo ""
```

手机端连接方式（二选一）：
- **推荐：原生开源悬浮框 APK**（[android-overlay/README.md](../android-overlay/README.md)）：粘贴 `http://<VPS_TS_IP>:8765/?token=<TOKEN>`（地址栏或令牌栏均自动拆分）→ 点「测试连接」→「启动悬浮交互框」→ 点顶部 **「🤖 模型 ▾」** 即可切换 Codex / OpenRouter 预设，或在顶部输入栏输入任意 OpenRouter 模型 ID（点「使用」或「搜库」）。
- **免安装 PWA**：浏览器打开 `http://<VPS_TS_IP>:8765/?token=<TOKEN>`（或配置 `sudo tailscale serve --bg http://<VPS_TS_IP>:8765` 开启 HTTPS），顶部支持模型下拉与「自选 OR」弹窗。

---

## 5. 保留 `agy` 路径与未来迁移到支持地区服务器
- 在不支持的 VPS 地区，不要删除 `.env` 里的 `JARVIS_AGY_COMMAND` 或 `~/.gemini/` 配置，平时直接用 Codex / OpenRouter 即可。
- 以后迁移到 **Google 官方支持该 API 区域的服务器** 时：
  1. 克隆仓库并运行 `bash deploy/setup_vps.sh`（自动写入 `~/.gemini/config/mcp_config.json` 与 `mcp(jarvis-android/*)` 权限）；
  2. 执行 `agy login --no-browser` 并确认 `agy login --status`（注意 `systemd` 后台运行需具备可用的 Secret Service / 官方支持的无头认证）；
  3. 手机悬浮框模型列表中 `Antigravity CLI (agy)` 会自动变为可用并支持一键切换。

---

## 6. 进阶：消除无线 ADB 5555 端口（On-Device Daemon）
若希望彻底关闭手机无线 ADB `5555` 端口，可在手机 Termux 中运行：
```bash
pkg install -y python python-pillow
# 克隆仓库并安装依赖后执行：
bash deploy/start_on_device_daemon.sh
```
然后在 VPS `.env` 中切换为：
```env
JARVIS_DRIVER=daemon
JARVIS_DAEMON_BASE_URL=http://<手机Tailscale_IP>:9009
JARVIS_DAEMON_TOKEN=<手机端生成的强随机Token>
```

---

## 7. 常见排查速查表
| 现象 | 原因 | 解决方法 |
| --- | --- | --- |
| `codex` 报 `SyntaxError: Unexpected reserved word` | VPS Node.js 低于 20（Ubuntu 默认 Node 12） | 按第 2.1 节卸旧包并装 NodeSource Node 22 |
| `dpkg` 报错 `trying to overwrite common.gypi` | 旧 `libnode-dev` 与 Node 22 冲突 | `sudo apt-get remove -y libnode-dev libnode72 nodejs-doc` 后重装 `nodejs` |
| `Missing optional dependency @openai/codex-linux-x64` | 旧 `/usr/local/bin/codex` 遮挡或缺少平台可选包 | `rm -rf /usr/local/bin/codex /usr/local/lib/node_modules/@openai/codex` 后 `npm install -g @openai/codex@latest --include=optional` |
| Codex 回复「当前无法获取手机操作授权」 | `codex exec` 非交互模式默认拦截需确认的 MCP 写工具 | 按第 2.3 节在 `~/.codex/config.toml` 给 `jarvis-android` 加 `default_tools_approval_mode = "approve"` 和 `required = true` |
| `agy` 报 `FAILED_PRECONDITION: User location is not supported` | 当前 VPS 出口 IP 被 Google 判为不支持地区 | 切换为 Codex / OpenRouter，或将 `agy` 部署至受支持地区服务器 |
| 查看实时日志 | — | `journalctl -u jarvis -f` |
| 核对监听仅在 Tailscale 内网 | — | `ss -tlnp \| grep 8765` |
