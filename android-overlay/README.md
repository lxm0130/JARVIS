# JARVIS Overlay — 极简开源原生悬浮框 APK

类 Skydive 交互体验的安卓悬浮胶囊 + 底部毛玻璃交互框，直接复用 JARVIS Session Hub（VPS Tailscale / 局域网）WebSocket 协议。

## 安全与最小权限设计
- **仅申请**：`INTERNET`、`SYSTEM_ALERT_WINDOW`（悬浮窗）、`RECORD_AUDIO`（按住说话，可选）、`FOREGROUND_SERVICE_SPECIAL_USE`。
- **绝不申请**：无障碍服务（Accessibility）、Root 权限、系统录屏（MediaProjection）。
- **截屏自动隐身**：当 JARVIS 执行层触发 `get_screen()` 时，通过 WebSocket 广播 `capture_visibility` 事件，悬浮框自动短暂透明隐身，防止 VLM 误点悬浮框自身。

## 本地编译与安装
```powershell
cd d:\Project\JARVIS\android-overlay
.\gradlew.bat testDebugUnitTest assembleDebug assembleRelease
adb install -r app\build\outputs\apk\debug\app-debug.apk
```
- **智能粘贴解析**：URL 栏与 Token 栏均支持直接粘贴含 `?token=...` 的完整链接并自动拆分，Token 栏还会自动清理误粘贴的 `token=` / `Bearer ` / `JARVIS_MCP_AUTH_TOKEN=` 前缀。
- **连接诊断**：内置「测试连接」按钮（调用 `GET /api/snapshot` + Bearer Token），即时反馈 `连接成功` / `令牌错误 (401)` / `网络不通`。
- **无 Google 语音识别时的录音回退**：若设备未安装系统 `SpeechRecognizer`，点按 🎤 自动启用本地录音并上传至 Hub 的 `POST /api/voice`（需在 `.env` 配置 `JARVIS_STT_API_KEY`）。
- **Release R8 瘦身**：`release` 构建默认开启 `isMinifyEnabled = true` 与 `isShrinkResources = true`，大幅压缩 APK 体积。
