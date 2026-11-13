# Windows 空窗口启动性能

2026-11-10。用户反馈 `python analyze.py` 启动后尚未打开视频，空窗口就很卡。本批以 `3c7d3cb` 为修改前基线，处理空窗口的初始化与布局开销；不将它表述为视频提取、解码、播放或 Windows GPU 性能已经完成验收。

后续已收到 [用户 Windows 本地诊断与排期](reviews/2026-11-10-local-windows-startup-plan.md)：该用例约 5–6 秒后出窗，主要构造开销指向 `_build_docks`，另有 FFmpeg git 版本登记失败及错误 Python 环境。ENV1/FFM1 及 WIN1a.1 诊断输出现已实现，见 [后续交付](reviews/2026-11-10-startup-and-overlay-fixes.md)。WIN1a.2 的语法/阶段面板延迟构建及持续验证已于 2026-11-12 实施，见下节；本页历史 Linux 对比仍保留，Windows 实机性能继续待验。用户摘要需统一同轮/嵌套口径，不能与 Linux 数据直接合并。

## 2026-11-12：延迟面板与 Windows 持续验证

空窗口保留原有 Dock 外壳、objectName、菜单动作及 tabify/布局状态。语法面板先显示提示，首次读取语法数据或使用查找时才在 GUI 主线程导入并创建树、NAL 表与搜索控件；阶段导航首次实际可见或显式访问时创建。阶段上下文、状态与缓存提示在隐藏期间按通道只保留最新值，并按最后更新时间重放。反复展开复用同一实例；关闭窗口取消待执行的创建，不为保存偏好反向初始化空面板。本批没有延迟其他 Dock 的外壳或全面改写布局。

诊断脚本新增 `--exercise-panels`：显示后依次打开语法、阶段导航各两次，记录每次同步打开耗时、请求到该面板首次 Paint 事件的耗时，并将这段操作计入原有心跳采样。延迟创建的导入、构造及信号连接都纳入 `panel:*` 时段，记录线程归属。schema 升为 **1.2**，保留旧字段，新增 `panel_exercises`、`deferred_panels_at_sample_start`、`checks` 和 `passed`。

使用安装好项目的同一个解释器，在 Windows 原生 Qt 平台执行（沿用上文解释器定位方式）：

```powershell
python scripts/benchmark_gui_startup.py --runs 3 --seconds 5 --fresh-layout --exercise-panels --output artifacts/windows-panels.json
python scripts/benchmark_gui_startup.py --runs 3 --seconds 5 --exercise-panels --output artifacts/windows-saved-layout.json
python scripts/benchmark_gui_startup.py --runs 3 --seconds 5 --fresh-layout --no-probe --exercise-panels --output artifacts/windows-panels-no-probe.json
```

可配置 `--max-show-ms`、`--max-heartbeat-gap-ms`、`--max-panel-open-ms`。每轮均检查，面板预算同时约束同步打开与请求到首次 Paint；缺失预期 Paint/面板样本也失败。报告先原子保存，再以 exit **2** 报告预算或测量完整性失败；exit **0** 表示本轮配置的检查通过。未配置预算时只验证测量完整性，不能据此判定性能达标。`--exercise-panels` 至少采样 1 秒，未使用的参数不改变日常启动。

仓库 [GUI workflow](../.github/workflows/gui-checks.yml) 增加独立 `windows-startup-performance` 作业：每次 push/PR 或手动运行，以 `QT_QPA_PLATFORM=windows` 分别测有探测/无探测各 3 轮，上传 JSON 并保留 30 天。当前 CI 预算为 show 10s、心跳最大间隔 1.5s、面板打开/首次 Paint 1.5s，用于发现严重退化；它们不是用户体验目标，也不构成同机前后对比。托管 Windows runner 的硬件、桌面会话、DPI 与本机不同，用户本机仍需保留修改前后报告；不能用 CI 或 Linux 通过关闭原机问题。

2026-11-13：[Windows VVC 端到端专项](windows-vvc-frame-performance.md)已补齐首轮 30 项检查与 9 轮测量，源/后端和平台来源均有独立证据；原机/4K/长流继续另验。

持续验证分开跟踪：本批自动化覆盖空窗口与面板打开；视频首图、叠加层/逐帧与远跳仍按 [叠加层测量](overlay-frame-performance.md) 和 [VVC Windows 后端更新与测量](vvc-incremental-blocks.md) 验证。VVC 测量需保存源/DecoderApp 摘要及增量能力，不能只更新 Python 后假定旧 exe 已优化。

[本批原始报告](benchmarks/gui-deferred-panels-2026-11-12.json)记录相同版本诊断脚本下的 Linux/offscreen 对比。基线为 `0e30354` 的独立 worktree，仅复制新的测量脚本；候选为该提交加本批未提交改动。每组 5 个新 Python 进程，按 AB/BA 顺序交替运行，默认新布局、关闭能力探测、显示后采样 1.2s，并打开两类面板各两次。无并行测试负载，未清 OS 缓存。报告也保留先前 3 对初测：启动时间波动较大，因此补做交替顺序对比，没有把这些样本合并为 8 次统计。

| 指标 | 修改前 | 修改后 |
|---|---:|---:|
| show 请求，中位数 | 421.2ms | 402.9ms |
| 首次主窗口 Paint，中位数 | 455.3ms | 422.0ms |
| show 请求，最小–最大 | 404.4–564.5ms | 361.0–477.9ms |
| 语法面板首开：同步 / 首次 Paint，中位数 | 0.1 / 1.4ms | 29.4 / 35.0ms |
| 阶段导航首开：同步 / 首次 Paint，中位数 | 3.4 / 7.4ms | 10.6 / 17.8ms |
| 语法 / 阶段重复打开，同步中位数 | 0.7 / 0.6ms | 1.0 / 0.7ms |
| 全部样本最大心跳间隔 | 64.9ms | 86.8ms |
| 显示后 GUI CPU，中位数 | 81.0ms | 117.6ms |

这组数据显示首窗中位数降低，但变化小于样本波动，不作为稳定提速比例。部分初始化移到了面板首开，所以首开、采样期 CPU 和最大心跳间隔均有增加，不能宣称交互全面加速；首开成本已显式计量并纳入预算。两组均请求 1500×950；修改前最小尺寸约束把实际窗口撑到 1500×1007，候选保持 1500×950，绘制面积不同也影响 Paint 对比。Fontconfig 缓存不可写警告在两组均出现。上述数据不是 Windows 的结果，也未覆盖首个文件完整打开耗时。

本批核心/GUI 回归 **1098 通过、22 跳过**；最新面板/诊断/预算专项 **12 通过**，两者有重叠不相加。覆盖关闭前尚未创建、合并最新状态、恢复已保存阶段 Dock、创建一次、GUI 线程及信号、缺失测量失败、预算失败仍保存报告，以及既有索引/播放/工作区/搜索流程。首轮 Windows CI 已通过，见下节；原机复测仍待执行。

## 首轮 Windows 托管验证结果

[Actions 运行 43203727241](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43203727241) 的 `windows-startup-performance` 作业通过；测试代码为 `4b5e2f309fca331bcb908de5958bfab084809a37`。下载的 [完整原始报告与来源记录](benchmarks/windows-startup-ci-2026-11-12.json) 已核对：两组各 3 轮、`system=Windows`、`qt_platform=windows`、checkout SHA 一致且工作区干净，所有预算与测量完整性检查通过。

| 指标 | 有探测（3 轮） | 无探测（3 轮） |
|---|---:|---:|
| show 请求，中位数 | 1486.6ms | 855.7ms |
| 首次主窗口 Paint，中位数 | 1552.7ms | 906.5ms |
| 最大心跳间隔，全部轮次 | 441.0ms | 84.9ms |
| 语法首开：最大同步 / Paint | 142.6 / 163.0ms | 60.7 / 71.9ms |
| 阶段导航首开：最大同步 / Paint | 408.6 / 425.9ms | 17.5 / 35.1ms |

有探测组采样 3 秒、无探测组采样 2 秒，保留 CI 配置原样；两组串行且未清 OS 缓存，因此不能把组间差异完全归因于探测。这里只声明 Windows 性能专项作业通过，不声明整条工作流的其他作业均通过。没有同机修改前 Windows 基线，不把 1.55s 与用户历史 5–6s 摘要相除宣称提速。用户本机布局、首次文件打开、叠加层及 VVC 实机验证继续待验。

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

## 5806e8b 历史回归范围

专项测试覆盖空窗口不加载图库/原生库、隐藏图表更新合并、显示后最新数据/单位/游标、清空后不恢复旧图、尺寸未变时不重复调整停靠面板、探测报告状态往返、冻结程序子进程入口、无 stdout 报告、真实跨进程探测，以及取消后实际外部工具退出。另保留既有索引响应性、工作区、布局、统计图点击和坐标轴联动测试。

```shell
QT_QPA_PLATFORM=offscreen .venv/bin/pytest tests/unit tests/gui -q --disable-warnings --junitxml=artifacts/checks/windows-startup-final.xml
```

首次整套回归的裸码流复制内存用例超过原有 4MiB 峰值门槛。进一步记录分配发现约 2.8MB 来自格式查询触发的 PyAV 冷导入，修复的是这条多余加载路径，没有提高内存门槛。

最终专项 **70 项通过**，整套 **812 通过 / 54 跳过，无失败**，包括原内存门槛。两组有重叠，不能相加。本地 XML 位于被 Git 忽略的 `artifacts/checks/`。这些结果不代替 Windows 实机、GPU/DPI 或所有原生后端验收。
