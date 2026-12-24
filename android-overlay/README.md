# JARVIS Overlay — 极简开源原生悬浮框 APK

类 Skydive 交互体验的安卓悬浮胶囊 + 底部毛玻璃交互框，直接复用 JARVIS Session Hub（VPS Tailscale / 局域网）WebSocket 协议。

## 安全与最小权限设计
- **仅申请**：`INTERNET`、`SYSTEM_ALERT_WINDOW`（悬浮窗）、`RECORD_AUDIO`（按住说话，可选）、`FOREGROUND_SERVICE_SPECIAL_USE`。
- **绝不申请**：无障碍服务（Accessibility）、Root 权限、系统录屏（MediaProjection）。
- **截屏自动隐身**：当 JARVIS 执行层触发 `get_screen()` 时，通过 WebSocket 广播 `capture_visibility` 事件，悬浮框自动短暂透明隐身，防止 VLM 误点悬浮框自身。

## 本地编译与安装
```powershell
cd d:\Project\JARVIS\android-overlay
.\gradlew.bat assembleDebug
adb install -r app\build\outputs\apk\debug\app-debug.apk
```
