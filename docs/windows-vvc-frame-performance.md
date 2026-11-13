# Windows VVC 原生验证与端到端切帧测量

2026-11-12。承接 Windows 启动性能专项，按近期推荐顺序先补 Windows VTM 原生构建/正确性验证，再测实际 Widgets QP 叠加层切帧。启动/面板专项的 6 轮通过不作为视频或原生块分析验收。2026-11-13 本专项已在 Windows 完成 30 项检查及 9 轮性能测量，完整结果见下节。

## Windows 原生构建与持续验证

`vvc-native-windows` 作业固定 Windows 2022 / VS2022 runner，使用原生 `QT_QPA_PLATFORM=windows`，固定 VTM-23.14 提交 `ba166fd31acc050329d40012cd945b52023fdf57`，应用四份仓库补丁，显式使用 Visual Studio 2022 x64 生成器构建 Release tracing DecoderApp，避免普通终端继承 NMake 而找不到 cl/nmake；其他已安装 VS 版本可通过 `-Generator` 指定。构建目录按生成器/架构区分，不删除旧构建。缓存键固定 Windows 2022 / VS2022 / x64，并包含构建脚本、验证脚本与补丁；缓存命中仍检查二进制/补丁摘要与实际运行通道。核验通过即保存后端缓存，后续下载/GUI 测试失败不再迫使下一轮重复编译，原生与 GUI 检查仍每轮执行。

构建脚本新增 `build-manifest.json`，记录源提交、补丁顺序与 SHA-256、DecoderApp SHA-256、Release/tracing 配置和 CMake 版本；同时保留官方 COPYING。`verify_vtm_build.py` 拒绝源版本、配置、二进制或补丁不匹配，并检查增量块与完整目标帧通道实际可用。

CI 从既有 ITU/JVET 校验清单获取 `STILL_B_ERICSSON_1`（5 帧）和 `APSLMCS_D_Dolby_1`（1080p/10bit/32 帧），继续校验归档/码流 SHA-256 与官方 MD5。原生测试覆盖增量与独立 stop 的逐块一致、进程复用、后退缓存未命中重启、通道切换退休、取消退出、两个前端 QP 导航，以及端到端报告与预算失败。CI 强制至少 8 项且无 skip/failure/error，避免缺后端时跳过后变绿。

随后短样本运行 3 个新进程的端到端测量；1080p 样本按 AB/BA 顺序运行 3 对增量/旧 stop 比较，共 6 个新进程。初始严重退化预算为打开至首图 30s、每个帧请求至 Paint 15s、最大心跳间隔 1.5s；这些是托管 runner 的宽松门禁，体验目标需同机基线后再收紧。artifact `vvc-native-windows` 保留 30 天，包含 DecoderApp.exe、COPYING、构建清单、测试 XML 和性能 JSON。首轮实际结果以 Actions 为准；未完成的构建不视为通过。

首轮 [运行 43207698442](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43207698442) 在 CMake 配置阶段因自动选择 NMake 而失败，未产出通过验证的 exe；上述显式生成器修复已补入，第二轮 [运行 43208297239](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43208297239) 又确认 windows-latest 已切到只含 VS2026 的镜像，未安装 VS2022，因此本构建任务进一步固定到 Windows 2022 / VS2022；启动专项继续使用 windows-latest。第三轮 [运行 43208696043](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43208696043) 已成功编译并通过构建清单/实际通道校验，后续下载脚本因重定向 Windows 输出使用 cp1252 而打印中文失败。下载 CLI 现保留原编码并对不可表示的日志字符转义，CI 显式启用 Python UTF-8；新增 4 项下载测试通过，包含坏摘要仍拒绝。以上失败未视为完整原生验证通过，修复后结果另列。

## 2026-11-13：首帧拒绝的根因与修复

[诊断运行 43211099721](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43211099721) 暴露了间歇性首帧拒绝：输入未改变，但索引标成“索引期间 VVC 输入发生变化”，像素/块按保护规则拒绝提供，界面仍可能显示“就绪”或“正在提取块数据”。原生数据测试通过不等于 Widgets 首帧链路通过，失败样本未计入成功性能统计。

核对 CPython 3.12.10 实现：[路径 stat 将 ctime 复制为 birthtime](https://github.com/python/cpython/blob/v3.12.10/Modules/posixmodule.c#L2146)，[fstat 的转换使用 FILE_BASIC_INFO.ChangeTime](https://github.com/python/cpython/blob/v3.12.10/Python/fileutils.c#L1117)，读取的是不同语义。旧索引把整个 fstat 元组直接与路径 stat 比较，且将 fstat 元组留给会话后续路径 stat 检查，因而会错误撤回真实身份。

修复分别记录 fd/path 基线，各 API 与自己的基线比较；发布前重新打开当前路径，用同类 fstat 确认它仍绑定正在解析的文件，再核对路径基线。会话后续保存、检查的是路径基线。保留设备、文件 ID、大小、mtime 和 ctime 的全部检查，不删字段或跳过身份保护；索引发布只做一次一致的校验。新增模拟 ctime 语义差异、元数据命名空间差异、真实未改文件、同大小改写及文件替换测试，Windows 拒绝替换已映射文件时明确验证输入保持原状。

像素不可用时现在显示具体失败原因并结束忙碌状态，避免留在“就绪/提取中”。性能报告增加同一 ES 的 fd/path stat 与索引路径基线证据，可在成功样本里核对平台差异。Windows 修复后验收结果另列，尚未用降低预算或跳过用例换取通过。

[修复后运行 43342509708](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43342509708) 的 8 项原生检查与短流 3 轮、1080p 成对 6 轮性能测量均已通过；新增快照回归有 2 项失败。原因为 Windows 同一时间刻度内的同长度写入没有改变观测元数据，原测试假定每次写入必然推进时间。两项元数据失效测试现显式设置不同的 mtime，并先断言变化实际可见，再验证索引撤回/缓存拒绝。生产检查字段、性能预算和原生用例保持原有要求。

元数据快照检测存在固有限制：同长度覆盖且设备/文件 ID/mtime/ctime 全部未变时，stat 检查无法识别内容变化；这既可能来自时间精度，也可能来自刻意恢复元数据。本批未增加每次取帧的全流哈希或持续写锁，不能承诺逐字节防改。私有不可写快照/内容校验策略应与 L1/RES1 的资源寿命和 IO 预算共同设计；不将此边界标成已解决。

## 2026-11-13：Windows 专项完整通过

[原生专项作业](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43343407626/job/131616904380) 已通过，测试代码为 `9bff8c32ec6cb4e88c77c8f4fab12445da650c17`。**8 项原生检查、22 项快照/缓存检查，0 失败/0 跳过；9 个新进程的性能测量全部通过。** [完整原始证据](benchmarks/windows-vvc-pipeline-ci-2026-11-13.json) 保留测试汇总、构建清单、全部时间线与派生统计；已独立核对源/后端 SHA-256、当前补丁摘要、checkout/包来源、帧/POC、子进程退出和所有预算。

1080p/10bit/32 帧官方样本，顺序为首次显示 0，再请求 `0,1,2,3,1,16,31`。同一个新 exe 的增量模式与强制旧 stop 路径按 A/B、B/A、A/B 各测 3 轮，独立空块/阶段缓存，未清 OS 缓存：

| 指标 | 增量模式 | 强制旧 stop |
|---|---:|---:|
| 打开至首个匹配 Paint，中位数 | 1647.3ms | 1684.7ms |
| 第 1/2/3 帧首次请求至 Paint，中位数 | 992.5 / 597.9 / 757.5ms | 1338.5 / 1035.6 / 1387.0ms |
| 序列中请求第 16 帧，中位数 | 2159.7ms | 2862.6ms |
| 序列中请求第 31 帧，中位数 | 2905.1ms | 5391.9ms |
| 已缓存后退到第 1 帧，中位数 | 19.0ms | 18.2ms |
| 每轮原生启动 / 累计解帧 | 1 / 32 | 6 / 59 |
| 全部轮次最大心跳间隔 | 151.7ms | 167.1ms |

短流的 3 轮增量模式也全部通过，打开至首个匹配 Paint 中位数 1258.2ms，最大心跳间隔 150.2ms，每轮一个原生进程。实际 stat 证据中出现 fd/path 的 ctime 不同，所有已保存索引路径基线均与当前路径 stat 一致，验证了跨 API 修复。

这些是托管 Windows 2022 / VS2022 上两个官方短样本的结果。序列中的 16/31 请求复用了之前的 DPB，不能替代从空上下文直接冷跳的验收；旧 stop 是同一新二进制的受控模式，不是用户旧 exe 的完整历史基线。缓存后退没有据此宣称改善，远跳仍有约秒级等待。Python/GUI 诊断、Paint 事件及采样开销包含在结果中；Paint 不是 GPU 呈现完成。仅本专项作业通过，不表示完整 workflow 的其他作业均通过，也不关闭用户原机、4K/长流或全部 VVC 结构验收。

[下载已验证的 Windows 后端及报告](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43343407626/artifacts/13999909440)（artifact 保留 30 天）：关闭程序后，将 `vendor/vtm/DecoderApp.exe`、`COPYING`、`build-manifest.json` 放到本地对应目录，再按下方命令核验并重启。原始 JSON 已入库，artifact 到期不影响阅读证据；完整安装包与其他运行库交付另行验收。

本批 Linux 核心/GUI/原生与时间关联回归 **1143 通过、22 跳过**，最新快照专项 **22 通过**，有重叠不相加。新增模拟两个 stat 命名空间、同大小可观测改写、路径替换、旧缓存拒绝及失败状态反馈；没有降低 Windows 性能预算或跳过原生失败来获得通过。

## 本机运行

先关闭应用并更新原生后端。可以使用成功 CI artifact 中的三个后端文件替换 `vendor/vtm/` 对应文件，或在有 Visual Studio C++、Git、CMake 的环境运行既有构建脚本。核对当前 checkout 与构建清单：

```powershell
.\scripts\build_vtm.ps1
python scripts/verify_vtm_build.py
python scripts/fetch_vvc_samples.py --only STILL_B_ERICSSON_1 --only APSLMCS_D_Dolby_1
python scripts/benchmark_gui_frames.py vendor/vvc-samples/STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit --runs 3 --frames 0,1,2,3,1,4 --require-incremental --out artifacts/windows-vvc-short.json
python scripts/benchmark_gui_frames.py vendor/vvc-samples/APSLMCS_D_Dolby_1/APSLMCS_D_Dolby_1.bit --runs 3 --frames 0,1,2,3,1,16,31 --require-incremental --out artifacts/windows-vvc-1080p.json
```

沿用实际启动程序的同一个已安装解释器；PATH 指向其他项目 venv 时使用已确认的解释器绝对路径。Windows 实机不设置 offscreen。`--frames` 使用解码序号，必须在输入范围内；上面长序列只适用于帧数足够的样本。

使用相同二进制对比旧 stop 路径，可增加 `--compare-legacy`，每轮交替执行两种模式（`--runs 3` 表示 3 对），保存在同一报告；也可单独使用 `--mode legacy-stop` 保留另一输出文件。每次运行都使用独立空块/阶段缓存，不修改个人缓存，不清 OS 缓存。`--require-incremental` 在开始测量前检查新通道，缺失即失败；不要仅更新 Python 后假定旧 exe 已获得增量能力。

## 报告口径

测量调用实际 MainWindow、异步 worker 与画面 viewport，先打开文件并显示首帧 QP，再按给定序列导航；包含首个冷块、相邻前进、缓存后退和远跳。禁用诊断进程内的缩略图预取、个人保存布局和启动整套能力探测；VTM 通道预检查发生在计时前。日常程序不默认启动计时或新增计时器。本批是 Widgets 实际呈现测量，Quick 继续由原生导航正确性测试覆盖。

- `open_to_first_paint_ms`：显示窗口后发起打开文件，到首个像素和 QP 图层都匹配的 viewport Paint 事件；不包含 Python 导入和窗口构造。
- `gui.request_setup`：每次 goto 请求中同步 UI 准备工作。
- 每通道 task 的 `queue_ms / work_ms / delivery_ms / apply_ms`：提交到 worker 开始、worker 执行、worker 结束到 GUI 终端信号处理、GUI 回调执行。包含资源/提供者等待的后台执行可再用原生 profile 分解；回调结束后的额外布局/绘制不算在 apply 内。
- `pixels.decode / pixels.rgb`：像素获取与 RGB 转换/图像缓存查询；块通道附带原有 provider 锁等待、提取、字段补充及 native capture/persist/convert、进程启动/解帧数。命中块快照、会话缓存或图层缓存时用事件说明，不伪造一次原生工作。
- `pixels.published / overlay.published / viewport.paint_event`：画面/图层已交给 Qt，以及匹配帧 viewport Paint 事件。检查显示解码序号、块帧序号与完整 POC；Paint 不是 GPU 呈现完成。
- 每次请求独立记录身份，过期 worker 仍可记为 rejected/cancelled，不能回写新请求。记录数量有界，只保存标量/字典和时间，不持有帧、会话或 Qt 对象。

像素与块/渲染可以重叠，GUI apply 内也可能提交后续 worker，因此不能把所有时段相加作为总等待。心跳覆盖打开及全部导航；报告保留源/后端摘要、Python/Qt/包来源、系统和 Git SHA，便于核对实际运行版本。

报告先原子写入，再以 exit 2 表示失败；缺失预期请求、Paint、身份、未完成时段、后端子进程未退休或预算超限均失败。每步有 GUI 超时，外层另有进程 watchdog；强制超时时终止该诊断进程的原生子进程树。每轮子进程的 TMP/TEMP/TMPDIR 均归父进程所有，强制退出也由父进程回收诊断临时目录。错误/超时报告不记为成功样本。

## 本地验证证据

核心/GUI/原生回归 **1116 通过、22 跳过**；加入成对模式与更严格的 watchdog 检查后的最新专项 **10 通过**，有重叠不相加。覆盖任务排队/工作/回调的独立边界、迟到取消不写新请求、只保存有界元数据、构建清单防错、真实原生逐块一致性、强制超时实际终止诊断进程及其子进程、预算失败仍保存报告。

[Linux/offscreen 1080p 单轮原始报告](benchmarks/widgets-vvc-pipeline-linux-2026-11-12.json)：官方 APSLMCS_D_Dolby_1，1920×1080/10bit/32 帧，空独立块/阶段缓存，请求 `0,1,2,3,1,16,31`，前置首次打开另显示一次 0。打开到首个匹配像素/QP 的 Paint 为 1010.6ms；后续缓存 0 为 9.7ms，前进 1/2/3 为 498.8/288.2/393.8ms，缓存后退 1 为 10.9ms，远跳 16/31 为 1091.9/1113.0ms。整个会话只启动一个 VTM 块进程，累计解 32 帧；最大心跳间隔 121.5ms。该单轮用于证明测量链路和请求身份工作，不是分位数、前后提速比例或 Windows 验收。

[Linux 三组成对完整报告](benchmarks/widgets-vvc-pipeline-paired-linux-2026-11-12.json)进一步核验同一源码/后端下的增量与旧 stop 测量：6 个新进程全部通过，模式顺序为 A/B、B/A、A/B。每轮原生启动为 1 对 6，累计解帧为 32 对 59。第 1/2/3 帧首次请求到 Paint 的中位耗时分别为增量 326.7/223.7/223.7ms、旧 stop 390.5/436.8/469.4ms；第 16/31 帧分别为增量 815.8/1003.6ms、旧 stop 1295.9/2077.1ms。两组最大心跳间隔为 99.2/98.2ms，没有据此宣称心跳改善。OS 缓存未清、样本仅一个短 1080p 流，Windows 与长流结果继续单列。

2026-11-13 后续已增加真正冷解码和未缓存块后退测量，并移除持久化的重复解析；Windows 同机前后数据、77 项检查及 15 个测量进程结果见 [冷访问专项](vvc-cold-access-performance.md)。原生依赖预滚仍未消除，不将本页暖 DPB 序列数据当作冷跳收益。

## 后续性能工作

以 Windows 实测的 queue/work/delivery/apply 与 native profile 决定下一批优化。继续单列大文件渐进打开、HEVC 持久索引、VVC 未缓存后退/冷远跳、统一资源预算、4K/10bit 长流、真实用户布局/预取开启场景及用户本机验收；本批不承诺任意帧常数时间跳转。
