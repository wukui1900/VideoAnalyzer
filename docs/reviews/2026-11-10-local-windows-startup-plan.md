# Windows 本地启动诊断与排期修订

日期：2026-11-10。来源为用户在聊天中提供的本机诊断摘要；本次核对仓库提交 `35e7ebe`，最近运行时代码提交为 `5806e8b`。用户本机的 Git SHA、Python/PySide6 版本、原始计时日志和测量脚本尚未记录，因此不能假定两边环境/导入模式完全相同。

本文保留 `0d583b4` 计划阶段的诊断与排期，表格中的“当前”指当时基线。后续 ENV1/FFM1/WIN1a.1 已实施，状态见 [交付记录](2026-11-10-startup-and-overlay-fixes.md) 和 [现行排期](../intel-vpa-gap-plan.md#current-priorities)。用户原报告不当作云环境重新实测的结果，WIN1a.2 和 Windows 原机验收仍待完成。

## 分诊结论

就这次报告的用例，窗口约 5–6 秒后出现，现有证据支持“启动延迟”，没有提供挂起或死锁的复现；这不等于证明所有使用场景都不会死锁。另有两个独立问题：FFmpeg git 构建被版本探测误判，以及默认 Python 指向另一个项目环境。三条线分别跟踪，不用修复能力提示来宣称窗口创建已加速。

后台能力探测约 1.6 秒且异步，不是当前首窗同步关键路径。已有独立探测进程继续保留；当前优先调查 `_build_docks`，不是继续重复隔离已异步的探测任务。

## 用户报告的计时（原样保留，不相加）

| 范围 | 报告值 | 本轮解释与待核对项 |
|---|---:|---|
| 正常环境完整启动 | 约 5–6s | 本机样本，样本数与起止里程碑未记录，不能称为 p50/p95 |
| Python / PySide6 导入 | 约 0.3s | 需区分解释器启动和脚本内测量起点 |
| QApplication 创建 | 约 0.1s | 独立记录与后续窗口构造的边界 |
| MainWindow 构造 | 约 4.1s | 包含子阶段，不能再和 `_build_docks` 相加 |
| window.show 调用 | 约 1.0s | 是该机测得的调用成本，不是不可优化的 Qt 固有常数，也不等于首次 Paint 或实际呈现完成 |
| 后台能力探测 | 约 1.6s | 与界面初始化并行，不能累计到同步关键路径 |
| `_build_central` | 0.007s | 用户报告正常 |
| `_build_docks` | 约 4.3s | 比构造总时间 4.1s 还长，需要统一同轮样本及包含/独占口径 |
| `_build_menus` | 0.008s | 用户报告正常 |
| `_build_workbench` | 0.116s | 保留为构造阶段数据 |
| SyntaxTreePanel | 约 1.0s | 保留耗时线索；导入成本与 Qt 模型/控件构造成本分开核对 |
| DecodeFlowPanel | 约 3.0s | 保留耗时线索；当前源码不能证明所述延迟导入链 |
| 14 个 Dock 创建和 tabify | 约 1.2s | 创建/挂载/tabify/布局分别计时；当前 `_build_docks` 有 11 处显式 `tabifyDockWidget` 调用，报告中的 13 次需与本地版本或运行时计数核对 |

面板与 Dock 子项约 `1.0 + 3.0 + 1.2 = 5.2s`，也不能直接解释为同一轮 `_build_docks` 的独占 4.3s。新的诊断需记录 `run_id/span_id/parent_id`、包含时间、独占时间及调用次数，区分多轮样本、嵌套阶段、导入、原生调用和 Qt 事件处理。不得用这组混合摘要计算优化比例。

## 源码核对及建议修正

| 诊断/建议 | 当前仓库事实 | 计划中的处理 |
|---|---|---|
| 将 DecodeFlowPanel 导入提前到模块级 | [MainWindow](../../src/video_analyzer/gui/main_window.py) 已在模块级导入 DecodeFlowPanel、SyntaxTreePanel；后者也在 [模块级](../../src/video_analyzer/gui/views/syntax_tree.py) 导入 `models.syntax` | 不把已存在的模块级导入算作新优化。记录实际 `video_analyzer.__file__`、模块来源、Python 版本及是否有惰性导入/导入钩子；在同版本复测构造和导入 |
| `core.stages → core.block_statistics → adapters.vtm.readiness` 首次导入导致 3s | 当前 [core.stages](../../src/video_analyzer/core/stages.py) 只有阶段标签，没有这条导入链；[DecodeFlowPanel](../../src/video_analyzer/gui/views/decode_flow.py) 只显式引入 Qt 和标签，[block_statistics](../../src/video_analyzer/core/block_statistics.py) 也没有上述反向依赖 | 作为待验证的本地归因，不否认面板实测耗时。用导入追踪与构造计时区分原因；必要时另查 Qt 布局、样式、字体/DPI 和本地环境，不能凭摘要删除后端 |
| git 构建版本解析失败 | 确认：[registry](../../src/video_analyzer/adapters/registry.py) 的版本正则无法识别 `ffmpeg version git-2024-03-08-9b86a29 ...`，随后四项能力会被登记为失败 | **FFM1 / P0**：构建标识和发布版本分开，保留原 banner 与路径，正确验证兼容性，区别“无法识别版本”和“工具无法运行” |
| 返回 `git-2024` 或将 git 构建视为最新版 | 当前下一步仍执行 `int(version.split('.')[0])`，直接返回该字符串会引入异常；构建日期不证明是最新版本或支持所需特性 | 不采纳“git 即最新”或填造 release major。解析完整库版本/必要能力，证据不足保持可解释的未知/未验证；已知过旧版本仍按原门槛处理 |
| 四项 probe_failed 等同于全部功能不可用 | 失败状态传播可以从代码确认；但 [GUI 当前对该注册表主要显示提示](../../src/video_analyzer/gui/main_window.py)，[实际后端选择](../../src/video_analyzer/adapters/backend.py) 还可能优先使用 PyAV | 检查状态及真正的 demux/decode/块调用，不能仅凭红色提示推断所有操作必然失败，也不能仅改成绿灯算功能恢复。按实际提供者验证，不牵连独立可用的能力 |
| 将面板重导入放进 QThreadPool | 纯导入可能仍有 GIL/原生加载成本，不能保证界面响应；Qt 控件和视图模型实例需要 GUI 线程归属 | 优先减少首窗必需对象与延迟面板构建；确需后台预热时限定可安全处理的纯数据/导入，并测首窗后的心跳，不在 worker 创建 QWidget 或 UI 模型实例 |
| 默认 Python 不正确 | 用户报告 PATH 首项是其他项目 venv，缺少 `video_analyzer`，exit 5；Miniforge 环境可以运行 | **ENV1 / P0**：先显式解释器和包来源诊断；缺项目包、缺 Qt 依赖、内部导入错误分别提示。安装须使用相同解释器的 `-m pip`，不自动修改全局 PATH，不向其他项目 venv 自动安装 |

## 本机立即可用的启动与复测方式

以下 Miniforge 路径来自用户报告，仅适用于这台机器，不能硬编码为产品默认值。先在项目根目录执行，确认包确实来自预期 checkout：

```powershell
$AnalyzerPython = 'D:\p\Miniforge3\python.exe'
Get-Command python -All | Select-Object Source
& $AnalyzerPython -c "import sys, video_analyzer; print(sys.executable); print(video_analyzer.__file__)"
& $AnalyzerPython .\analyze.py
```

默认 Python 导入失败的 exit 5 与正确环境下 5–6 秒后出现窗口是两种不同运行，不能混在一个启动时间基线中。如果该解释器尚未安装项目/GUI 依赖，再使用它自己的 `-m pip install -e '.[gui]'`；不对已可用环境进行无条件重装。

原生 Qt 启动对比和版本诊断也使用同一个解释器，不强制 offscreen：

```powershell
& $AnalyzerPython .\scripts\benchmark_gui_startup.py --runs 3 --seconds 5 --output artifacts/windows-local-layout.json
& $AnalyzerPython .\scripts\benchmark_gui_startup.py --runs 3 --seconds 5 --fresh-layout --output artifacts/windows-default-layout.json
& $AnalyzerPython .\scripts\benchmark_gui_startup.py --runs 3 --seconds 5 --fresh-layout --no-probe --output artifacts/windows-no-probe.json
& $AnalyzerPython -m video_analyzer.cli.main doctor --json
```

上述命令保持可用，不增加新的必填参数。后续实现已增加逐面板/Dock/tabify 的嵌套 `startup_timing`、解释器/模块来源、Git SHA 与工作区改动状态；CLI doctor 已修复 git 构建识别，按库 API/必要特性核验兼容性。请分别保留修改前与修改后的报告，不能将历史摘要和新数据直接相加。

## 近期启动专项及验收

| 提交 | 内容 | 退出证据 |
|---|---|---|
| PR-S0 / ENV1 | 启动说明与环境定位；入口错误明确显示解释器、缺失模块类别和对应安装/启动指令；启动器如增加，仅做显式环境选择 | 错 venv、缺项目、缺 Qt、正确环境分别验证；不误改 PATH，不自动污染其他项目，正常入口仍能启动 |
| PR-S1 / FFM1 | 支持 release/numeric/git/N-*/vendor 标识；原始版本/数值发布版/库版本/能力分开；保留已知最低版本限制及未知语义 | 覆盖本机 banner、稳定版、过旧版、未知/空输出、ffmpeg/ffprobe 混合情况、缺特性、超时/取消；CLI 与独立探测子进程报告往返一致，无整数转换异常，实际解封装/解码/可用块功能验证 |
| PR-S2a / WIN1a | 给启动脚本增加嵌套且同轮的导入/构造/Dock/布局计时，记录环境与模块来源 | 父子时段可核对，包含/独占口径明确；同机重复样本、心跳、原生 Qt/DPI 和实际首次可操作里程碑可追溯，不强行累加异步任务 |
| PR-S2b / WIN1a | 按实测关键路径懒构建面板；空窗口只初始化必要控件与数据宿主；再评估是否延迟 Dock 外壳及 tabify | Qt 对象留主线程，稳定 objectName/信号/动作/工作区与布局恢复；必要时使用延后 `restoreDockWidget`。首次展开仅构建一次、数据仍属当前请求，旧面板不回写；关闭空窗口不反向实例化未使用面板。首窗和首次打开面板都报告耗时，不能把 3s 停顿搬到首个点击 |

ENV1 入口诊断和 FFM1 兼容识别已有后续实现；显式解释器仍是正确环境选择方式。FFM1 是功能兼容性问题，WIN1a 是启动响应问题，不能混作一个验收。原计划 L1/T1/D1a/E0 仍为 P0；共享服务 APP1 与专业功能扩展顺序继续保持。

验收目标先以同机、同 Python/依赖、同布局/DPI 的统一计时基线锁定，再给出前后 p50/p95；已有 Linux 0.77 秒 show 中位值不是这台 Windows 的达标阈值。入口与 git 兼容修复不证明已缩短这台机器的 4.3 秒 Dock 构造；新报告用于下一步 WIN1a.2 归因及验收。
