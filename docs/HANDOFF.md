# JARVIS Engineering Handoff & Next-Phase Roadmap

> **Last updated**: 2026-12-25  
> **Repository**: https://github.com/lxm0130/JARVIS (`main` branch)  
> **Test Baseline**: `ruff check src tests tools` (0 errors) | `pytest -v` (**57/57 passed**, 0 warnings) | `android-overlay` (`testDebugUnitTest`, `assembleDebug`, `assembleRelease` R8 1.94 MB)

---

## 1. Completed Milestones (Live-Verified)

### A. Execution Layer & Guardrails
- **MCP SDK 2.x Server** (`src/jarvis/mcp_server/server.py`, `auth.py`):
  - Exposes 8 atomic Android control tools + 3 phone interaction tools (zero raw shell).
  - Supports `stdio` (Method C, e.g. Antigravity MCP) and `streamable-http` with `BearerAuthMiddleware` (Method B / VPS / LAN / Tailscale).
  - Unwraps ASGI middlewares in `build_hub_app` (`src/jarvis/hub/web.py`) so MCP's `StreamableHTTPSessionManager` lifespan initializes reliably alongside the Hub routes.
- **Whitelisted `RootExecutor` + `AdbRootDriver`**:
  - Strictly enum-based `RootAction` commands; verified against shell injection in `tests/test_root_executor.py`.
  - **Android 16 + Magisk fix**: Uses `stty -onlcr 2>/dev/null; screencap -p` to prevent Magisk PTY `\r\n` PNG corruption (~244 ms capture vs ~484 ms plain ADB).
  - **Android 16 package launch fix**: Resolves launcher activity via `cmd package resolve-activity --brief` + `am start -n` instead of legacy `monkey`.
  - **Self-healing remote TCP ADB**: Automatically runs `adb connect <host:port>` once on transient disconnect.
- **SafetyGuard & LoopGuard**:
  - `config/safety_policy.yaml` + one-time action-fingerprinted `approval_id` tokens.
  - `CoordinateMapper` (`[0..1000]` normalized / scaled / physical + rotation + strict bounds check).
  - `FrameStreamBuffer` (L1 changed-frame ring buffer + event-driven `wait_for_screen_settle`) and `LoopGuard` (`dHash` diff + max steps + deadlock breaker).

### B. Brain Layer & Interaction Hub
- **Mobile PWA Session Hub** (`src/jarvis/hub/`):
  - Cross-event-loop-safe `SessionHub` bridging WebSocket clients, MCP tools, and background workers.
  - Supports text/voice input, live AI replies + TTS toggle, high-risk approval cards, emergency Abort, and stealth `capture_visibility` hide/show around `get_screen()`.
- **Multi-Backend Brain**:
  - `OpenAICompatibleVLMProvider` (OpenAI / OpenRouter / vLLM) + `GroundingProvider` extension interface.
  - `AgyCliRunner` (`src/jarvis/brain/agy_runner.py`): Headless Google Antigravity CLI (`agy -p`) brain backend for VPS deployments using the user's Antigravity quota, with phone Abort termination.
  - `FastPathRouter` (`src/jarvis/brain/fast_path.py`): Zero-LLM sub-second deterministic commands (`回到桌面`, `返回`, `向下滑`, `向上滑`, `打开 <pkg>`).

### C. Open-Source Native Android Floating Overlay APK (`android-overlay/`)
- Package: `com.jarvis.overlay` (`minSdk 29`, `targetSdk 35`, Kotlin + Compose settings + native `WindowManager` floating UI).
- Minimal permissions only (`INTERNET`, `SYSTEM_ALERT_WINDOW`, optional `RECORD_AUDIO`, `FOREGROUND_SERVICE_SPECIAL_USE`). **Zero Accessibility, zero Root, zero MediaProjection.**
- Verified live on **Sony XQ-FS72 (Android 16 / API 36, 1080x2340, Magisk Root, SELinux Enforcing)** connected to VPS over Tailscale.

### D. VPS Deployment Automation (`deploy/`)
- `deploy/setup_vps.sh`, `deploy/jarvis.service`, `deploy/VPS_DEPLOY_GUIDE.md`.
- Verified live on Ubuntu VPS over Tailscale: `jarvis.service` active, WebSocket connected from phone overlay, `agy` connected to `/mcp` with `200 OK` / `202 Accepted`.

---

## 2. Known Real-World Gotchas (Already Diagnosed)
1. **VPS IP Geolocation for `agy`**: If the VPS IP is in a region unsupported by Google API (`FAILED_PRECONDITION: User location is not supported`), either deploy on a supported-region VPS (US/JP/SG), set `HTTPS_PROXY` + `NO_PROXY=127.0.0.1,localhost,<VPS_TS_IP>,100.64.0.0/10` in `/etc/systemd/system/jarvis.service`, or set `JARVIS_BRAIN_BACKEND=openai` with OpenRouter in `.env`.
2. **Headless `agy` MCP Tool Permissions**: `~/.gemini/antigravity-cli/settings.json` must include `"permissions": {"allow": ["mcp(jarvis-android/*)"]}` (already automated in `deploy/setup_vps.sh`).
3. **Windows Python `asyncio` in Sandboxed Shells**: `pytest` async tests require loopback sockets on Windows.
4. **Unicode Input on Android**: `AdbRootDriver.input_text` uses `cmd clipboard set text` + `KEYCODE_PASTE` under Root to avoid third-party closed-source IME APKs; verify ROM support on target device if text input fails.

---

## 3. Completed Next-Phase Tasks & Remaining Live Hardware Validation

### Completed: Priority 1 — L2 Low-Latency Continuous Frame Stream
- Upgraded `FrameStreamBuffer` (`src/jarvis/executor/frame_stream.py`) with pluggable `FrameStreamProvider` ingestion, event-driven high-FPS `wait_for_settle()`, stale-stream detection, and automatic fallback to L1 `root_screencap_pipe`.
- Added `ScrcpyFrameStream` + `MJPEGFrameExtractor` (`src/jarvis/executor/scrcpy_stream.py`) supporting video-only `screenrecord` and `scrcpy-server` H.264 -> `ffmpeg` MJPEG streaming with exponential-backoff reconnection, whitelisted `RootAction.SCREENRECORD_H264`, and lifecycle hooks (`DeviceDriver.start()` / `stop()`).
- Verified with 6 offline unit tests in `tests/test_frame_stream.py`.

### Completed: Priority 2 — `android-overlay/` APK Polish & `/api/voice` Fallback
- Added pure JVM `UrlTokenParser` (`OverlayPrefs.kt`) + unit tests (`UrlTokenParserTest.kt`): auto-splits pasted full URLs (`?token=...`) in **both** URL and Token fields and strips accidental `token=` / `Bearer ` / `JARVIS_MCP_AUTH_TOKEN=` prefixes.
- Added **"测试连接 (GET /api/snapshot)"** button in `MainActivity.kt` / `JarvisHubClient.kt` with clear human-readable diagnostics (`连接成功` / `令牌错误 (401)` / `网络不通`).
- Enabled R8 code & resource shrinking (`isMinifyEnabled = true`, `isShrinkResources = true`) on `release` build with `android-overlay/app/proguard-rules.pro`.
- Added authenticated `POST /api/voice` audio transcription fallback (`src/jarvis/hub/voice.py`, `src/jarvis/hub/web.py`) and zero-new-permission `MediaRecorder` fallback in `OverlayService.kt` for devices without Google `SpeechRecognizer`.

### Completed: Priority 3 — On-Device Lightweight Daemon (`OnDeviceDaemonDriver` Server Side)
- Added `LocalRootExecutor` (`src/jarvis/executor/root_executor.py`) executing the exact same whitelisted `RootAction` commands directly on-device (`su -c` or `/system/bin/sh -c`) without ADB.
- Implemented `build_daemon_app` / `run_daemon_server` (`src/jarvis/executor/daemon_server.py`) matching all `/v1/*` endpoints in `OnDeviceDaemonDriver`, enforcing `validate_network_binding` + `BearerAuthMiddleware`, plus `jarvis daemon` CLI and `deploy/start_on_device_daemon.sh`.
- Verified end-to-end client/server round-trip and execution-side `SafetyGuard` enforcement in `tests/test_daemon_server.py`.

### Completed: Dynamic Multi-Provider Model Selection (Gemini Direct / OpenRouter / Codex CLI / Antigravity)
- Added `config/models.yaml` + `ModelRegistry` (`src/jarvis/brain/model_registry.py`) resolving API keys strictly server-side (never exposed to clients) with persistent model selection (`.jarvis_model_state.json`).
- Added `GeminiDirectVLMProvider` (direct Gemini Interactions API v1 using `gemini-helium` / `gemini-4-neon` / `gemini-4-carbon` / `gemini-3.5-flash-lite`) and `CodexCliRunner` (`codex exec --sandbox read-only` + Abort handling), plus friendly error hints in `AgyCliRunner`.
- Wired `GET /api/models`, `POST /api/model`, WebSocket `select_model` / `model_changed` sync, dynamic routing in `hub_worker.py`, `jarvis models` / `jarvis run --model` CLI, PWA dropdown selector, and inline collapsible model picker in `OverlayService.kt`.
- Verified with 6 offline unit tests in `tests/test_model_selection.py`.

### Live Hardware Verification (Sony XQ-FS72, Android 16 / API 36, SELinux Enforcing)
- Benchmarked L1 `root_screencap_pipe` (~400 ms steady-state) vs L2 `screenrecord_h264` live stream (first frame 215 ms, 10–15 ms frame interval, `< 1 ms` in-stream capture, 57.6 ms `HOME` + `wait_for_screen_settle`), and fixed FFmpeg 7.x limited-range `yuv420p` (`-strict unofficial`, `-fps_mode passthrough`) and 16-px AVC macroblock alignment.
- Verified `android-overlay` live upgrade (`测试连接` returning `✅ 连接成功` over Tailscale), WebSocket `capture_visibility` stealth hide/show, `SafetyGuard` live interception, and `OnDeviceDaemonDriver ↔ build_daemon_app` full HTTP round-trip.
