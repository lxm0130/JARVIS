# JARVIS — Root Android Atomic Control MCP Server, Mobile Interaction Box & Multi-Model Vision Agent

面向已 Root 安卓设备的**执行层与大脑层解耦**屏幕接管、原子控制与多模型视觉代理框架（参考 Skydive / Freefall / OpenPhoneUse 思路）。

> 🤖 **给接手开发的 AI 智能体**：请先阅读 [AGENTS.md](AGENTS.md) 与 [docs/HANDOFF.md](docs/HANDOFF.md)，了解安全边界、当前测试基线和真机验证结论。

**部署方式**：[Termux 手机独立运行](deploy/TERMUX_DEPLOY_GUIDE.md)（本机 Agent + 云端模型，无需 VPS） · [原有 VPS 部署](deploy/VPS_DEPLOY_GUIDE.md)

[Termux 智能混合视觉引擎与胶囊设置页（v0.5.0）](docs/VISION_ENGINE.md)

[Termux 手机视觉操作与胶囊审批（v0.5.2）](deploy/TERMUX_DEPLOY_GUIDE.md)：Codex / Agy 手势可直接返回操作后的图片，连续任务减少重复截图调用。手势默认逐次确认，中文输入使用胶囊写入剪贴板再粘贴。

## 核心特性
- **严格原子化 MCP Server（MCP SDK 2.x）**：仅暴露 8 个安卓原子工具（`get_screen`、`wait_for_screen_settle`、`get_foreground`、`tap`、`swipe`、`input_text`、`keyevent`、`start_activity`）与 3 个手机交互工具（`get_user_messages`、`reply_to_user`、`request_phone_approval`），**绝不向模型暴露裸 Shell**。
- **白名单 `RootExecutor` + `LocalRootExecutor`**：统一封装受控 `su` 调用，严格枚举 + 正则校验参数；内置 Android 16 + Magisk `stty -onlcr` 静默截屏、包名启动器解析与远程 TCP ADB 断连自愈；不修改全局调试属性、不降级 SELinux、不依赖闭源 APK。
- **L1 / L2 双级屏幕采集、Termux 智能混合模式与事件驱动等待**：
  - L1 `root_screencap_pipe` 与 L2 可插拔连续 H.264→MJPEG 帧流（`ScrcpyFrameStream`，支持 `screenrecord` / `scrcpy-server` 纯视频无控制流），断流自动无缝回退至 L1；
  - 手机独立 Termux 部署新增 `MobileVisionDriver`（`snapshot` / `hybrid` / `stream` 按需启停、空闲 10 秒自动释放 Root `screenrecord` 与 `ffmpeg`、应用层智能关键帧去重与末尾静止帧补刷），并在胶囊 `v0.5.0` 提供「视觉引擎」实时状态与热配置设置页（经本机 Hub 鉴权代理、远程 VPS 只读、不新增 MCP 工具），详见 [docs/VISION_ENGINE.md](docs/VISION_ENGINE.md)。
- **动态多模型选择体系（服务端密钥隔离 + 双端实时同步）**：
  - 通过 [config/models.yaml](config/models.yaml) 与 `ModelRegistry` 同时支持 **OpenRouter（支持手动输入任意模型 ID 与在线视觉模型库搜索）**、**Gemini 直连（Interactions API v1：`gemini-helium` / `gemini-4-neon` / `gemini-4-carbon` / `gemini-3.5-flash-lite`）**、**OpenAI Codex CLI（`codex exec` 无头 + MCP）**、**Google Antigravity CLI（`agy -p`）**，以及零模型毫秒直达的 **Fast-Path**；
  - 密钥仅驻留服务端，手机悬浮框与 PWA 通过 WebSocket 实时同步切换并持久化保存。
- **双端交互框（Mobile PWA + 极简开源原生悬浮框 APK）**：
  - 手机端 PWA（`src/jarvis/hub/`）零安装即用，支持文字/语音指令、模型切换与 OpenRouter 视觉库搜索、高危审批卡片与一键急停；
  - 原生开源悬浮框 APK（[android-overlay/](android-overlay/README.md)）：仅申请悬浮窗/麦克风最小权限（**零无障碍、零 Root、零录屏**），支持截屏自动隐身、URL/Token 双向自动拆分、「测试连接」诊断、内联模型选择与 OpenRouter 搜库、无 Google 语音识别时自动回退 `/api/voice` 录音上传，Release R8 瘦身后仅 **1.94 MB**。
- **无 ADB 5555 手机端轻量守护进程（On-Device Daemon）**：
  - 提供匹配 `OnDeviceDaemonDriver` 的认证 REST 服务端（`jarvis daemon` + [deploy/start_on_device_daemon.sh](deploy/start_on_device_daemon.sh)），仅绑定手机 Tailscale IP + Bearer 鉴权并复用同一套白名单，逐步摆脱无线 ADB 端口依赖。
- **双层安全护栏（Guardrails + HITL）**：执行层硬拦截支付/转账/删除/卸载/权限弹窗/发消息等敏感操作，下发一次性动作绑定 `approval_id` 在手机端弹窗确认；内置坐标越界校验、按键白名单、步数上限与 `dHash` 死循环熔断。

## 文档索引
- **AI 接手规范与工程交接**：[AGENTS.md](AGENTS.md) / [docs/HANDOFF.md](docs/HANDOFF.md)
- **Termux 智能混合视觉引擎与胶囊设置页**：[docs/VISION_ENGINE.md](docs/VISION_ENGINE.md)
- **Termux 手机独立部署指南**：[deploy/TERMUX_DEPLOY_GUIDE.md](deploy/TERMUX_DEPLOY_GUIDE.md)
- **VPS 多模型远程部署与避坑指南（OpenRouter / Codex / Gemini / `agy` + Tailscale）**：[deploy/VPS_DEPLOY_GUIDE.md](deploy/VPS_DEPLOY_GUIDE.md)
- **本地联调、坐标校准与清理清单**：[docs/DEBUGGING_GUIDE.md](docs/DEBUGGING_GUIDE.md)
- **开源原生悬浮框 APK 说明**：[android-overlay/README.md](android-overlay/README.md)

## 常用 CLI 命令
```powershell
# 查看当前所有可选模型及就绪状态
jarvis models

# 启动统一 MCP Server + 手机交互 Hub + 后台 Agent Worker
jarvis serve --driver adb --transport streamable-http --with-agent

# 单步诊断已连接安卓设备（分辨率 / Root / SELinux / 前台应用）
jarvis doctor

# 命令行执行任务（支持预设 ID 或任意 OpenRouter 模型 slug）
jarvis run "打开系统设置" --model codex-default
jarvis run "截屏并告诉我当前界面内容" --model openrouter:qwen/qwen2.5-vl-72b-instruct:free

# 在手机端直接运行无 ADB 守护进程（需绑定 Tailscale IP + Bearer Token）
jarvis daemon --host <PHONE_TS_IP> --port 9009 --token <STRONG_TOKEN>
```

## 快速验证（无设备离线测试与编译）
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ruff check src tests tools
pytest -v

cd android-overlay
.\gradlew.bat testDebugUnitTest assembleDebug assembleRelease
```
