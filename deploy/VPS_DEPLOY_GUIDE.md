# JARVIS VPS 远程部署指南（Tailscale 内网加密 + systemd 常驻）

本指南帮助你在 Ubuntu / Debian VPS 上安全部署 JARVIS，实现出门在外也能通过手机 PWA 交互框远程驱动已 Root 安卓手机。

---

## 1. 本地推送代码到 GitHub
在你的 Windows 电脑 PowerShell（`d:\Project\JARVIS`）执行：
```powershell
.\tools\setup_github.ps1 -RepoName JARVIS
```
> `.env`、`captures/`、`logs/`、`.venv/` 均已被 `.gitignore` 排除，不会泄露任何密钥或截图。

---

## 2. 手机与 VPS 加入同一个 Tailscale 网络
1. 手机安装 **Tailscale** 并登录，记下手机的 `100.x.y.z` 内网 IP。
2. 登录 VPS（Ubuntu / Debian），安装并启动 Tailscale：
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```

---

## 3. 在 VPS 上拉取仓库并一键初始化
```bash
git clone https://github.com/<你的GitHub用户名>/JARVIS.git
cd JARVIS
bash deploy/setup_vps.sh
```
脚本会自动完成：
- 安装 `android-tools-adb`、`python3-venv`、`git`；
- 检测 VPS 的 Tailscale IP 并仅绑定到该内网接口（绝不暴露到公网 `0.0.0.0`）；
- 生成强随机 32 位 `JARVIS_MCP_AUTH_TOKEN` 并写入权限为 `600` 的 `.env`；
- 渲染并安装 `/etc/systemd/system/jarvis.service`。

---

## 4. 首次 ADB 授权、启动常驻服务与开启 HTTPS
```bash
# 1. 连接手机的 Tailscale IP（手机屏幕弹出 RSA 调试授权时勾选“一律允许”）
adb connect <手机Tailscale_IP>:5555
.venv/bin/jarvis doctor

# 2. 启动并设置开机自启
sudo systemctl enable --now jarvis
sudo systemctl status jarvis --no-pager

# 3. 实时查看运行日志
journalctl -u jarvis -f

# 4. 强烈推荐：用 Tailscale Serve 套上内网 HTTPS（解锁手机浏览器原生语音 🎤 按钮）
sudo tailscale serve --bg http://<VPS_Tailscale_IP>:8765
tailscale serve status
```
打开 `tailscale serve status` 输出的 `https://<vps名称>.ts.net/?token=<你的Token>`，添加到手机主屏幕并开启小窗模式即可随时文字/语音控制手机。

---

## 5. VPS 部署安全自检清单
- [ ] `ss -tlnp | grep 8765` 仅监听在 VPS 的 `100.x.y.z` Tailscale 网卡上，公网 IP 无法访问。
- [ ] `sudo ufw status` 未对公网放行 `8765` 或 `5555`。
- [ ] `.env` 权限为 `600`，且 `JARVIS_MCP_AUTH_TOKEN` 为独立随机强令牌。
- [ ] 手机端 `jarvis doctor` 显示 `SELinux Mode: Enforcing`。
