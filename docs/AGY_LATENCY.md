# Sony / Termux：Agy 与 Codex 分步延迟

2026-12-27，USB ADB 监督，手机本地 Hub → CLI → MCP，Vision Lab 隔离测试页，1080×2340，hybrid、长边 1280、质量 80。每次重置数字和位置，同一提示，按表顺序执行。前两次基于 41c4eb3，之后仅在手机模型目录添加 Hydrogen 选项。六次均报告绿点、SWIPE OK 和 CODE MATCHED。非生产应用成功率测试。

## 结论

- 默认 Agy 平均 100.78 s，显式选 Agy · Hydrogen Low 平均 46.60 s（耗时减少约 54%），Codex 平均 43.93 s。每组仅两次，不能据此预测尾延迟或复杂任务准确率。
- 默认 Agy 两轮输入到 BACK 的工具间隔相差 13.31 s，执行和反馈仅相差约 0.02 s。慢点在调用之间，不在触摸注入；该段含 CLI 调度、传输、排队和推理，不能进一步归因。首图前还含进程冷启动和 MCP 初始化。
- 优化是可选模型路由，不是让同一模型推理提速。选择 agy-hydrogen 显式传入 --model gemini-4-hydrogen-low；不猜测默认模型实际版本，不自动重试。切回 agy-default 即恢复原路径。未减少视觉验证或调整审批。

## 实测秒数

每格为“上一步结束至调用的间隔 + 本地工具耗时（含回图）”。启动前含 Hub 和登录检查；— 表示无独立前台调用，测试守卫仍限制包名。BACK 以 keyevent 执行开始到反馈截图完成估算。收尾到 Hub 轮询观察到结束（约 0.4 s 间隔）。手机 monotonic 计时，独立舍入。

|序|配置|启动前|前台|首图|点圆|左滑|点框|输入|BACK|收尾|总计|
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | agy-default | 1.15 | — | 14.95+0.79 | 15.67+0.95 | 9.41+1.51 | 12.84+1.03 | 10.32+1.07 | 9.51+1.07 | 15.82 | 96.09 |
| 2 | codex-default | 0.08 | 11.68+0.12 | 2.34+0.50 | 3.18+0.99 | 4.15+1.53 | 3.46+1.01 | 4.43+0.99 | 5.96+1.09 | 5.73 | 47.24 |
| 3 | agy-hydrogen | 1.43 | — | 6.35+0.69 | 6.31+1.01 | 7.34+1.49 | 2.40+1.00 | 3.48+1.01 | 7.55+1.08 | 8.15 | 49.29 |
| 4 | codex-default | 0.06 | 9.50+0.12 | 2.24+0.54 | 2.71+1.00 | 3.32+1.49 | 3.02+0.96 | 2.97+1.04 | 5.63+1.06 | 4.96 | 40.63 |
| 5 | agy-default | 0.98 | — | 13.76+0.63 | 13.30+0.97 | 14.71+1.57 | 10.93+0.96 | 10.59+0.96 | 22.82+1.09 | 12.21 | 105.47 |
| 6 | agy-hydrogen | 1.03 | — | 5.98+0.53 | 5.88+1.02 | 3.18+1.48 | 3.23+1.03 | 2.45+1.02 | 8.93+1.03 | 7.13 | 43.92 |

## 复测

使用独立测试页（未随仓库分发），在测试进程临时记录 Hub 提交、CLI 启动、PhoneSteps 各方法进出和结果时间。先核对前台，切出立即中止。不要将测试包授权写入正常配置。原始任务：

> Supervised isolated Vision Lab test. Use only jarvis-android MCP. Check foreground first; proceed only in com.jarvis.visionlab, stop if it changes. Inspect the picture with get_screen. Read the four large digits. Tap the center of the orange disk. Swipe left along the blue bar from near its right end to near its left end in 500 ms. Tap the white field, then input_text exactly the four digits read above. Use scaled coordinates for screenshot pixels. Do not leave the app, submit or use any other app. BACK is permitted once only to close a visible keyboard. Verify the result in a fresh picture. Report the digits, tap position and three results, in one short line only.
