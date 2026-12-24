# JARVIS Engineering Handoff & Next-Phase Roadmap

> **Last updated**: 2026-12-25  
> **Repository**: https://github.com/lxm0130/JARVIS (`main` branch)  
> **Test Baseline**: `ruff check src tests tools` (0 errors) | `pytest -v` (**40/40 passed**, 0 warnings) | `android-overlay` (`assembleDebug` BUILD SUCCESSFUL)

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

## 3. Prioritized Next Tasks for the Next Agent

### Priority 1: L2 Low-Latency Continuous Frame Stream (`scrcpy` / ~30 ms Capture)
- **Goal**: Reduce screenshot capture latency from ~244 ms (`root_screencap_pipe`) to **~30 ms** without degrading stealth or reliability.
- **Design Pointers**:
  - Keep `DeviceDriver` & `FrameStreamBuffer` (`src/jarvis/executor/frame_stream.py`) contracts intact.
  - Add a pluggable `ScrcpyFrameStream` (or lightweight H.264/raw-frame daemon stream) feeding `FrameStreamBuffer` with automatic fallback to `root_screencap_pipe` if the stream disconnects.
  - Ensure `wait_for_screen_settle()` benefits from high-FPS frame updates and returns immediately once animations settle.
  - Add offline unit tests mocking frame stream ingestion, reconnect, and fallback behavior.

### Priority 2: Polish `android-overlay/` APK
- **UX Fixes**:
  1. In `MainActivity.kt`, auto-split pasted full URLs (`?token=...`) in the **Token field** as well as the URL field (currently only the URL field auto-splits), and strip accidental `token=` prefixes.
  2. Add a **"测试连接 (Test Connection)"** button calling `GET /api/snapshot` with Bearer token to display immediate human-readable feedback (`连接成功` / `令牌错误 401` / `网络不通`).
  3. Enable R8 shrinking (`isMinifyEnabled = true`, `isShrinkResources = true`) on `release` build with clean ProGuard rules for OkHttp to shrink APK size from ~24 MB debug down to ~3–5 MB.
  4. Optional: add audio recording upload endpoint (`/api/voice`) + Whisper/Gemini transcription fallback for devices without Google `SpeechRecognizer`.

### Priority 3: On-Device Lightweight Daemon (`OnDeviceDaemonDriver` Server Side)
- **Goal**: Eliminate dependency on wireless ADB port `5555` for long-term stealth and stability.
- **Design Pointers**:
  - Implement the lightweight on-device server matching the exact REST schema in `src/jarvis/executor/daemon_driver.py` (`/v1/screen`, `/v1/screen/settle`, `/v1/foreground`, `/v1/tap`, `/v1/swipe`, `/v1/input_text`, `/v1/keyevent`, `/v1/start_activity`, `/v1/device_info`), bound strictly to the phone's Tailscale IP with Bearer Token auth and the same `RootExecutor` command whitelist.
