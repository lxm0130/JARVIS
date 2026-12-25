# JARVIS · Termux 智能混合视觉引擎（实现与胶囊设置页设计）

> 本文档供后续开发与接手的 AI 智能体阅读。请严格区分 **「一、已实现功能（Termux 后端与执行层）」** 与 **「二、设计构想（胶囊应用视觉引擎设置页，尚未实现）」**。

---

## 一、已实现功能（Termux 独立部署后端与执行层）

### 1. 架构与安全约束
- **链路不变**：胶囊 → 本机 Hub / Agent (`127.0.0.1:8765`) → 既有 11 个 MCP 原子工具 → `OnDeviceDaemonDriver` → 本机执行端 (`127.0.0.1:9009`)。
- **按需触发、零后台常驻录屏**：仅在调用 `get_screen` 或 `wait_for_screen_settle` 时产生视觉需求；读取前台（`get_foreground`）和普通导航/按键操作不启动视频流。不新增 MCP 工具，不向模型暴露任何系统命令或原始 Shell。
- **最小权限不变**：`android-overlay/` 仍保持零 Root、零无障碍、零系统录屏（MediaProjection）权限；不修改全局调试属性，不降级 SELinux（保持 `Enforcing`）。

### 2. 配置入口与三种模式
- 配置流向：`src/jarvis/config.py` → `src/jarvis/cli.py:daemon` → `src/jarvis/executor/daemon_server.py:create_local_driver`。
- 原有 VPS/ADB 链路使用的 `JARVIS_FRAME_STREAM_MODE` 保持不变；手机端本机执行守护进程使用 `JARVIS_VISION_MODE`（默认 `snapshot`，老安装升级后默认行为不变）。
- 依赖安装：在 Termux 运行 `bash deploy/termux.sh vision-install` 安装 `ffmpeg`，再在 `~/.local/state/jarvis/.env` 设置环境变量并执行 `bash deploy/termux.sh restart`。

| 模式 (`JARVIS_VISION_MODE`) | 行为说明 |
|---|---|
| `snapshot`（默认） | 仅使用原 L1 `root_screencap_pipe`，不挂载视频流提供器 |
| `hybrid`（智能混合） | 首次单次请求走 L1；在 `JARVIS_VISION_BURST_SECONDS`（默认 `3` s）内再次请求，或调用 `wait_for_screen_settle` 时按需启动 L2；最后一次需求结束后空闲 `JARVIS_VISION_IDLE_SECONDS`（默认 `10` s）自动关闭并清理历史 |
| `stream`（按需高性能） | 首次视觉需求即启动 L2，同样在空闲 `JARVIS_VISION_IDLE_SECONDS` 后自动停流，进程启动时不后台常驻录屏 |

已接入的环境变量（均可通过 `~/.local/state/jarvis/.env` 配置）：
- `JARVIS_VISION_MODE`：`snapshot` | `hybrid` | `stream`（默认 `snapshot`）
- `JARVIS_VISION_KEYFRAME_FILTER`：`true` | `false`（默认 `true`，控制应用层智能关键帧去重开关）
- `JARVIS_VISION_IDLE_SECONDS`：`1`–`120`（默认 `10` 秒）
- `JARVIS_VISION_BURST_SECONDS`：`0.1`–`30`（默认 `3` 秒）
- `JARVIS_STREAM_MAX_FPS`：`1`–`60`（默认 `15` FPS，限制进入 Pillow 解码的应用层采样上限）
- `JARVIS_SCREEN_MAX_DIM`：`256`–`4096`（默认 `1280` px，L2 H.264 另按 16 px AVC 宏块对齐）
- `JARVIS_SCREEN_QUALITY`：`30`–`95`（默认 `80`，用于 L1 JPEG 压缩）
- `JARVIS_MIN_DHASH_DIFF`：`0`–`64`（默认 `3`，用于关键帧去重与界面变化判定）
- `JARVIS_FFMPEG_PATH`：解码器路径（默认 `ffmpeg`）

### 3. 核心实现细节
- **按需调度与空闲停流（`src/jarvis/executor/mobile_vision.py`）**：
  - `MobileVisionDriver` 管理并发视觉请求计数与空闲定时器；`start()` 不预启采集。
  - 冷启动时不阻塞等待 L2 首帧，冷启动期间可先返回 L1；当 `ffmpeg` 不存在、流断开或最近帧超过 `650 ms`（`stream_stale_after_sec=0.65`）时自动无缝回退 L1。
  - 空闲停流时重置缓存的显示方向（`_cached_display = None`），避免空闲期间旋转屏幕导致尺寸缓存过期。
  - 9009 鉴权接口 `GET /v1/health` 的 `vision` 字段返回脱敏状态：`mode`、`available`、`started`、`live`、`keyframe_filter`、`keyframes`、`duplicates`、`fallback`（`snapshot` 模式仅返回 `{"mode": "snapshot"}`）。注意：`started` 不等于已出帧，`available` 仅表示检测到解码器并挂载了提供器。
- **白名单 Root 视频管道与收尾（`src/jarvis/executor/root_executor.py`）**：
  - 通过固定白名单 `RootAction.DISPLAY_SIZE` / `DISPLAY_INPUT` 查询显示尺寸与方向。
  - 普通 Termux UID 无法直接向 Root 启动的 `screenrecord` 发信号。`RootAction.LOCAL_VIDEO_PIPE` 使用固定 Root 监管命令启动并仅管理其自有子进程 `$child`：`stdin` 仅用于传递 `stop\n`/EOF 信号，绝不接受外部 PID、路径、命令或通用 `kill`；`read -r -t <time_limit>` 与 `--time-limit <time_limit>`（默认 `15` 秒）严格同步；收到停止信号或超时后先发 `SIGINT`，若 `1` 秒内未退出则升级 `SIGKILL` 并 `wait`，确保零孤儿进程。单段结束后如有持续需求，由提供器自动重连，段间允许透明回退 L1。
- **H.264 → MJPEG 采样与末尾静止帧补刷（`src/jarvis/executor/scrcpy_stream.py`）**：
  - 复用 `screenrecord --output-format=h264` → `ffmpeg` → MJPEG 内存管道，不生成视频文件、不采集音频、不向模型推送连续视频流。
  - 手机端启用 `sample_mjpeg=True` 时，按单调时钟将进入 Pillow 解码的帧率限制在 `JARVIS_STREAM_MAX_FPS` 以内；同一数据块内多帧取最新帧，并在限频窗口内保留最新待刷帧（trailing-edge coalescing），确保动画或滚动刚停下的**最后一帧静止画面**不会因限频丢失。
  - 停流时同步关闭 `ffmpeg` `stdin` 并缩短无状态解码器退出宽限（`0.4 s` 后 `kill`），避免空闲回收延迟。
- **应用层智能关键帧筛选（`src/jarvis/executor/frame_stream.py`）**：
  - 此处「关键帧」指**应用层帧筛选**，不是 H.264/AVC 的 I 帧。
  - 当 `vision_keyframe_filter=True`（默认）时：首帧、屏幕旋转或缩放尺寸变化、相对上次保留帧的 `dHash` 汉明距离 ≥ `min_dhash_diff`、或距上次保留帧达到 `400 ms` 心跳间隔时放行并写入环形缓冲；其余重复帧计入 `duplicates`，不写历史、不唤醒等待者。心跳仅放行真实到达的帧，不合成伪造画面。
  - `FrameStreamBuffer` 已将按需模式（`on_demand=True`）与关键帧开关解耦，关闭关键帧过滤（`JARVIS_VISION_KEYFRAME_FILTER=false`）时仍保留空闲清历史与首帧 L1 不误计 `fallback` 的语义。
  - **局限性说明**：`dHash` 可能漏掉微小文字、光标或局部红点变化；关键帧过滤降低的是本机解码与缓冲写入开销，不等同于减少云端 VLM 调用次数；严禁将去重计数当作动作已生效的证据。

### 4. 真机实测统计（仅统计数据，未保存或上传任何画面）
- **测试环境**：Sony XQ-FS72（Android 16 / API 36，1080×2340，Magisk Root，`SELinux=Enforcing`），真实非 Root Termux 用户（`u0_a923`），Termux `ffmpeg 9.1`，仅在非敏感的「系统设置（`com.android.settings/.Settings`）」页面进行。
- **配置参数**：`hybrid` 模式、`15 FPS`、`1280 px`、`质量 80`、`关键帧过滤开启`、`min_dhash_diff=3`、`burst=3 s`、`idle=10 s`。
- **实测结果（单机单轮样本，非全机型性能承诺）**：
  - **启动零常驻**：`driver.start()` 后 `started=false`、`live=false`，设备上 `screenrecord=0`、`ffmpeg=0`。
  - **首帧与按需触发**：首次 `get_screen` 走 L1 `root_screencap_pipe`（**261.4 ms**，`591×1280`，`started=false`，`fallback=0`）；3 秒内第二次请求触发 L2 启动并先以 L1 返回（**210.6 ms**），随后切入 `screenrecord_h264`。
  - **静止画面与超时回退**：L2 流内未缓存取帧 **0.1–62.7 ms**，缓存取帧 **0.0–0.1 ms**；静止超过 `650 ms` 无新帧时自动回退 L1（**283.6 ms**），新帧到达后自动恢复 L2。
  - **17.38 秒连续滚动（跨 15 秒分段重连）**：24 次轻柔滑动、32 次 `get_screen` 全部命中 `screenrecord_h264`（L1 回退 `0` 次），L2 耗时 **P50 = 12.9 ms / P95 = 61.2 ms**（范围 `0.0–66.7 ms`）；`wait_for_screen_settle()` 7/8 次检出变化并稳定返回（**120.5–356.4 ms**）；跨 15 秒段尾自动重连 1 次（`provider_reconnects=1`，`last_error=""`）；期间采样解码 `248` 帧，关键帧放行 `127` 帧、智能去重丢弃 `121` 帧（滚动场景约 **48.8%** 去重，较慢/偏静止滚动首轮样本达 **68.1%**）。
  - **空闲自动关闭与进程清零**：停止请求等待 `11.2 s`（跨 `10 s` 空闲阈值）后，`started=false`、`live=false`、`latest=None`，设备上 **`screenrecord=0`、`ffmpeg=0`**，无任何残留进程，`SELinux` 保持 `Enforcing`。

---

## 二、设计构想：胶囊应用「视觉引擎」设置页（下一阶段规划，尚未实现）

> ⚠️ **状态说明**：本节为产品与交互**设计想法**，**尚未在 `android-overlay/` 中实现代码**。写入仓库以便后续接手的智能体直接理解目标交互与安全边界，避免偏离架构红线。

### 1. 入口与状态展示（规划）
- **建议入口**：基于现有 `MainActivity.kt` 顶部三标签（`胶囊` / `模型` / `连接`），在「胶囊」首页增加「视觉引擎」入口卡片，点击进入独立的 Jetpack Compose 设置子页（建议新增文件位于 `android-overlay/app/src/main/kotlin/com/jarvis/overlay/`）。
- **顶部实时状态卡（规划）**：
  - 显示「配置模式 / 当前实际运行来源（`L1 截图` / `L2 视频流` / `空闲待机` / `已降级回退`）」。
  - 展示脱敏运行指标：上次有效帧年龄、近阶段关键帧数与去重丢弃量、当前降级原因（如 `缺少 ffmpeg` / `流断开` / `帧超时`）。
  - 无法获取状态数据时必须显示「未知」，**禁止以 WebSocket `connected` 冒充视觉采集正常出帧**。

### 2. 控件与推荐默认值示例（设计想法）

| 设置项 | 示例默认值 | 对应后端参数 / 后续开发说明 |
|---|---|---|
| 视觉引擎模式 | `智能混合 (hybrid)`（老安装默认保留 `snapshot`） | `JARVIS_VISION_MODE`：`省电截图 (snapshot)` / `智能混合 (hybrid)` / `按需高性能 (stream)` |
| 采样帧率上限 | **`15 FPS`** | `JARVIS_STREAM_MAX_FPS`（`1`–`60`），仅限应用层采样上限，非硬件编码帧率 |
| 分辨率最大长边 | **`1280 px`** | `JARVIS_SCREEN_MAX_DIM`（`256`–`4096`），L2 H.264 另按 16 px 宏块对齐 |
| 图片质量 | **`80%`** | `JARVIS_SCREEN_QUALITY`（`30`–`95`），当前作用于 L1 JPEG；L2 的 FFmpeg MJPEG `-q:v` 为量化等级，并非百分比 |
| 智能关键帧过滤 | **`开启`** | `JARVIS_VISION_KEYFRAME_FILTER`（`true`/`false`）；配套变化阈值 `JARVIS_MIN_DHASH_DIFF`（默认 `3`，`0`–`64`，当前与 `LoopGuard` 停滞检测共用，UI 上线前应拆分为独立参数） |
| 空闲自动关闭 | **`10 秒`** | `JARVIS_VISION_IDLE_SECONDS`（`1`–`120` s），配套突发触发窗口 `JARVIS_VISION_BURST_SECONDS`（默认 `3` s） |
| 断流自动回退 | **`始终开启`** | 安全保底策略，UI 仅作状态说明，**不提供关闭安全回退的开关** |

### 3. 安全边界与配置生效规则（规划）
- **禁止直连 9009**：胶囊只能通过本机 Hub（`127.0.0.1:8765`，Bearer 鉴权）访问后续新增的受限视觉配置/指标 REST 接口，**严禁**胶囊直连 daemon `9009` 或获取 `JARVIS_DAEMON_TOKEN`。
- **不扩权、不增 MCP 工具**：不新增 MCP 工具，不给 APK 添加 Root / 无障碍 / 录屏权限。
- **服务端强校验与原子热更新**：服务端严格校验枚举、数值范围并拒绝命令字符串、路径及未知字段；应用变更前等待当前原子动作结束，原子写盘保存，热切换失败自动回滚并保留旧配置。
- **远程模式只读**：当胶囊连接远程 VPS Hub 时，视觉引擎页默认只读展示，不允许远程修改本机采集参数。
- **用户可控性**：设置页提供「恢复默认」「立即停止当前采集」按钮，并在采集活跃时给出清晰可见的视觉状态指示。

---

## 三、后续接手验证清单

1. 每次改动后运行：`ruff check src tests tools`、`pytest -v`（当前基线 72 项），以及 `android-overlay` 的 `testDebugUnitTest`、`assembleDebug`、`assembleRelease`。
2. 如需继续做真机边界压测，仅在无敏感内容的授权亮屏页面记录统计字段（不保存或上传图像、令牌或完整响应体），重点覆盖：熄屏/亮屏切换、横竖屏旋转、缺少 `ffmpeg`、并发指令与手机端急停（Abort）交互。
3. 在对外做出性能或省电承诺前，需采集多轮 P50/P95、耗电、温升及误滤率数据；历史上桌面 PC/ADB 的 L2 数据不能直接套用于手机端。
4. 落地「胶囊视觉引擎设置页」前，先将关键帧过滤阈值与 `LoopGuard` 的 `min_dhash_diff` 停滞检测阈值解耦，再补齐 Hub 受限 REST 接口与对应单测。
