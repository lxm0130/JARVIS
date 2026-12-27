# 手机端连续动作试验：Vision Lab

Sony / Termux，USB ADB 监督。原版为 d8a0dcd。每轮随机位置和四位数字；[原始任务与测量方法](AGY_LATENCY.md)。第 1–2 轮为本次对照，3–7 是开发中的失败样本（验证失败即停、没有重放动作），8–13 修复后成功。第 10 轮前增加并发 L1 拉帧不能冒充新 L2 帧的检查。第 12 轮在相同任务前加 /auto，Hub 选中项不变，实际运行 Hydrogen。其余直接选模型。

## 原理和适用边界

- 本地连续执行是**专用模板**，不是通用规划器。仅限临时受监督的 com.jarvis.visionlab 包授权和完全匹配的任务（上面英文指令或“Vision Lab：点橙球、左滑蓝条、填写画面四位数字并验证”）。不要把测试授权写入日常部署。普通应用仍逐步审批、执行和观察。
- 模型只需读取首图，返回四位数及圆心。规划期间阻止修改，拒绝其他输出。CLI 返回后本地检查橙色、绿色、滑条、焦点边框和键盘特征，每步仍经原子服务和反馈验证。固定控件位置来自测试页布局，不是模型自主定位全部控件。键盘/颜色判断有布局依赖。结果由本地生成，不是第二次模型复核。
- 压缩色差和 L2 过滤细小变化会造成误停。颜色按通道差判定；未命中时可重新观察、不能重放。显式请求新帧时若流过了新鲜窗口且未等到新流帧，改走 L1，可增加静态页截图成本。
- Agy 默认模型下显式加 `/auto `，仅对模板及“描述当前屏幕”“读取当前页面”“Describe this screen”路由 Hydrogen Low；其他请求沿用原配置。不切换账号或供应商，无失败重试。
- 同一 Hub 最近成功的同一配置可在 60 秒内跳过重复登录探测（不续期）。第 9、11、13 轮未启动登录探测。CLI 仍逐任务启动、独立鉴权；没有复用进程或历史上下文。工具间等待减少不等同于可观测的供应商推理次数。
- 回退：恢复 d8a0dcd 版本的运行文件并重启 Termux 服务，保留本地账号及配置。测试后已恢复普通服务，默认关闭专用模板。

## 每步秒数

各项为前一步完成至本次调用的间隔 + 本地执行及回图。launch 是提交到任务子进程启动前，end 是最后反馈到 Hub 结束，BACK 按执行至截图结束估算，独立舍入。screen 含模型首图及本地复查。STOP 行耗时不是完成时间。

|轮次|模型|各阶段|总秒数|
|---|---|---|---|
| 1 | agy-hydrogen | launch:1.83 · screen:7.65+0.77 · tap:5.83+1.00 · swipe:7.40+1.47 · tap:3.03+0.91 · input_text:2.83+0.99 · BACK:9.72+1.04 · end:8.79 | 53.25 |
| 2 | codex-default | launch:0.27 · get_foreground:11.59+0.11 · screen:3.01+0.54 · tap:3.11+0.94 · swipe:3.50+1.47 · tap:2.53+0.95 · input_text:2.64+0.94 · BACK:5.13+1.05 · end:5.43 | 43.21 |
| 3 | agy-hydrogen | launch:1.47 · screen:6.98+0.64 · screen:7.69+0.55 · tap:0.01+0.88 · STOP:disk · end:0.28 | 18.49 |
| 4 | agy-hydrogen | launch:0.93 · screen:7.07+0.61 · screen:7.39+0.54 · tap:0.01+0.92 · swipe:0.01+1.55 · tap:0.01+0.79 · STOP:focus · end:0.29 | 20.11 |
| 5 | agy-hydrogen | launch:1.22 · screen:7.53+0.63 · screen:7.43+0.54 · tap:0.00+0.91 · swipe:0.01+1.20 · STOP:bar · end:0.31 | 19.78 |
| 6 | agy-hydrogen | launch:1.31 · screen:7.16+0.67 · screen:7.99+0.50 · tap:0.01+0.87 · swipe:0.01+1.52 · tap:0.01+0.78 · screen:0.01+0.33 · STOP:focus · end:0.36 | 21.52 |
| 7 | codex-default | launch:0.06 · screen:11.34+0.54 · screen:4.69+0.52 · tap:0.01+0.92 · swipe:0.00+1.50 · tap:0.01+0.76 · screen:0.01+0.32 · STOP:focus · end:0.23 | 20.91 |
| 8 | agy-hydrogen | launch:1.03 · screen:6.47+0.59 · screen:7.75+0.51 · tap:0.01+0.85 · swipe:0.01+1.55 · tap:0.01+1.06 · input_text:0.00+1.12 · screen:0.01+0.33 · BACK:0.16+0.77 · end:0.30 | 22.51 |
| 9 | agy-hydrogen | launch:0.00 · screen:6.68+0.61 · screen:7.27+0.52 · tap:0.01+0.92 · swipe:0.01+1.58 · tap:0.00+1.00 · input_text:0.01+1.03 · screen:0.01+0.32 · BACK:0.17+0.78 · end:0.37 | 21.31 |
| 10 | codex-default | launch:0.08 · screen:8.88+0.61 · screen:5.33+0.51 · tap:0.01+0.90 · swipe:0.01+1.56 · tap:0.00+1.05 · input_text:0.01+1.02 · screen:0.01+0.65 · BACK:0.16+0.78 · end:0.19 | 21.76 |
| 11 | codex-default | launch:0.00 · screen:10.08+0.59 · screen:5.16+0.58 · tap:0.01+0.87 · swipe:0.01+1.55 · tap:0.01+1.02 · input_text:0.00+1.02 · screen:0.01+0.62 · BACK:0.17+0.81 · end:0.16 | 22.67 |
| 12 | Agy /auto → Hydrogen | launch:1.03 · screen:6.34+0.68 · screen:7.30+0.52 · tap:0.01+0.93 · swipe:0.01+1.54 · tap:0.01+1.12 · input_text:0.00+1.02 · screen:0.01+0.38 · BACK:0.18+1.12 · end:0.10 | 22.28 |
| 13 | agy-hydrogen | launch:0.01 · screen:7.10+0.64 · screen:7.06+0.56 · tap:0.01+0.90 · swipe:0.01+1.59 · tap:0.01+1.12 · input_text:0.00+0.71 · screen:0.01+0.61 · BACK:0.17+1.08 · end:0.17 | 21.74 |
