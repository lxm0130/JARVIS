# JARVIS VPS 远程部署指南（使用 Antigravity CLI `agy` 作为大脑 + Tailscale 加密内网）

本指南帮助你在 Ubuntu / Debian VPS 上部署 **JARVIS + Google Antigravity CLI (`agy`)**：
- **无需购买外部 OpenRouter / OpenAI API Key**，直接在 VPS 上登录你的 Antigravity 账号即可使用反重力额度；
- 手机打开 PWA 交互框发指令后，VPS 上的 JARVIS Hub 自动拉起 `agy -p` 通过本地 MCP 控屏，并把结果实时推回手机；
- 简单动作（回到桌面 / 返回 / 向下滑 / 打开指定包名）仍走本地 **Fast-Path**，毫秒级直达且不消耗额度。

```text
[手机 Chrome PWA] ──(Tailscale HTTPS)──▶ [VPS: JARVIS Hub + MCP (8765)]
                                                  │ 自动触发
                                                  ▼
                                        [VPS: Antigravity CLI (`agy -p`)]
                                                  │ 调用 jarvis-android MCP
                                                  ▼
[手机 Root / ADB] ◀──(Tailscale 100.x:5555)───────┘
```

---

## 1. 手机与 VPS 加入同一个 Tailscale 网络
1. 手机安装并开启 **Tailscale**，记下手机的 `100.x.y.z` 内网 IP。
2. SSH 登录 VPS，安装并登录 Tailscale：
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```

---

## 2. 拉取公开仓库并一键初始化
```bash
git clone https://github.com/lxm0130/JARVIS.git
cd JARVIS
bash deploy/setup_vps.sh
```
运行脚本时：
- 大脑后端直接回车选择默认 **`agy`**；
- 输入手机的 Tailscale IP（如 `100.64.0.10`）；
- 脚本会自动完成：
  1. 安装 `adb`、`python3-venv` 与 **Antigravity CLI (`agy`)**；
  2. 生成权限为 `600` 的 `.env`（仅绑定 VPS Tailscale IP + 强随机 Token）；
  3. 自动写入 `~/.gemini/config/mcp_config.json`，让 VPS 上的 `agy` 连接本机 `jarvis-android` MCP Server；
  4. 安装 `systemd` 常驻服务 `/etc/systemd/system/jarvis.service`。

---

## 3. 在无头 VPS 上登录 Antigravity 账号
```bash
export PATH="$HOME/.local/bin:$PATH"
agy login --no-browser
```
终端会打印一个 Google 授权链接：在你的电脑或手机浏览器中打开并登录你的 Antigravity 账号，把授权码贴回 VPS 终端即可完成登录。验证登录状态：
```bash
agy login --status
```

---

## 4. 完成 ADB 首次授权、启动常驻服务并开启 Tailscale HTTPS
```bash
# 1. 连接手机的 Tailscale IP（手机屏幕弹出 RSA 调试授权时勾选“一律允许”）
adb connect <手机Tailscale_IP>:5555
.venv/bin/jarvis doctor

# 2. 启动 JARVIS 常驻服务并设置开机自启
sudo systemctl enable --now jarvis
sudo systemctl status jarvis --no-pager

# 3. 开启 Tailscale 内网 HTTPS（解锁手机浏览器原生 🎤 语音识别）
sudo tailscale serve --bg http://$(tailscale ip -4 | head -n1):8765
tailscale serve status
```
最后在手机浏览器打开 `tailscale serve status` 输出的 `https://<你的vps>.ts.net/?token=<你的Token>`，添加到主屏幕并用小窗悬浮即可随时文字/语音操控手机！

---

## 5. 常用运维与安全自检命令
```bash
# 查看实时日志（包含 agy 执行与 MCP 调用状态）
journalctl -u jarvis -f

# 检查 8765 是否仅监听在 Tailscale 内网 IP（绝不暴露公网）
ss -tlnp | grep 8765

# 确认手机端 SELinux 仍保持 Enforcing
.venv/bin/jarvis doctor
```
