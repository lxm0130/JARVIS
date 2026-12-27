# JARVIS Engineering Handoff & Verification Snapshot

> **Last updated**: 2026-12-27
> **Repository**: https://github.com/lxm0130/JARVIS (`main` branch)  
> **Test Baseline**: `ruff check src tests tools` (0 errors) | `pytest -v` (**122/122 passed**) | `android-overlay` v0.5.2 (`testDebugUnitTest`: 14 passed, `assembleDebug`, `assembleRelease` R8)

---

## Follow-up: Sony background networking and keyboard feedback

- Termux and Termux:Boot crashed before JARVIS started. Reinstalling the identical Termux APK did not help. After the user excluded just those two apps from HMA-OSS filtering, Termux opened normally. With Vision Lab foreground, Termux retained its foreground service and the UID network rule reported effective=NONE. Both authenticated CLIs worked without re-login. See [troubleshooting](../deploy/TERMUX_DEPLOY_GUIDE.md).
- The Codex digits-only retest on 6ac8bca completed in 48.04 s, 2173 matched, tap (259,793) vs (259,794), swipe −777 px. On the new build Codex repeated the task in 47.11 s with an exact hit at (828,1046), swipe −768 px, 1546 matched. Termux:Boot opened successfully; a full reboot was not tested.
- Phone BACK now returns an image only after a preceding visual observation and a matching foreground before and after capture. It never automatically presses BACK. The Agy trial completed in 139.22 s, 1277 matched, tap (356,1069) vs (356,1068), swipe −704 px. The BACK action and its feedback were recorded one second apart, without a separate model-driven screenshot request. Total latency did not improve over the previous 102.5 s sample. Do not claim a speedup from these samples.

## Phone CLI latency, text and consecutive steps (v0.5.2)

- Default phone-only reasoning effort is low; `JARVIS_PHONE_CLI_EFFORT=default` defers to the CLI. No model substitution. The model can inspect the next image in the same tap/swipe/input response, not a second model turn. No batch execution. `PhoneSteps` scopes the action budget, concurrency lock and stale-target checks to the Hub. An observation failure does not roll back or repeat an action.
- The first Agy trial triggered a false deadlock after the disk and bar changed colour without changing the luminance dHash. The phone task guard now combines the original dHash with coarse RGB dominance bits. Existing step bounds, static-frame abort, stream dHash and the 11-tool surface are retained. Never infer foreground from a resumed Activity behind the lock screen.
- On Sony XQ-FS72 the stock clipboard command reported no implementation despite exit 0. Termux now uses a private, write-only capsule receiver and requires a positive write acknowledgment plus unchanged focus before PASTE. UTF-8 input **replaces the clipboard**. No IME change or added Android permission. See [deployment guide](../deploy/TERMUX_DEPLOY_GUIDE.md).
- Supervised hardware trials on an isolated random-target page, hybrid vision, temporary package scope, no manual approval time. Each task read random digits, hit a target, swiped left, focused the field and typed. The app independently checked the exact string. Times include model/network delays and roughly 1 s polling resolution; single samples, not a service-level guarantee.

| CLI / input | Target → physical tap | Swipe dx | Exact input check | Hub task time |
| --- | --- | ---: | --- | ---: |
| Agy / digits | (458,1036) → (457,1033) | −705 | 1716 matched | 102.5 s (previous comparable run ~154 s) |
| Agy / Chinese | (556,938) → (556,936) | −714 | 你好，世界 7631 matched | 95.4 s |
| Codex / Chinese | (572,866) → (572,867) | −784 | 你好，世界 9723 matched | 46.1 s |

Codex reported the green field but could not read back the complete text visually; the app's exact-match event verified it. A separate Codex digits-only timing was interrupted. These are development trials; the subsequent error-reporting/overlay changes were covered by the final build and regression checks, not a full new timed run. A DNS failure while refreshing Agy can return exit 1; report network failure, not logout. Android failing to instantiate Termux itself is a separate host issue.

## Phone CLI vision and gestures (v0.5.1)

- Phone MCP returns native image blocks plus dimensions/metadata, not a base64 string in the text context. The Python client rebuilds the legacy frame dictionary. Non-phone server schemas and the 11 tool names are unchanged.
- The phone CLI runners grant eight specific tool calls only with a Hub (five without it). Gesture approval happens on the execution side: default per-action, 40 s timeout, one-time token bound to exact arguments, task and foreground rechecked after approval. The capsule releases focus before sending approval. See [Termux guide](../deploy/TERMUX_DEPLOY_GUIDE.md) for scope and privacy.
- On Sony XQ-FS72, 1080×2340, hybrid mode, an isolated offline test activity randomized a four-digit string and a target. Each Hub task used the real CLI, no coordinates or digits in the prompt. The temporary test package setting was limited to that activity's package and removed after testing. This is **not** evidence of accuracy across other apps or keyboards.

| CLI | Target → actual tap (physical px) | Horizontal swipe | Text verification |
| --- | --- | --- | --- |
| Codex | (522,729) → (523,729) | −782 px | 7677 matched |
| Agy | (277,1060) → (276,1060) | −711 px | 5285 matched |

Both CLI runs dismissed a visibly obstructing keyboard with one BACK before visually confirming the green target, swipe success and input match. Test activity events independently confirmed the actions. Unicode/clipboard input was not tested.

A separate run on v0.5.1 used **default approvals**, without a package exemption. The connected capsule showed one Codex tap request. After human approval the app received one hit (789,1013) against (790,1012); the model verified the green disk. The Hub returned to idle with no pending cards.

## Termux vision engine & capsule settings

See [VISION_ENGINE.md](VISION_ENGINE.md) for the complete architecture, security boundaries, and live stats:
- **Backend & Hot-Reconfigure APIs**:
  - On-demand `MobileVisionDriver` (`snapshot` / `hybrid` / `stream`), decoupled `JARVIS_VISION_KEYFRAME_FILTER` & `JARVIS_VISION_KEYFRAME_DIFF`, trailing-edge coalescing for rate-limited MJPEG sampling, `RootAction.LOCAL_VIDEO_PIPE` whitelisted supervisor (`SIGINT` → `SIGKILL` fallback), fast `ffmpeg` decoder teardown, rolling 60 s telemetry (`recent_keyframes_1m`, `recent_duplicates_1m`, `last_frame_age_ms`, `actual_source`, `degrade_reason`).
  - Authenticated Hub proxy routes (`GET /api/vision`, `POST /api/vision/config`, `POST /api/vision/stop`, `POST /api/vision/reset`) forwarding to daemon `/v1/vision*` with strict Pydantic `extra="forbid"` validation, in-flight action wait, atomic `.phone-vision.json` persistence (`0o600`), rollback on failure, read-only enforcement (`403`) on remote VPS, and zero new MCP tools (strictly 11 tools).
- **Android Capsule `v0.5.0` Vision Engine UI**:
  - Added [VisionEngineModels.kt](../android-overlay/app/src/main/kotlin/com/jarvis/overlay/VisionEngineModels.kt), [VisionEngineScreen.kt](../android-overlay/app/src/main/kotlin/com/jarvis/overlay/VisionEngineScreen.kt), JVM unit tests (`VisionEngineModelsTest.kt`), and home entry card in `MainActivity.kt` (zero new Android permissions; never talks to port `9009` directly).
- **Live Sony XQ-FS72 stats (Android 16, Termux UID `u0_a923`, FFmpeg 9.1, non-sensitive System Settings page, zero images saved)**:
  - First shot L1 (**261.4 ms**), 17.38 s continuous scroll crossing the 15 s segment rollover (**32/32** L2 hits, P50 **12.9 ms** / P95 **61.2 ms**, `provider_reconnects=1`, **127** keyframes / **121** duplicates filtered, `wait_for_screen_settle` **120.5–356.4 ms**), idle 10 s auto-shutdown verified **0** `screenrecord` and **0** `ffmpeg` processes remaining, `SELinux=Enforcing`.
- The historical PC/ADB L2 numbers below are **not** on-device Termux measurements.

## 1. Completed Architecture & Milestones (Live-Verified)

### A. Execution Layer, L2 Frame Stream & On-Device Daemon
- **MCP SDK 2.x Server** (`src/jarvis/mcp_server/server.py`, `auth.py`):
  - Exposes 8 atomic Android control tools + 3 phone interaction tools (zero raw shell).
  - Supports `stdio` (Method C) and authenticated `streamable-http` (`BearerAuthMiddleware`) with ASGI middleware unwrapping in `build_hub_app` so `StreamableHTTPSessionManager` lifespan initializes cleanly alongside Hub routes.
- **Whitelisted `RootExecutor` & `LocalRootExecutor` + `AdbRootDriver`**:
  - Strictly enum-based `RootAction` commands (`SCREENCAP_PNG`, `SCREENRECORD_H264`, `DUMPSYS_TOP_ACTIVITY`, `INPUT_TAP`, `INPUT_SWIPE`, `INPUT_KEYEVENT`, `INPUT_ASCII_TEXT`, `SET_CLIPBOARD_TEXT`, `START_ACTIVITY_*`, `RESOLVE_LAUNCHER`, `LAUNCH_PACKAGE`).
  - **Android 16 + Magisk optimizations**: `stty -onlcr 2>/dev/null; screencap -p` avoids PTY `\r\n` corruption; display orientation caching saves ~100 ms per L1 capture (~400 ms steady-state on Sony XQ-FS72); launcher resolution uses `cmd package resolve-activity --brief` + `am start -n`.
- **Priority 1 — L2 Low-Latency Continuous Frame Stream** (`frame_stream.py`, `scrcpy_stream.py`):
  - Pluggable `FrameStreamProvider` + `MJPEGFrameExtractor` + `ScrcpyFrameStream` supporting video-only (`audio=false control=false`) `screenrecord` and `scrcpy-server` H.264 → `ffmpeg` MJPEG streaming with exponential-backoff reconnection and transparent L1 `root_screencap_pipe` fallback.
  - Real-hardware fixes verified on Sony XQ-FS72 (Android 16) + FFmpeg 7.1: 16-pixel AVC macroblock alignment (`compute_even_scaled_size`), `-probesize 32768 -analyzeduration 100000 -flags low_delay -fps_mode passthrough -strict unofficial -flush_packets 1` (avoiding FFmpeg 7's `-fflags nobuffer` Annex-B drop and limited-range `yuv420p` rejection), and zero-reencode passthrough for L2 JPEGs.
  - **Live Sony XQ-FS72 benchmark**: first frame **215.3 ms**, live inter-frame interval **10–15 ms**, in-stream `get_screen` **< 1 ms**, real `HOME` + `wait_for_screen_settle()` **57.6 ms** (`changed=True`), clean fallback on stream disconnect (`fallback_count=1`).
- **Priority 3 — On-Device Lightweight Daemon** (`daemon_server.py`, `LocalRootExecutor`, `deploy/start_on_device_daemon.sh`):
  - Full authenticated REST daemon matching every `/v1/*` endpoint in `OnDeviceDaemonDriver`, bound strictly to Tailscale IP with `validate_network_binding` + `BearerAuthMiddleware`, zero ADB port `5555` dependency, plus `jarvis daemon` CLI.
  - Verified live HTTP round-trip (`OnDeviceDaemonDriver ↔ daemon_server`) + execution-side `SafetyGuard` against real Sony XQ-FS72.

### B. Multi-Provider Brain & Dynamic Model Selection
- **Model Catalog & Registry** (`config/models.yaml`, `src/jarvis/brain/model_registry.py`):
  - Supports **OpenRouter** (presets + **any arbitrary OpenRouter model slug** `openrouter:<provider/model>` + cached live vision catalog lookup `GET /api/openrouter/models`), **Direct Gemini API** (`GeminiDirectVLMProvider` using modern Interactions API v1 with `gemini-helium`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-3.5-flash-lite`), **OpenAI Codex CLI** (`CodexCliRunner` via `codex exec --skip-git-repo-check --sandbox read-only --ephemeral -o <tmp> -`), and **Google Antigravity CLI** (`AgyCliRunner`).
  - API keys stay strictly server-side; selected model & custom OpenRouter slugs persist in `.jarvis_model_state.json`.
- **Session Hub & Live Sync** (`src/jarvis/hub/`):
  - `GET /api/models`, `POST /api/model` (preset or `{"provider": "openrouter", "custom_model": "..."}`), `GET /api/openrouter/models`, `POST /api/voice` (audio transcription fallback), and WebSocket `select_model` / `model_changed` / `capture_visibility` real-time broadcasts.
  - `hub_worker.py` dynamically routes each incoming instruction via `FastPathRouter` or the currently selected model profile.

### C. Priority 2 — Native Android Floating Overlay APK (`android-overlay/`)
- Package: `com.jarvis.overlay` (`minSdk 29`, `targetSdk 35`, minimal permissions only: **zero Accessibility, zero Root, zero MediaProjection**).
- Pure JVM `UrlTokenParser` + unit tests (`UrlTokenParserTest.kt`): auto-splits `?token=...` links in **both** URL and Token fields and strips accidental `token=` / `?token=` / `Bearer ` / `JARVIS_MCP_AUTH_TOKEN=` prefixes.
- Built-in **"测试连接 (GET /api/snapshot)"** button (verified live over Tailscale showing `✅ 连接成功`).
- Inline collapsible **Model Picker** inside `OverlayService.kt` (no `AlertDialog` inside Service) with **OpenRouter arbitrary ID input + live vision catalog search (`使用` / `搜库`)**.
- Zero-new-permission `MediaRecorder` fallback to `POST /api/voice` on devices lacking Google `SpeechRecognizer`.
- Fixed WebSocket startup race (`060dbd8`): removed duplicate `connectHub()` from `onCreate()` and guarded all `WebSocketListener` callbacks against stale/closed sockets so old close ACKs never overwrite active green connections with `连接关闭`.
- Release R8 code & resource shrinking (`proguard-rules.pro`) shrinks APK from 24.65 MB Debug down to **1.94 MB** Release.

---

## 2. Known Real-World Gotchas (Live-Diagnosed & Documented)
1. **Codex CLI Headless MCP Tool Approval (legacy VPS only, not Termux)**:
   - `codex exec` runs non-interactively and blocks write/side-effect MCP tools by default (`"当前无法获取手机操作授权"`).
   - Fix: In `~/.codex/config.toml`, add `default_tools_approval_mode = "approve"` and `required = true` under `[mcp_servers.jarvis-android]`, and use `bearer_token_env_var = "JARVIS_MCP_AUTH_TOKEN"` (inherited automatically from `.env` by `jarvis.service`).
2. **Codex CLI Requires Node.js 20+ on Ubuntu 22.04**:
   - Ubuntu 22.04 default `apt` ships Node 12 (fails with ESM top-level `await` `SyntaxError`).
   - Upgrading to NodeSource Node 22 requires removing conflicting `libnode-dev libnode72 nodejs-doc` first, and cleaning any stale `/usr/local/bin/codex` + `/usr/local/lib/node_modules/@openai/codex` before reinstalling with `npm install -g @openai/codex@latest --include=optional`.
3. **Antigravity CLI (`agy`) on Headless Linux VPS**:
   - **Region check**: Google API rejects unsupported egress IP regions with `FAILED_PRECONDITION (code 400): User location is not supported for the API use`. Run `agy` only on a host in a Google-supported region; on other VPS hosts, switch to OpenRouter or Codex while keeping `agy` configured for future migration.
   - **`systemd` Keyring**: In non-SSH `systemd` services without `org.freedesktop.secrets`, `agy` may fail to load OAuth keyring tokens; configure supported headless auth or OS keyring when deploying `agy` on a supported-region server.
4. **Unicode Input on Android**: Legacy ADB/VPS uses `cmd clipboard set text` on supported ROMs; local Termux requires capsule 0.5.2 or later (see above).

---

## 3. Optional Future Enhancements
1. Deploy [deploy/start_on_device_daemon.sh](deploy/start_on_device_daemon.sh) inside Termux (after `pkg install python python-pillow`) on Sony XQ-FS72 to retire wireless ADB port `5555` permanently.
2. Add optional signing config (via local untracked `keystore.properties`) in `android-overlay/app/build.gradle.kts` to sideload the 1.94 MB R8 release APK directly.
3. Benchmark L2 `JARVIS_FRAME_STREAM_MODE=screenrecord` over Tailscale on VPS once `ffmpeg` is installed on the VPS (`sudo apt install -y ffmpeg`).
