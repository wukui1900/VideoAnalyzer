# Windows 空窗口启动性能

2026-11-10。用户反馈 `python analyze.py` 启动后尚未打开视频，空窗口就很卡。本批以 `3c7d3cb` 为修改前基线，处理空窗口的初始化与布局开销；不将它表述为视频提取、解码、播放或 Windows GPU 性能已经完成验收。

后续已收到 [用户 Windows 本地诊断与排期](reviews/2026-11-10-local-windows-startup-plan.md)：该用例约 5–6 秒后出窗，主要构造开销指向 `_build_docks`，另有 FFmpeg git 版本登记失败及错误 Python 环境。ENV1/FFM1 及 WIN1a.1 诊断输出现已实现，见 [后续交付](reviews/2026-11-10-startup-and-overlay-fixes.md)。本页下方保留 `5806e8b` 的既有实现和 Linux 对比，不代表 WIN1a.2 面板延迟构建或 Windows 实机性能已验收。用户摘要需统一同轮/嵌套口径，不能与 Linux 数据直接合并。

## 改动与依据

1. **统计图表按需加载**。原先主窗口导入时即加载 pyqtgraph，并为默认隐藏的统计停靠面板创建两套图表。现在空窗口不加载图库；数据/摘要先保存，面板实际显示数据时才创建、绘制图表。隐藏期间的多次数据更新合并为最新版本，当前帧游标同步保留；隐藏后清空再打开不会显示旧图。长流曲线启用可见范围裁剪和峰值降采样，导出数据不受影响。
2. **启动能力检查移到独立进程**。原实现已有独立后台线程，但 PyAV 导入、原生 DLL 加载仍发生在 GUI 的 Python 解释器内，可能在 Windows DLL/安全软件检查期间长时间占用 GIL。新实现由子进程完成完整探测，GUI 只接收版本化报告，不加载这些可选原生库。此风险来自代码路径分析，尚未取得用户 Windows 机器的栈/时序，不能认定它是该机器卡顿的唯一原因。
3. **保留取消和降级**。关闭窗口通知探测子进程先取消当前外部工具；预留 1 秒协作退出，原生导入无响应时再强制终止。探测有超时、报告大小/版本/完整性校验；错误显示为检查失败，保持可打开文件。报告使用私有临时文件，兼容 Windows 无控制台打包程序，并避免 stdout 编码或原生库打印影响解析。文件随任务回收。
4. **减少布局重复工作**。切换任务布局时批量关闭/恢复更新；尺寸目标没有变化时不反复 `resizeDocks`，帧抽屉目标高度不变时不重复置顶和调整高度。原代码已禁用停靠动画，本批没有把它算作新增优化。
5. **Windows 后台工具不创建控制台**。共用进程执行器在支持的平台使用 `CREATE_NO_WINDOW`，继续捕获 stdout/stderr 和处理取消/超时；不改变分析结果或缺失后端的判断。
6. **格式元数据查询不加载 DLL**。`supported_codecs()` 查询的是两套 ES 适配器已声明的格式表，现在直接读取该表；实际抽取/解码时仍正常选择和检查后端。修复了裸码流字节复制仅为检查格式就触发 PyAV 冷加载的问题。

`python analyze.py` 的日常启动方式保持不变。只有打开相应文件/功能时才会在 GUI 进程加载必要的解码后端；此改动隔离的是空窗口的启动检查，不能据此承诺所有后续 DLL 导入均无停顿。首次展开有数据的统计面板仍需支付图库加载和建图成本。

## Windows 实机诊断

在项目根目录、使用启动程序的同一个 Python 环境执行：

如果 PATH 首个 `python` 是另一个项目的 venv，先显式选择已安装 VideoAnalyzer 的解释器并确认包来源；本机 Miniforge 示例及同解释器复测命令见 [环境定位](reviews/2026-11-10-local-windows-startup-plan.md#本机立即可用的启动与复测方式)。不要将错误环境的 exit 5 计入慢启动样本。

```powershell
python scripts/benchmark_gui_startup.py --runs 1 --seconds 5 --output artifacts/windows-startup.json
```

脚本调用实际的 Widgets `gui.app.main`，每次开启一个新 Python 进程并显示窗口，采样后自动关闭。默认保留本机 Qt 平台及已保存的布局；不要为 Windows 实机测量设置 `QT_QPA_PLATFORM=offscreen` 或强制软件后端。

进一步区分布局与可选工具检查的影响：

```powershell
python scripts/benchmark_gui_startup.py --runs 1 --seconds 5 --fresh-layout --output artifacts/windows-startup-default-layout.json
python scripts/benchmark_gui_startup.py --runs 1 --seconds 5 --fresh-layout --no-probe --output artifacts/windows-startup-no-probe.json
```

`--fresh-layout` 不恢复或保存个人偏好；`--no-probe` 仅在该诊断进程跳过启动能力检查，不修改日常启动配置。重复比较可增加 `--runs 3`。使用相同 DPI、屏幕、显示驱动、桌面/远程会话、Python 与依赖版本，不同时运行编译或重负载任务。

报告包含 Qt/Python/系统版本、Qt 平台和 DPI 比率、导入/建窗/恢复布局/show/首次窗口 Paint 事件时间、采样期间 GUI 进程 CPU、50ms 心跳最大/p95 间隔、Paint/Resize/LayoutRequest 数量、可选库是否进入 GUI 进程及检查是否仍在等待。正常启动不会安装这些诊断计数器或心跳定时器。

新报告另有 `startup_timing.spans`：`run_id/span_id/parent_id`、线程、开始/结束、包含/独占时长、完成状态和导入模块增量；覆盖 QApplication、各构建阶段、逐面板、Dock、tabify、布局恢复和后台探测。父项包含子项，后台线程可以重叠，不能把它们全部相加。解释器/prefix、模块路径、导入钩子、相关 flags、checkout SHA 与 `checkout_dirty` 用于核对本机实际运行的代码；导入增量不是 CPU 归因。诊断有观测开销，不应用这些值直接替代未插桩启动基线。

`first_window_paint` 指 Qt 向主窗口投递 Paint 事件的时间，不是 GPU 呈现完成时间。短时间内首次字体渲染/建窗事件也包含在计数中；较多事件并不单独证明存在无限重绘。采样 CPU 不包含独立探测进程和外部工具，不能当作系统总 CPU。

## 云环境测量证据（已有 Linux 对比）

[原始对比报告](benchmarks/gui-startup-2026-11-10.json)随实现提交保存。同一 Linux/offscreen 环境串行运行；基线代码从 `3c7d3cb` 提取到临时目录，指向相同后端资源。两版本各 3 个新 Python 进程、默认新布局、显示后采样 2 秒，未清 OS 磁盘/字体/DLL 缓存；两组都出现 Fontconfig 缓存不可写提示。对应命令：

```shell
QT_QPA_PLATFORM=offscreen python scripts/benchmark_gui_startup.py --runs 3 --seconds 2 --fresh-layout --output artifacts/gui-startup.json
```

| 指标 | 修改前 | 修改后 |
|---|---:|---:|
| 请求显示窗口，中位耗时 | 1105.0ms | 768.3ms |
| 首次窗口 Paint 事件，中位耗时 | 1152.9ms | 858.5ms |
| 显示后 2 秒内 GUI 进程 CPU，中位值 | 185.8ms | 146.8ms |
| 三次采样中最大的心跳间隔 | 83.8ms | 88.0ms |
| 空窗口 GUI 进程加载 pyqtgraph / PyAV / libde265 | 是 / 是 / 是 | 否 / 否 / 否 |

显示窗口约减少 30.5%，首次 Paint 约减少 25.5%。心跳间隔没有改善，不能将少量 Linux 样本外推为 Windows 持续交互延迟改善；GUI CPU 降低也包含探测工作转移到子进程的影响。Linux 未复现持续的空窗口高 CPU；用户已补充本地启动摘要，准确归因与修复后对比仍需同机、同环境的原生报告，见上方本地诊断。

## 回归范围

专项测试覆盖空窗口不加载图库/原生库、隐藏图表更新合并、显示后最新数据/单位/游标、清空后不恢复旧图、尺寸未变时不重复调整停靠面板、探测报告状态往返、冻结程序子进程入口、无 stdout 报告、真实跨进程探测，以及取消后实际外部工具退出。另保留既有索引响应性、工作区、布局、统计图点击和坐标轴联动测试。

```shell
QT_QPA_PLATFORM=offscreen .venv/bin/pytest tests/unit tests/gui -q --disable-warnings --junitxml=artifacts/checks/windows-startup-final.xml
```

首次整套回归的裸码流复制内存用例超过原有 4MiB 峰值门槛。进一步记录分配发现约 2.8MB 来自格式查询触发的 PyAV 冷导入，修复的是这条多余加载路径，没有提高内存门槛。

最终专项 **70 项通过**，整套 **812 通过 / 54 跳过，无失败**，包括原内存门槛。两组有重叠，不能相加。本地 XML 位于被 Git 忽略的 `artifacts/checks/`。这些结果不代替 Windows 实机、GPU/DPI 或所有原生后端验收。
