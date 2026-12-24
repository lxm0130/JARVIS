# JARVIS 联调与部署指南（ADB / Root -> 单步验证 -> 视觉端到端 -> 安全清理）

本指南覆盖从无设备 Mock 验证、连接已 Root 安卓设备（USB 或远程 ADB）、单步截屏与坐标校准，到接通视觉大模型跑通完整任务的全部步骤。

---

## 0. 环境准备与 Mock 无设备自检

```powershell
# 1. 创建并激活虚拟环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. 安装项目与测试依赖
pip install -e ".[dev]"

# 3. 无设备运行全量单元测试（Mock / Dry-run 模式）
pytest -v
```

---

## 1. 连接已 Root 安卓设备（远程 ADB 或 USB）

### 方式 A：远程 ADB（局域网 / Tailscale）
```powershell
adb connect 192.168.1.157:5555
adb devices -l
```
若首次连接显示 `unauthorized`，请在手机屏幕勾选“一律允许”并点击 **允许调试**，随后再运行健康检查：

```powershell
python tools/adb_check.py --connect 192.168.1.157:5555
# 或使用统一 CLI（自动读取 .env 中的 JARVIS_ADB_SERIAL）
jarvis doctor
```

预期输出中应包含：
- `Root (su): OK (uid=0)`
- `SELinux: Enforcing`（本框架**不会**降低 SELinux 或篡改全局调试属性）
- 准确的 `Physical Resolution` 与 `Rotation`

### 方式 B：USB 插线调试
插线后在 `.env` 中清空或修改 `JARVIS_ADB_SERIAL=<USB序列号>`，执行 `jarvis doctor`。

---

## 2. 跑通单步 `screenshot` / 坐标校准 / `tap`

```powershell
# 1. 单步截屏并查看分辨率、缩放比例与 dHash
jarvis snapshot --output captures/screen.jpg

# 2. 生成带 [0..1000] 归一化网格的校准图
python tools/calibrate_coords.py --out captures/calibration_grid.png

# 3. 核对网格坐标后，做一次单步点击测试（例如屏幕正中 500, 500）
python tools/calibrate_coords.py --out captures/calibration_tap.png --tap 500 500
```

> 如遇应用异常，可用只读脚本导出最近日志：
> ```powershell
> python tools/collect_logcat.py --lines 300 --filter ActivityTaskManager
> ```

---

## 3. 接通视觉模型跑通端到端任务

1. 编辑 `.env`，填入兼容 OpenAI / OpenRouter 的视觉模型配置：
   ```env
   JARVIS_VLM_BASE_URL=https://openrouter.ai/api/v1
   JARVIS_VLM_API_KEY=sk-or-...
   JARVIS_VLM_MODEL=openai/gpt-4o-mini
   ```
2. **终端 1：启动执行层 MCP Server**（支持本地 `127.0.0.1` 或 Tailscale IP）：
   ```powershell
   jarvis serve --driver adb --transport streamable-http --host 127.0.0.1 --port 8765
   ```
   > 若部署在局域网 / Tailscale（便于 VPS 或另一台电脑远程驱动手机）：
   > - 将 `JARVIS_MCP_HOST` 设为你的 **Tailscale IP（如 `100.x.y.z`）**，不要裸绑公网 `0.0.0.0`。
   > - 必须设置强随机 `JARVIS_MCP_AUTH_TOKEN`，执行层中间件会强制校验 `Authorization: Bearer <TOKEN>`。

3. **终端 2：运行大脑层视觉客户端**（默认通过 MCP Streamable HTTP 连接终端 1）：
   ```powershell
   # 快路径测试（无需调 VLM，直接原子执行）
   jarvis run "回到桌面"

   # 完整视觉规划小任务
   jarvis run "打开系统设置并进入 WLAN 页面"
   ```
   > 触发支付、转账、删除、系统权限授权或发送消息等高危动作时，执行层会硬拦截并返回 `confirmation_required`，终端将暂停并等待你输入 `y` 人工放行。

---

## 3.5 手机端交互框（PWA 方案 1）与 Antigravity MCP（方式 C）

### 方式 B + 手机交互框（独立运行，支持局域网 / Tailscale）
```powershell
jarvis serve --driver adb --transport streamable-http --with-agent
```
启动后控制台会打印手机访问地址（例如 `http://192.168.1.224:8765/?token=...`）：
- 在手机 Chrome/Edge 打开该地址，点击浏览器菜单 **“添加到主屏幕”**，即可像原生 App 一样启动，并配合安卓**小窗模式**浮在屏幕角落。
- 支持文字/语音输入、AI 实时回复（可开语音播报）、高危操作一键审批卡片以及红色**急停**按钮。

### 方式 C + 手机交互框（接入 Antigravity，用反重力额度）
已在 `~/.gemini/config/mcp_config.json` 注册 `jarvis-android`（`stdio` 传输并自动拉起手机端 PWA Hub）：
- 在 Antigravity 右上角 `... > MCP Servers` 刷新后，即可看到 11 个原子与交互工具（含 `get_user_messages`、`reply_to_user`、`request_phone_approval`）。
- 手机端打开交互框发消息，Antigravity 即可直接读取、控屏并在手机交互框里回复你。

---

## 4. 调试完成后清理与安全检查清单

调试结束后，运行一键审计与清理脚本：

```powershell
# 仅审计（检查端口转发、SELinux、临时文件）
python tools/cleanup_check.py

# 清理所有 adb forward/reverse 规则并断开远程 TCP ADB
python tools/cleanup_check.py --remove-forwards --disconnect
```

人工核对清单：
- [ ] `adb forward --list` 与 `adb reverse --list` 均为空。
- [ ] `su -c getenforce` 仍为 `Enforcing`。
- [ ] `/data/local/tmp/` 下无 `jarvis_*` 残留文件。
- [ ] 未对系统写入任何临时调试属性（如 `persist.adb.tcp.port`、`ro.debuggable`）。
- [ ] 未安装第三方闭源常驻 APK。
- [ ] 若远程联调结束且不再需要无线 ADB，可在手机开发者选项中关闭无线调试。
