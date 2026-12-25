# AGENTS.md — JARVIS Project Rules & Agent Handoff Guide

This file provides authoritative engineering rules and context for any AI coding agent continuing work on **JARVIS** (`https://github.com/lxm0130/JARVIS`).

For the full status snapshot, live hardware benchmarks, and operational gotchas, read [docs/HANDOFF.md](docs/HANDOFF.md).

---

## 1. Non-Negotiable Architecture & Security Invariants
1. **Strict Execution/Brain Decoupling**:
   - The MCP Server (`src/jarvis/mcp_server/server.py`) MUST ONLY expose the 11 atomic Android & Session Hub tools (`get_screen`, `wait_for_screen_settle`, `get_foreground`, `tap`, `swipe`, `input_text`, `keyevent`, `start_activity`, `get_user_messages`, `reply_to_user`, `request_phone_approval`).
   - **NEVER** expose arbitrary shell execution or raw `su -c` string concatenation to LLMs.
2. **Whitelisted RootAdapter Only**:
   - All privileged Android commands MUST go through `RootExecutor` / `LocalRootExecutor` (`src/jarvis/executor/root_executor.py`) via `RootAction` enum + strict parameter validation/regexes.
3. **Device Stealth & Environment Hygiene**:
   - **NEVER** modify global Android debug properties (`ro.debuggable`, `persist.*`), **NEVER** downgrade SELinux (`setenforce 0`), and **NEVER** add closed-source APKs or AccessibilityService / Root / MediaProjection permissions to `android-overlay/`.
4. **Execution-Layer Hard Guardrails**:
   - Sensitive operations (payments, transfers, deletions, uninstall, permission dialogs, external messages) MUST remain intercepted in `SafetyGuard` (`src/jarvis/security/guard.py`) on the execution side with one-time action-bound `approval_id` tokens.
   - Keep coordinate bounds validation (`CoordinateMapper`), `keyevent` allowlist, `max_steps`, and `dHash` deadlock breaking intact.
5. **No Secrets in Git or Client Payloads**:
   - Never commit `.env`, `.daemon_token`, `.jarvis_model_state.json`, API keys, Bearer tokens, screenshots (`captures/`), logs (`logs/`), `.venv/`, or compiled APKs.
   - `ModelRegistry.list_public_info()` and Hub APIs MUST ONLY return sanitized metadata (`ModelProfileInfo`), never API keys.
   - Keep Linux scripts (`deploy/*.sh`, `deploy/*.service`) in LF (`\n`) line endings (`.gitattributes` enforces this).

---

## 2. Verification Commands (Must Pass Before Pushing)
```powershell
# Python lint & offline Mock/Dry-run unit tests (75 tests)
ruff check src tests tools
pytest -v

# Android Overlay unit tests + Debug & Release (R8) APK builds (requires JDK 21 + Android SDK 35)
cd android-overlay
./gradlew testDebugUnitTest assembleDebug assembleRelease
```

---

## 3. Repository Map
- `config/` — `safety_policy.yaml` (execution guardrails) and `models.yaml` (sanitized multi-provider model catalog).
- `src/jarvis/executor/` — `DeviceDriver` ABC, `CoordinateMapper`, `RootExecutor` & `LocalRootExecutor` (whitelisted `su` + `LOCAL_VIDEO_PIPE`), `FrameStreamBuffer` (L1/L2 changed-frame settle + smart keyframe filter + 60s telemetry), `ScrcpyFrameStream` + `MJPEGFrameExtractor` (L2 H.264→MJPEG stream with trailing-edge sampling & L1 fallback), `MobileVisionDriver` & `vision_config.py` (on-demand Termux hybrid vision with hot-reconfigure & `.phone-vision.json` atomic persistence), `AdbRootDriver`, `MockDriver`, `OnDeviceDaemonDriver`, and `daemon_server.py` (authenticated on-device REST server).
- `src/jarvis/security/` — `SafetyGuard` (`config/safety_policy.yaml` + one-time `approval_id`), `LoopGuard` (`dHash` diff + step limit + deadlock breaker).
- `src/jarvis/mcp_server/` — MCP SDK 2.x (`MCPServer`) supporting `stdio` (with embedded Phone Hub thread) and authenticated `streamable-http` (`BearerAuthMiddleware`).
- `src/jarvis/hub/` — Cross-event-loop-safe `SessionHub` + Starlette WebSocket/REST (`/api/snapshot`, `/api/models`, `/api/model`, `/api/openrouter/models`, `/api/voice`, `/ws`) + `VoiceTranscriber` + Mobile PWA (`src/jarvis/hub/static/index.html`) + stealth `capture_visibility` broadcast.
- `src/jarvis/brain/` — `AgentOrchestrator`, `FastPathRouter`, `OpenAICompatibleVLMProvider`, `GeminiDirectVLMProvider` (Interactions API v1), `GroundingProvider`, `ModelRegistry` (dynamic selection + arbitrary OpenRouter slugs + live vision catalog cache), `CodexCliRunner` (headless `codex exec`), `AgyCliRunner` (headless `agy -p`), and `hub_worker.py`.
- `android-overlay/` — Minimal open-source Kotlin floating capsule + bottom interaction sheet APK (`com.jarvis.overlay` `v0.5.0`, Release R8) with URL/Token auto-split, Test Connection, inline model picker + OpenRouter search, CLI login panel, Vision Engine settings screen (`VisionEngineScreen.kt`), and `/api/voice` fallback.
- `deploy/` — `termux.sh`, `standalone.py`, `TERMUX_DEPLOY_GUIDE.md`, `setup_vps.sh`, `start_on_device_daemon.sh`, `jarvis.service`, `VPS_DEPLOY_GUIDE.md`, `github-ci.yml.example`.
- `docs/` — `HANDOFF.md`, `VISION_ENGINE.md`, `DEBUGGING_GUIDE.md`.
- `tools/` — `adb_check.py`, `calibrate_coords.py`, `collect_logcat.py`, `cleanup_check.py`, `setup_github.ps1`.
- `tests/` — Full offline unit test suite (75 tests, zero device required).
