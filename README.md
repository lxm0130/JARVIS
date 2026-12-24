# JARVIS — Root Android Atomic Control MCP Server & Vision Agent

面向已 Root 安卓设备的**执行层与大脑层解耦**屏幕接管与原子控制框架。

## 核心特性
- **严格原子化 MCP Server**：仅暴露 `get_screen`、`wait_for_screen_settle`、`get_foreground`、`tap`、`swipe`、`input_text`、`keyevent`、`start_activity`，**绝不向模型暴露裸 Shell**。
- **白名单 `RootExecutor`**：统一封装受控 `su` 调用，严格正则/枚举校验参数，防命令注入；不改系统调试属性、不降级 SELinux、不依赖闭源 APK。
- **L1 变化帧缓冲与事件驱动等稳**：借鉴 Skydive / Freefall 思路，提供 `FrameStreamBuffer` + `dHash` 界面变化检测与快路径路由（`FastPathRouter`），减少盲等与重复 VLM 推理。
- **双层安全护栏（Guardrails + HITL）**：执行层硬拦截敏感包名/Activity/关键词，下发一次性动作绑定 `approval_id` 等待人工确认；内置坐标越界校验、步数上限与死循环熔断。
- **多端传输与离线单测**：支持 `MockDriver` 无设备全量单测、本地 `stdio` 与局域网/Tailscale `streamable-http`（强制 Bearer Token 鉴权）。

## 快速开始
详见 [docs/DEBUGGING_GUIDE.md](docs/DEBUGGING_GUIDE.md)。

### 常用命令
```powershell
# 激活环境并运行无设备单测
.\.venv\Scripts\Activate.ps1
pytest -v

# 检查远程/USB ADB 与 Root 通道
jarvis doctor

# 启动 MCP Server
jarvis serve --driver adb --transport streamable-http

# 一键配置 Git 身份、登录 GitHub 并推送仓库
.\tools\setup_github.ps1 -RepoName JARVIS
```
