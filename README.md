# JARVIS — Root Android Atomic Control MCP Server, Mobile Interaction Box & Vision Agent

面向已 Root 安卓设备的**执行层与大脑层解耦**屏幕接管与原子控制框架（参考 Skydive / Freefall / OpenPhoneUse 思路）。

> 🤖 **给接手开发的 AI 智能体**：请先阅读 [AGENTS.md](AGENTS.md) 与 [docs/HANDOFF.md](docs/HANDOFF.md)，了解安全红线、已完成基线（40/40 单测）与下一阶段待办任务。

## 核心特性
- **严格原子化 MCP Server（MCP SDK 2.x）**：仅暴露 `get_screen`、`wait_for_screen_settle`、`get_foreground`、`tap`、`swipe`、`input_text`、`keyevent`、`start_activity` 与手机交互工具（`get_user_messages`、`reply_to_user`、`request_phone_approval`），**绝不向模型暴露裸 Shell**。
- **白名单 `RootExecutor`**：统一封装受控 `su` 调用，严格枚举+正则校验参数；内置 Android 16 + Magisk `stty -onlcr` 静默截屏优化、包名直达解析与远程 TCP ADB 断连自愈；不改系统调试属性、不降级 SELinux、不依赖闭源 APK。
- **双端交互框（PWA + 极简开源原生悬浮框 APK）**：
  - 手机端 PWA（`src/jarvis/hub/`）零安装即用；
  - 原生开源悬浮框 APK（[android-overlay/](android-overlay/README.md)）：可拖拽悬浮胶囊 + 类 Skydive 底部毛玻璃交互框，仅申请悬浮窗/麦克风最小权限（**零无障碍、零 Root、零录屏**），支持截屏瞬间自动隐身。
- **双层安全护栏（Guardrails + HITL）**：执行层硬拦截敏感包名/Activity/关键词，下发一次性动作绑定 `approval_id` 在手机端弹窗确认；内置坐标越界校验、步数上限、死循环熔断与一键急停。
- **灵活大脑与 VPS 远程部署**：同时支持 OpenAI / OpenRouter 视觉模型、Google Antigravity CLI（`agy` 无头模式）与本地快路径（Fast-Path），配套 Tailscale + `systemd` 一键部署脚本。

## 文档索引
- **AI 接手规范与任务交接**：[AGENTS.md](AGENTS.md) / [docs/HANDOFF.md](docs/HANDOFF.md)
- **本地联调与清理清单**：[docs/DEBUGGING_GUIDE.md](docs/DEBUGGING_GUIDE.md)
- **VPS 远程部署指南（Tailscale + `agy`）**：[deploy/VPS_DEPLOY_GUIDE.md](deploy/VPS_DEPLOY_GUIDE.md)
- **开源原生悬浮框 APK**：[android-overlay/README.md](android-overlay/README.md)

## 快速验证（无设备 Mock 单测）
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ruff check src tests tools
pytest -v
```
