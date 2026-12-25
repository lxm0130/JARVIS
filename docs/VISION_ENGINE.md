# JARVIS · Termux 智能混合视觉引擎与胶囊设置页

> 本文档记录 Termux 手机独立模式下的智能混合视觉引擎（后端执行层、Hub 代理热配置接口、Android 胶囊 `v0.5.0`「视觉引擎」设置页）的实现细节、安全红线与实机验证统计。

---

## 一、后端执行层与智能混合视觉引擎

### 1. 架构与安全约束
- **链路不变**：胶囊 → 本机 Hub / Agent (`127.0.0.1:8765`) → 既有 11 个 MCP 原子工具 → `OnDeviceDaemonDriver` → 本机执行端 (`127.0.0.1:9009`)。
- **按需触发、零后台常驻录屏**：仅在调用 `get_screen` 或 `wait_for_screen_settle` 时产生视觉需求；读取前台（`get_foreground`）和普通导航/按键操作不启动视频流。不新增 MCP 工具，不向模型暴露任何系统命令或原始 Shell。
- **最小权限不变**：`android-overlay/` 仍保持零 Root、零无障碍、零系统录屏（MediaProjection）权限；不修改全局调试属性，不降级 SELinux（保持 `Enforcing`）。

### 2. 配置入口与三种模式
- 配置流向：`src/jarvis/config.py` → `src/jarvis/cli.py:daemon` → `src/jarvis/executor/daemon_server.py`（结合本机 `.phone-vision.json` 原子持久化）。
- 原有 VPS/ADB 链路使用的 `JARVIS_FRAME_STREAM_MODE` 保持不变；手机端本机执行守护进程使用 `JARVIS_VISION_MODE`（老安装未修改时默认 `snapshot`）。
- 依赖安装：在 Termux 运行 `bash deploy/termux.sh vision-install` 安装 `ffmpeg`，既可在 `~/.local/state/jarvis/.env` 配置环境变量，也可直接在胶囊 `0.5.0+`「视觉引擎」设置页热修改。

| 模式 (`JARVIS_VISION_MODE`) | 行为说明 |
|---|---|
| `snapshot`（省电截图） | 仅使用原 L1 `root_screencap_pipe`，不挂载视频流提供器 |
| `hybrid`（智能混合） | 首次单次请求走 L1；在 `JARVIS_VISION_BURST_SECONDS`（默认 `3` s）内再次请求，或调用 `wait_for_screen_settle` 时按需启动 L2；最后一次需求结束后空闲 `JARVIS_VISION_IDLE_SECONDS`（默认 `10` s）自动关闭并清理历史 |
| `stream`（按需高性能） | 首次视觉需求即启动 L2，同样在空闲 `JARVIS_VISION_IDLE_SECONDS` 后自动停流，进程启动时不后台常驻录屏 |

支持的参数项（环境变量 / `.phone-vision.json`）：
- `JARVIS_VISION_MODE`：`snapshot` | `hybrid` | `stream`（推荐 `hybrid`，老安装默认 `snapshot`）
- `JARVIS_STREAM_MAX_FPS`：`1`–`60`（默认 `15` FPS，应用层进解码采样上限）
- `JARVIS_SCREEN_MAX_DIM`：`256`–`4096`（默认 `1280` px，L2 H.264 另按 16 px AVC 宏块对齐）
- `JARVIS_SCREEN_QUALITY`：`30`–`95`（默认 `80`，用于 L1 JPEG 压缩）
- `JARVIS_VISION_KEYFRAME_FILTER`：`true` | `false`（默认 `true`，应用层智能关键帧去重开关）
- `JARVIS_VISION_KEYFRAME_DIFF`：`0`–`64`（默认 `3`，**已与 `LoopGuard` 的停滞检测阈值 `JARVIS_MIN_DHASH_DIFF` 解耦**）
- `JARVIS_VISION_IDLE_SECONDS`：`1`–`120`（默认 `10` 秒）
- `JARVIS_VISION_BURST_SECONDS`：`0.1`–`30`（默认 `3` 秒）
- `JARVIS_FFMPEG_PATH`：解码器路径（仅环境变量配置，**不向客户端配置 API 暴露**）

### 3. 核心实现细节
- **按需调度与热重载（`src/jarvis/executor/mobile_vision.py`、`src/jarvis/executor/vision_config.py`）**：
  - `MobileVisionDriver` 管理并发视觉请求计数与空闲定时器；`start()` 不预启采集。
  - 冷启动时不阻塞等待 L2 首帧，冷启动期间可先返回 L1；当 `ffmpeg` 不存在、流断开或最近帧超过 `650 ms`（`stream_stale_after_sec=0.65`）时自动无缝回退 L1（安全保底，不可关闭）。
  - 空闲停流时重置缓存的显示方向（`_cached_display = None`），避免空闲期间旋转屏幕导致尺寸缓存过期。
  - `VisionEngineConfig`（Pydantic `extra="forbid"`）严格校验枚举与数值范围，拒绝布尔充当数字、未知字段、路径与命令字符串；热切换前等待在途原子操作完成，失败自动回滚旧配置。
- **白名单 Root 视频管道与收尾（`src/jarvis/executor/root_executor.py`）**：
  - `RootAction.LOCAL_VIDEO_PIPE` 使用固定 Root 监管命令启动并仅管理其自有子进程 `$child`：`stdin` 仅用于传递 `stop\n`/EOF 信号，绝不接受外部 PID、路径、命令或通用 `kill`；`read -r -t <time_limit>` 与 `--time-limit <time_limit>`（默认 `15` 秒）严格同步；停止或超时后先发 `SIGINT`，若 `1` 秒内未退出则升级 `SIGKILL` 并 `wait`，确保零孤儿进程。
- **H.264 → MJPEG 采样与末尾静止帧补刷（`src/jarvis/executor/scrcpy_stream.py`）**：
  - 复用 `screenrecord --output-format=h264` → `ffmpeg` → MJPEG 内存管道，不生成视频文件、不采集音频、不向模型推送连续视频流。
  - `sample_mjpeg=True` 时按单调时钟限制进入 Pillow 的帧率；同块多帧取最新帧，并在限频窗口内保留最新待刷帧（trailing-edge coalescing），保证动画/滚动刚停下的最后一帧静止画面不会丢失。
  - 停流时同步关闭 `ffmpeg` `stdin` 并以 `0.4 s` 宽限回收无状态解码器，消除空闲停流尾延迟。
- **应用层智能关键帧筛选与 60 秒滚动统计（`src/jarvis/executor/frame_stream.py`）**：
  - 「关键帧」指**应用层帧筛选**，不是 H.264/AVC 的 I 帧。首帧、旋转或尺寸变化、相对上次保留帧的 `dHash` 距离 ≥ `keyframe_diff`、或达到 `400 ms` 心跳间隔时放行；其余重复帧计入 `duplicates`，不写历史、不唤醒等待者。
  - 同步记录近 60 秒滚动关键帧/去重数（`recent_keyframes_1m`、`recent_duplicates_1m`）、上次有效帧年龄（`last_frame_age_ms`）与精确降级原因（`missing_ffmpeg` / `stream_disconnected` / `frame_stale` / `cold_start`）。
  - **局限性说明**：`dHash` 可能漏掉微小文字、光标或局部红点变化；关键帧过滤降低的是本机解码与缓冲写入开销，不等同于减少云端 VLM 调用次数；严禁将去重计数当作动作已生效的证据。

---

## 二、胶囊应用「视觉引擎」设置页（已在 `v0.5.0` 实现）

### 1. 受限代理接口与安全边界
- **禁止胶囊直连 9009**：胶囊仅通过本机 Hub（`127.0.0.1:8765`，Bearer `JARVIS_MCP_AUTH_TOKEN`）访问下列脱敏接口，绝不接触 `9009` 或 `JARVIS_DAEMON_TOKEN`；**不新增 MCP 工具**（维持严格 11 工具）。
- **Hub 代理接口（`src/jarvis/hub/web.py` ↔ `OnDeviceDaemonDriver` ↔ `daemon_server.py`）**：
  - `GET /api/vision`（代理 `GET /v1/vision`）：返回 `mode`、`actual_source`（`L1` / `L2` / `idle` / `degraded` / `unknown`）、`available`、`started`、`live`、`last_frame_age_ms`、`recent_keyframes_1m`、`recent_duplicates_1m`、`keyframes`、`duplicates`、`fallback`、`degrade_reason`、`fallback_always_on: true`、`config` 与 `editable`。后端不可达时诚实返回 `unknown`，绝不以连接成功冒充正常出帧。
  - `POST /api/vision/config`（代理 `POST /v1/vision/config`）：仅限本机 Termux 回环（`phone_keys=true` 且 `127.0.0.1` + Header Bearer）；远程 VPS 访问返回 `403` 只读拒绝；严格校验并拒绝未知字段（`400`），等待在途操作结束，支持从初始 `snapshot` (`AdbRootDriver`) 无重启热升级至 `hybrid`/`stream` (`MobileVisionDriver`)，原子持久化到 `~/.local/state/jarvis/.phone-vision.json`（权限 `600`，不触碰 `.env` 密钥），失败自动回滚。
  - `POST /api/vision/stop`（代理 `POST /v1/vision/stop`）：立即停止当前活跃的 L2 视频流采集并释放 `screenrecord` / `ffmpeg`。
  - `POST /api/vision/reset`（代理 `POST /v1/vision/reset`）：一键恢复推荐默认值（`hybrid` / `15 FPS` / `1280 px` / `80%` / 关键帧过滤开启 / 阈值 `3` / 空闲 `10 s` / 突发窗口 `3 s`）。

### 2. Android 胶囊 UI（`android-overlay/` `v0.5.0`）
- 新增文件：[VisionEngineModels.kt](file:///d:/Project/JARVIS/android-overlay/app/src/main/kotlin/com/jarvis/overlay/VisionEngineModels.kt)、[VisionEngineScreen.kt](file:///d:/Project/JARVIS/android-overlay/app/src/main/kotlin/com/jarvis/overlay/VisionEngineScreen.kt) 及 JVM 单测 [VisionEngineModelsTest.kt](file:///d:/Project/JARVIS/android-overlay/app/src/test/kotlin/com/jarvis/overlay/VisionEngineModelsTest.kt)；在 [MainActivity.kt](file:///d:/Project/JARVIS/android-overlay/app/src/main/kotlin/com/jarvis/overlay/MainActivity.kt)「胶囊」首页提供「视觉引擎 ↗」入口。
- 顶部状态卡展示配置模式与当前实际来源、活跃采集提示、上次有效帧年龄、近 1 分钟及累计关键帧/去重/回退计数、降级说明与「立即停止当前采集」按钮；连接远程 VPS 时自动进入只读模式（禁用编辑控件并展示只读说明）。
- 参数区提供三档模式切换、采样帧率上限（`15 FPS`）、分辨率最大长边（`1280 px`）、L1 图片质量（`80%`）、智能关键帧过滤开关及独立 dHash 阈值（`3`）、空闲自动关闭（`10 s`）、突发触发窗口（`3 s`）与锁定的「断流自动回退 L1：始终开启」条目，底部提供「保存并热生效」与「恢复推荐默认」。

---

## 三、真机实测统计（仅统计数据，未保存或上传任何画面）
- **测试环境**：Sony XQ-FS72（Android 16 / API 36，1080×2340，Magisk Root，`SELinux=Enforcing`），真实非 Root Termux 用户（`u0_a923`），Termux `ffmpeg 9.1`，仅在非敏感的「系统设置（`com.android.settings/.Settings`）」页面进行。
- **L2 智能混合视觉引擎实测（单机单轮样本，非全机型性能承诺）**：
  - **启动零常驻**：`driver.start()` 后 `started=false`、`live=false`，设备上 `screenrecord=0`、`ffmpeg=0`。
  - **首帧与按需触发**：首次 `get_screen` 走 L1 `root_screencap_pipe`（**261.4 ms**，`591×1280`，`started=false`，`fallback=0`）；3 秒内第二次请求触发 L2 启动并先以 L1 返回（**210.6 ms**），随后切入 `screenrecord_h264`。
  - **静止画面与超时回退**：L2 流内未缓存取帧 **0.1–62.7 ms**，缓存取帧 **0.0–0.1 ms**；静止超过 `650 ms` 无新帧时自动回退 L1（**283.6 ms**），新帧到达后自动恢复 L2。
  - **17.38 秒连续滚动（跨 15 秒分段重连）**：24 次轻柔滑动、32 次 `get_screen` 全部命中 `screenrecord_h264`（L1 回退 `0` 次），L2 耗时 **P50 = 12.9 ms / P95 = 61.2 ms**（范围 `0.0–66.7 ms`）；`wait_for_screen_settle()` 7/8 次检出变化并稳定返回（**120.5–356.4 ms**）；跨 15 秒段尾自动重连 1 次（`provider_reconnects=1`，`last_error=""`）；期间采样解码 `248` 帧，关键帧放行 `127` 帧、智能去重丢弃 `121` 帧（约 **48.8%** 去重；首轮较慢滚动样本达 **68.1%**）。
  - **空闲自动关闭与进程清零**：停止请求等待 `11.2 s`（跨 `10 s` 空闲阈值）后，`started=false`、`live=false`、`latest=None`，设备上 **`screenrecord=0`、`ffmpeg=0`**，`SELinux` 保持 `Enforcing`。

---

## 四、后续接手验证清单
1. 每次改动后运行：`ruff check src tests tools`、`pytest -v`（当前基线 75 项），以及 `android-overlay` 的 `testDebugUnitTest`、`assembleDebug`、`assembleRelease`。
2. 后续如做边界压测（仅在无敏感内容的授权亮屏页记录统计数据，不保存或上传画面），重点补充：熄屏/亮屏切换、横竖屏旋转、长时间多步真实任务耗电与温升统计。
