# Termux 独立部署：一台手机运行 JARVIS

适用：已 Root 的 Android 手机，使用原生 Termux。Agent、Hub、MCP 和设备执行端都在手机上，**不要求 VPS、ADB 或 Tailscale 常驻**。默认使用云端视觉模型，并非离线推理：任务文本和截图可能发给所选服务商。先用非敏感页面测试。原有 [VPS 模式](VPS_DEPLOY_GUIDE.md) 不变；不要让两套 Agent 同时操作同一台手机。

## 1. 首次安装

安装 [Termux](https://github.com/termux/termux-app) 并打开；需要自启时安装同一签名来源的 [Termux:Boot](https://github.com/termux/termux-boot#how-to-use) 并点开一次。以下命令均以普通 Termux 用户运行，不要在 Root shell、共享存储或 proot 中安装。

~~~bash
pkg install -y git
git clone https://github.com/lxm0130/JARVIS.git ~/JARVIS
cd ~/JARVIS
bash deploy/termux.sh install
~~~

如果已有源码目录，从 cd 开始。私有仓库需要先配置自己的 GitHub 访问权限。安装会使用 Termux 包管理器、PyPI 和 crates.io；首次可能需本机编译 Rust 扩展，建议接电、预留数 GB 空间并保持 Termux 在前台。重复安装保留已有配置。脚本不复制 VPS 的 .env，也不更改系统调试或 SELinux 设置。

## 2. 配置和启动

### 推荐：使用 Android 胶囊 0.2.0 或更高版本

首次配对请在手机 Termux 私下查看 Hub 令牌（不要分享输出或截图）：

~~~bash
grep '^JARVIS_MCP_AUTH_TOKEN=' ~/.local/state/jarvis/.env
~~~

启动服务后，在应用「连接 → 使用本机 Termux」中粘贴等号后面的值，点「测试并保存连接」。然后在「模型」中选平台、填写模型 ID 与 API Key、点「保存并使用」。下方列表可切换模型，悬浮面板也可切换。首次配对后无需编辑环境文件。若之前连接 VPS，回「胶囊」启动或重启悬浮服务，让连接生效。

- 仅手机独立模式的 127.0.0.1:8765 接收密钥。旧版服务需同时升级 deploy/standalone.py 与 src 并重启。远程模式仅选择服务器已经配置的模型。
- 支持 OpenRouter、OpenAI、Gemini、Qwen（百炼北京）及 DeepSeek 接口预留。使用模型供应商实际开放的 ID；纯文本模型不能看屏。保存成功不代表密钥有效或支持图像。
- 每个平台共享一枚 Key，留空沿用此前在应用保存的 Key。替换会影响该平台全部已保存模型。选择该平台并点「移除」可删除应用保存的配置，不会撤销供应商处的 Key，也不删除已有环境变量。
- Key 以明文存放于 Termux 私有目录 ~/.local/state/jarvis/.phone-providers.json（权限 600）。不是硬件加密；不要分享目录、备份到公开位置或运行不可信的 Termux 脚本。密钥不写入 APK 的偏好设置或模型列表。仅在确认本机服务可信时录入。

### 可选：手动设置环境变量

在手机本地用编辑器打开 **~/.local/state/jarvis/.env**（例如安装 nano 后执行下列命令）。不要把此文件、编辑器截图或 Token 发给他人。

~~~bash
nano ~/.local/state/jarvis/.env
~~~

- 安装自动生成两枚不同的随机 Token。只把 JARVIS_MCP_AUTH_TOKEN 的值填入悬浮胶囊；JARVIS_DAEMON_TOKEN 仅供执行端内部使用。
- 填写 JARVIS_OPENROUTER_API_KEY，默认模型 ID 为 openrouter-gpt4o-mini。也可按 [模型目录](../config/models.yaml) 选择可用模型和对应密钥，例如 Gemini 使用 JARVIS_GEMINI_API_KEY。没有 Key 仍能检查本机服务，但不能据此判定云端推理可用。VPS 的 CLI 登录态不会随之迁移。
- 运行目录、虚拟环境、模型选择状态都在 ~/.local/state/jarvis/。编辑后执行 restart。保持配置权限 600。

~~~bash
cd ~/JARVIS
bash deploy/termux.sh start
bash deploy/termux.sh check
~~~

start 会先启动本地执行端，再启动带 Agent Worker 的 Hub。status 验证两处 HTTP 鉴权；check 另读取前台包名，不点击、不上传截图。首次检查时按需在手机上确认 Termux 的 Root 授权；授权对象是整个 Termux 应用，只运行可信脚本。若授权弹窗导致超时，确认后再检查一次。

悬浮胶囊：服务地址填 **http://127.0.0.1:8765**，Token 填上面的 MCP Token，点击测试连接。不要填执行端 9009。用无敏感信息的页面试问「描述当前页面，不要操作」，确认所选模型能正常响应。服务只监听回环地址，仍必须保留认证。

## 3. 日常管理与开机自启

在项目目录运行：

~~~bash
bash deploy/termux.sh status     # 非健康状态返回非零
bash deploy/termux.sh restart    # 停止后重新加载配置
bash deploy/termux.sh stop       # 只停本次运行，不取消开机启动
bash deploy/termux.sh start
bash deploy/termux.sh boot-on    # 写入 ~/.termux/boot/50-jarvis
bash deploy/termux.sh boot-off   # 仅撤销本工具的自启钩子
~~~

开机启动须单独开启。boot-on 只写入脚本，不安装或打开插件，不自动启动悬浮球界面。重启手机、首次解锁后在 Termux 运行 status 和 check 验收。若系统限制后台运行，请检查 Termux 和 Termux:Boot 的电池、后台及自启动设置。未默认持有唤醒锁；自启不保证进程永不被 Android 回收。任一子服务异常退出时管理进程会关闭另一端，修复问题后执行 restart。

## 4. 排障、更新和回退

- 软件源 DNS/404：在原生终端检查网络，必要时用 termux-change-repo 选择可访问的镜像，执行 pkg update 后重试 install。不要禁用 TLS 或包签名校验。
- maturin 导入失败：Termux 的原生可执行程序不一定带 Python 构建后端。安装器从 PyPI 获取固定版本、核对 SHA-256，再仅为依赖构建加载后端。Rust 下载失败检查 crates.io 连通性。不要用 pip 覆盖 Termux 系统 pip。
- 无法启动：确认项目目录未移动、配置里两枚密钥不同且各至少 32 字符，检查 8765/9009 是否被旧服务占用。不要强杀未知进程。为避免连接密钥写入日志，后台服务不保存 CLI 输出。可用 ~/.local/state/jarvis/venv/bin/python -m pip check 检查依赖。
- status 正常但 check 失败：检查手机是否已解锁、Root 管理器是否允许 Termux、前台 Activity 是否可识别。模型失败另查 API 可用性、余额和联网情况。
- 更新 Git 克隆：先 stop，执行 git pull --ff-only，再 install、start、check。源码路径改变后重新 boot-on。ADB 传入的源码快照不是 Git 克隆，请另行克隆再执行 install。
- 回退：先 boot-off 再 stop，悬浮胶囊改回原 VPS 地址与 Token，恢复原 VPS 执行链路。若原先使用手机常驻 daemon，请恢复原 daemon 的绑定地址。独立配置留在手机私有目录，不会删除 VPS 或其他 Termux 软件。

## 5. 本次验证范围

- Windows：Ruff、59 项 pytest（含真实 Hub + Mock 设备的双进程生命周期、占用端口保护、鉴权与配置复用），以及 Overlay 的 testDebugUnitTest、assembleDebug、assembleRelease。
- Sony XQ-FS72：通过 ADB 在 Termux 应用身份下安装，Python 3.14.11，MCP 2.4.1。处理原生 maturin 后端缺失并编译 pydantic-core、jiter 后重跑安装成功，pip check 无冲突。真机启动、重复启动、重启、重复停止、前台读取通过。无凭证访问 /v1/health 和 /api/snapshot 均返回 401。配置权限 600，自启脚本权限 700。
- 已手动执行真实启动钩子，未重启整机；未验证系统广播、长期息屏存活、悬浮球切换和真实付费模型推理。

## OpenRouter 目录（胶囊 0.3.0+）

模型 → OpenRouter → 浏览全部 OpenRouter 模型。默认仅视觉，关掉开关可看非视觉模型。支持按厂商、名称或 ID 搜索，刷新会绕过缓存。选择后点「保存并使用」，密钥只需首次填写。重复添加可保留多个常用 ID；目录不代表账号实际权限。远程模式需服务器已有密钥，点目录条目直接切换。

## Termux CLI 账号（胶囊 0.4.0+）

本功能可选，不改变 VPS 或云端 API 模式。手机需已安装本项目，ARM64 原生 Termux：

~~~bash
cd ~/JARVIS
bash deploy/termux.sh cli-install
bash deploy/termux.sh restart
~~~

Codex 使用 Termux 的 codex 包。Agy 使用 Google 官方 Android ARM64 1.6.4，按发布清单校验 SHA-512 后安装在 ~/.local/state/jarvis/bin/agy。未安装 CLI 时仍可用 API 模型。升级已有部署时先同步 Python 代码和 deploy/ 脚本，再重启服务。

1. 在应用「连接」中选择本机，使用 JARVIS_MCP_AUTH_TOKEN 测试并保存。令牌只在手机上查看，不要分享。打开「模型 → CLI 账号」，刷新登录状态。下方通用模型列表的可用性只代表 CLI 已安装，不代表已登录。
2. **Codex**：已有 ChatGPT 登录时直接点「使用」。如未登录，点击「打开 Termux」，运行 codex login --device-auth，在官方页面完成授权后返回刷新。普通 codex login 在测试机上报 Android context 初始化失败。不在 Hub 转发设备码或读取 CLI 凭证。
3. **Antigravity**：点击「Google 登录」，在系统浏览器确认 Google 账号，等待本机回调，再返回应用刷新并点「使用」。链接会过期，超时后重新登录。账号状态由 agy login --status 判断，无法从 Android 直接共用 VPS 登录。

在本机 Hub 的模型列表选择 **Agy · Hydrogen Low** 可单独试用 `gemini-4-hydrogen-low`，复用同一 Google 登录。仅在存在标准 `agy-default` 配置时自动添加，不改变 VPS 和原默认选择。账号或 CLI 不支持时，手动切回 **Antigravity CLI (agy)**；先确认当前页面状态，避免重复操作。见[真机分步对比](../docs/AGY_LATENCY.md)。
4. 若浏览器回调不可达，在 Termux 使用下列备用命令，仅在官方 CLI 内完成授权，勿向他人发送授权码：

~~~bash
root="$HOME/.local/state/jarvis"
mkdir -p "$root/agy-home"
HOME="$root/agy-home" "$root/bin/agy" login --no-browser
~~~

CLI 模式仍依赖网络和账号额度。**本机部署不等于离线推理**：供模型识别的画面可能发送至对应服务商。避免在含密码、验证码、聊天等隐私内容的页面发起任务。Codex 在临时只读目录中关闭 `shell_tool`；Agy 使用独立 HOME 与 `--sandbox`，任务退出时移除临时 MCP 连接配置。切勿分享该目录。

### 用胶囊执行视觉操作（中文输入需 0.5.2 或更新版本）

1. 同步代码后在 Termux 执行 `cd ~/JARVIS && bash deploy/termux.sh restart`，连接本机 Hub，开启悬浮胶囊。在「模型」里选择已登录的 Codex 或 Agy。先用不含隐私内容的页面测试。
2. 发送一条具体任务，例如「读取屏幕标题，然后向上滑动一次，再告诉我画面变化」。CLI 只获得本次运行所需的工具权限。基础五项为前台、截图、等画面稳定、按键（HOME/BACK）、启动应用（仅包名）；接入手机 Hub 的任务另可请求点击、滑动、输入，不需要打开全局自动批准。
3. **默认逐次确认**：检查审批卡上的目标应用和操作参数，输入内容仅显示长度。允许后胶囊先收起，避免拦截点击和文字。超过 40 秒未批准、拒绝、急停、任务或前台 Activity 变化，均不会执行该手势。不要在等待时切换页面。输入后如果键盘遮挡结果，允许导航时模型可用一次 BACK 收键盘，并重新截图核对；看不清时不要重复输入。
4. 仅在隔离的受控测试中，可通过服务端的 `JARVIS_PHONE_TOUCH_PACKAGE` 指定**单个精确包名**，让该包内的普通手势免逐次确认。默认留空，不支持通配符；其他包仍需批准，敏感操作、时长和坐标检查不豁免。不要配置日常使用的应用。恢复默认时移除此设置并重启。此选项不是限制模型只能访问某个包的隔离机制。

手机端 `get_screen` 与 `wait_for_screen_settle` 使用 MCP 图片块加元数据，图片像素对应 `coord_space=scaled`；归一化坐标每轴为 0–1000。VPS 的 JSON 返回方式不变。登录成功只说明账号就绪，不代表每次调用或图像识别都成功。

### 提速、多步骤和中文输入

- 手机端 Codex / Agy 的推理强度默认为 `low`，不更换所选模型。复杂任务可选在本机服务配置中设置 `JARVIS_PHONE_CLI_EFFORT=medium` 或 `high`，用 `default` 遵循 CLI 自身配置，修改后重启。VPS 不注入这些选项。
- 同一任务先用 `get_screen` 识别。画面带有前台应用信息；点击、滑动、输入成功且前台仍匹配时，工具直接附带操作后的画面，供核对结果和定位下一步。每次仍只执行一个原子动作。截图失败不代表操作失败，不要重复输入或点击。超过步数上限、连续无变化、急停时停止。切换应用或返回后需要重新观察。
- 中文、表情、部分特殊符号和字面量 `%s` 会**覆盖系统剪贴板**，请先保存重要内容。新版胶囊使用非导出的接收器，仅写入、不读取旧内容、不切换输入法。写入未收到确认或前台变化时不发送粘贴键。单次限 500 个字符，不支持换行等控制字符。请核对输入结果，禁止输入密码或验证码。普通 ASCII 仍用原有输入方式。
- 锁屏、通知栏遮挡或前台窗口无法识别时，先解锁、收起通知栏并切回目标应用。若账号页提示网络异常，先检查 Termux 前台能否正常打开，以及在后台时能否联网，再点刷新；不要反复重新授权。若 Android 在加载 Termux 应用时即报错，可先核查该应用的系统安装状态和应用可见性设置；不要清除 Termux 数据。

### Termux 和 Termux:Boot 同时闪退、切后台后无法解析域名

若系统显示两者已安装，但崩溃记录为 `LoadedApk.initializeJavaContextClassLoader` / `Unable to get package info`，先检查是否对这两个包启用了应用可见性过滤。Sony 实测：仅取消 HMA-OSS 对 `com.termux` 与 `com.termux.boot` 的过滤后，Termux 能正常启动。无需卸载、清数据或重新登录。

1. 打开 Termux，保留运行中的会话，切换到其他应用后再检测联网。只运行 ADB 的 `run-as` 进程并不等价于启动 Termux 的前台服务。
2. 检查 Android 网络策略时按实际 UID 查看 `effective`，不要仅凭 `blocked=APP_BACKGROUND` 判定受限。在这台 Sony 上会话运行后为 `procState=FGS`、`effective=NONE`。不要关闭全局省电或防火墙策略。
3. 手机解锁后在项目目录执行 `bash deploy/termux.sh start`、`bash deploy/termux.sh check`，再到胶囊刷新 CLI 账号。打开 Boot 应用只验证能启动，开机自启需另行重启测试。

## 智能混合视觉引擎（可选，L2 帧流 + 关键帧筛选）

默认保持 `JARVIS_VISION_MODE=snapshot`（原 L1 截屏）。如需在手机独立模式下启用按需 L2 视频流与智能关键帧去重，先安装 Termux `ffmpeg`：

~~~bash
cd ~/JARVIS
bash deploy/termux.sh vision-install
~~~

然后在 `~/.local/state/jarvis/.env` 按需配置并执行 `bash deploy/termux.sh restart`：

~~~ini
JARVIS_VISION_MODE=hybrid
JARVIS_VISION_KEYFRAME_FILTER=true
JARVIS_VISION_IDLE_SECONDS=10
JARVIS_VISION_BURST_SECONDS=3
JARVIS_STREAM_MAX_FPS=15
JARVIS_SCREEN_MAX_DIM=1280
JARVIS_SCREEN_QUALITY=80
~~~

- **按需启动、空闲关闭**：启动服务时不后台录屏；`hybrid` 模式下单次截图走 L1，3 秒内连续需求或 `wait_for_screen_settle` 启动 L2，空闲 10 秒后自动停止 `screenrecord` 与 `ffmpeg`，断流或帧超时自动回退 L1。
- **胶囊可视化设置（胶囊 `0.5.0+`）**：在胶囊首页点「视觉引擎」即可实时查看采集状态与近 1 分钟关键帧/去重统计，并热切换模式、帧率、最大长边、质量、关键帧过滤开关及独立阈值（`JARVIS_VISION_KEYFRAME_DIFF`）、空闲停流时长，原子保存到 `~/.local/state/jarvis/.phone-vision.json`（权限 `600`，不修改 `.env` 密钥），支持「立即停止采集」与「恢复推荐默认」。远程 VPS 连接时自动只读。
- **详细实现、接口安全约束与实机统计**：见 [docs/VISION_ENGINE.md](../docs/VISION_ENGINE.md)。

### 可选的 Agy 路由

在本机选择默认 Agy，发送 `/auto 描述当前屏幕` 可对这一次识别使用 Hydrogen Low，不修改默认模型。参见[支持的指令、登录检查复用和 Vision Lab 专用流程实测](../docs/PHONE_PLAN.md)。
完整的同屏点击规划、自动路由、常驻 CLI 和实测结果见[动态规划指南](../docs/DYNAMIC_PLAN.md)。仅用于非敏感、布局稳定的页面。

### 本机快速计算（默认启用 Fast Path）

- `计算20x99`：在 Hub 本地算出 1980 并回复，不调用模型或操作手机。
- `用计算器计算20x99`：先回复，再启动或复用 Google 计算器，确认一次 input_text 后整式输入 `20*99=`。请先确认显示为空或上次结果，若已有未完成算式请拒绝，避免追加。取消或切换页面后不重试。聊天中的答案来自本地计算，不是对屏幕的识别。
- 仅匹配两个非负十进制数的单次加减乘除，每个数最多 12 位整数、8 位小数；复杂指令仍走常规路径。手机侧依赖 Google 计算器支持键盘输入。
