# JARVIS Overlay — 极简开源原生悬浮框 APK

类 Skydive 交互体验的安卓悬浮胶囊 + 底部毛玻璃交互框，直接复用 JARVIS Session Hub（VPS Tailscale / 局域网）WebSocket 协议。

## 安全与最小权限设计
- **仅申请**：`INTERNET`、`SYSTEM_ALERT_WINDOW`（悬浮窗）、`RECORD_AUDIO`（语音输入，可选）、`FOREGROUND_SERVICE_SPECIAL_USE`。
- **绝不申请**：无障碍服务（Accessibility）、Root 权限、系统录屏（MediaProjection）。
- **截屏自动隐身**：当 JARVIS 执行层触发 `get_screen()` 时，通过 WebSocket 广播 `capture_visibility` 事件，悬浮框自动短暂透明隐身，防止 VLM 误点悬浮框自身。

## 核心交互能力
- **智能粘贴解析**：URL 栏与 Token 栏均支持直接粘贴含 `?token=...` 的完整链接并自动拆分，Token 栏还会自动清理误粘贴的 `token=` / `?token=` / `Bearer ` / `JARVIS_MCP_AUTH_TOKEN=` 前缀。
- **连接诊断**：内置「测试连接 (`GET /api/snapshot`)」按钮，即时反馈 `连接成功` / `令牌错误 (401)` / `网络不通`。
- **内联多模型选择器 + OpenRouter 任意模型搜库**：展开底部交互框后点击顶部 `🤖 模型 ▾` 按钮，即可在 Codex CLI / OpenRouter / Gemini 直连 / Antigravity 之间实时切换；选择器顶部内置 OpenRouter 任意模型 ID 输入栏与「使用 / 搜库」按钮，可直接输入或搜索 OpenRouter 全量视觉模型库并多端同步。
- **WebSocket 防竞态重连**：启动与重启服务时严格隔离旧连接回调，避免旧连接 `onClosing` 覆盖在线绿灯状态，并在异常断开时展示真实关闭码。
- **无 Google 语音识别时的录音回退**：若设备未安装系统 `SpeechRecognizer`，点按 🎤 自动启用本地录音并上传至 Hub 的 `POST /api/voice`（需在 `.env` 配置 `JARVIS_STT_API_KEY`，零新增权限）。
- **视觉引擎设置页（v0.5.0+）**：胶囊首页点击「视觉引擎」即可查看实时采集状态（`L1 截图 / L2 视频流 / 空闲待机 / 已降级回退`、上次有效帧年龄、近 1 分钟关键帧与去重丢弃量、降级原因），并在本机 Termux 模式下热修改模式（`省电截图 / 智能混合 / 按需高性能`）、采样帧率上限（默认 `15 FPS`）、分辨率最大长边（默认 `1280 px`）、L1 图片质量（默认 `80%`）、智能关键帧过滤与独立 dHash 阈值、空闲自动关闭（默认 `10 s`）及触发窗口，支持「立即停止采集」与「恢复推荐默认」；连接远程 VPS Hub 时自动切换为只读展示。胶囊仅通过本机 Hub 鉴权接口访问，绝不直连 `9009` 或接触 `JARVIS_DAEMON_TOKEN`。
- **Release R8 瘦身**：`release` 构建默认开启 `isMinifyEnabled = true` 与 `isShrinkResources = true`，APK 体积从 ~24.6 MB（Debug）压缩至 **~1.94 MB**（Release）。

## 本地编译与安装
```powershell
cd d:\Project\JARVIS\android-overlay
.\gradlew.bat testDebugUnitTest assembleDebug assembleRelease
adb install -r app\build\outputs\apk\debug\app-debug.apk
```
