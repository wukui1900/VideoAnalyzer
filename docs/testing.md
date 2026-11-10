# 测试与 Windows GUI 验证

空窗口启动卡顿的原生 Qt 测量命令、布局/探测隔离方法及 Linux 前后对比见 [启动性能专项](windows-startup-performance.md)。`scripts/benchmark_gui_startup.py` 默认使用本机 Qt 平台，不默认启用 offscreen；和下文软件渲染功能测试分别记录。

## 安装与前置条件

Python 3.11+；建议使用 3.12。激活虚拟环境后执行 `python -m pip install -e ".[dev,gui,blocks]"`。FFmpeg/ffprobe 在 PATH；项目推荐 8.x。测试素材可由 `python scripts/gen_fixtures.py --out tests/fixtures` 生成。完整 VVC 素材还需要 VVenC **1.13.1** 的 vvencFFapp，VVC 逐块检查需要启用 ENABLE_TRACING 的 VTM DecoderApp。开发版 VVenC 已移除 LMCS 参数，不能替代该稳定版。

Windows 可通过 VIDEO_ANALYZER_VTM_DECODER 指定 DecoderApp.exe；其余原生后端按 va doctor 输出配置。没有对应后端不能宣称该标准逐块链路已验证。

## 分层运行

从仓库根目录、使用已激活的 Python 运行：

```shell
python scripts/run_checks.py --profile core
python scripts/run_checks.py --profile regression
python scripts/run_checks.py --profile gui
python scripts/run_checks.py --profile full
python scripts/run_checks.py --profile performance
python scripts/run_checks.py --profile vvc-native
```

- core：单元、契约和导入边界，不要求原生逐块后端。
- regression：本次修复的严格门禁，包括四标准实际像素解码、GUI 异步与结果归属、取消、QML 真实像素/叠加/详情、VVC 原始 trace 对照。缺四标准素材或 VTM 时直接失败；任何跳过/预期失败也不能算通过。
- gui：包括 Widgets 和 Qt Quick 的界面测试；缺素材的情况按 pytest 如实跳过，不等同于验收通过。
- full：现有全套；large、serial 及缺后端/素材项目可能跳过，必须查看结果。
- performance：独立运行图层预算测试及 serial 用例。运行前停止编译等负载，不通过放宽阈值掩盖性能回退。
- vvc-native：独立的 ITU/JVET 原生素材门禁，要求已运行 `scripts/fetch_vvc_samples.py` 和 tracing VTM 构建。校验官方重建 MD5、CBS 字段、块 POC 对齐及实际界面；不接受跳过。详见 [原生 VVC 素材](vvc-native-samples.md)。

每次运行生成 `artifacts/checks/<profile>.xml` 与 `.json`，记录退出码、平台、依赖版本、通过/失败/错误/跳过/预期失败数量。结果文件在开始时刷新，零用例运行不能算通过。原始 pytest 退出状态保留；严格门禁额外拒绝跳过。

脚本默认使用 Qt offscreen + Quick software，适合功能自动化。**它们不验证 Windows GPU 帧时间、DPI、远程桌面和安装包。** `.github/workflows/gui-checks.yml` 在 Linux/Windows 运行基本功能检查；基础工作流不安装 VTM/VVenC，VVC 原生门禁仍需单独在配置好的机器运行。另有 Windows HEVC native 作业，构建并验证 libde265 internal+QP 后运行真实块和 GUI 检查。新增工作流尚需真实 CI 运行结果确认。

## 用例设计

1. 数据正确性：四标准调用 session.frame 获取真实像素，不以索引成功代替解码成功；格式描述覆盖采样格式和 8/10/12 位；检查 PyAV/原始平面保留 12 位样本。
2. 竞态：ManualRunner 控制新旧任务完成顺序；测试旧帧晚到、同帧切分量后详情晚到、失败候选会话保留原会话。队列用 Event 控制占用，验证 20 次连续请求只执行最新昂贵任务。
3. 功能：VVC Widgets 与 Quick 都实际打开、组合图层并点选详情；改变透明度不触发新底图解码；缺后端返回说明，不能抛渲染 NameError。
4. 几何与颜色：实际非方形块命中，未加载时不画虚构网格；source-over 合成与解析参考值比较，检查顺序和透明区域。
5. 取消：VTM 亮度/色度/几何通道与 trace 解析传播 Cancelled，不将取消缓存成解码错误；已有 runner 测试覆盖进程停止。
6. 性能：保留 UHD 200ms 图层预算；用户交互时序正确性用可控完成顺序，不依赖微小的 wall-clock 差异。

## 阶段基准与人工验收

```shell
python scripts/benchmark_pipeline.py tests/fixtures/vvc_ibc_off.266 --blocks --iterations 5 --output artifacts/pipeline-vvc.json
python analyze.py path/to/stream.mp4
python -m video_analyzer.gui.quick.app path/to/stream.mp4
```

基准脚本记录新会话的打开、索引、首帧、可选首次块提取时间、平台和实际可用性；不会清空 OS 缓存，不将结果标记为磁盘冷启动，也不声称测量了 UI/GPU。

Windows 实机还需检查：1080p/UHD、长 GOP/长流、不同显卡和驱动、100%/150%/200% DPI、多显示器、远程桌面、中文/空格路径、窗口缩放平移、连续跳帧和取消、缺后端、双树和坏流。分别记录 p50/p95、RSS、外部解码次数和丢帧；对照固定硬件上的 Widgets 基线。QML 原型通过这些门槛之前保留旧界面为默认。

## 长流解码与磁盘缓存检查

严格 regression 入口已增加 `test_sequential_pixels.py`、`test_vtm_disk_cache.py` 和 `test_trace_store.py`。它们检查真实 native 打开次数与逐平面像素，而不是通过宽松的耗时断言推测复用；检查 LRU 淘汰、新 provider、色度缓存单独淘汰、内容/后端/通道失效、非相邻 POC 重置、取消、截断、缓存损坏与配额。pytest 对每个测试隔离磁盘目录，避免之前的缓存使解码次数检查失真。

配置：

- `VIDEO_ANALYZER_TRACE_CACHE_DIR`：专用缓存目录。Windows 默认在 `%LOCALAPPDATA%/video-analyzer/vtm`；Linux 有 XDG_CACHE_HOME 时使用该目录，否则使用当前用户的临时目录子目录。
- `VIDEO_ANALYZER_TRACE_CACHE_MB`：持久索引预算，默认 1024 MiB；按最近访问时间尽力淘汰旧索引。请使用专用目录；缓存文件为内容寻址的 `.sqlite`，源文件不参与淘汰。
- 缓存只使用压缩文本与 SQLite，不加载 pickle。旧 schema、内容或解码器变化会使用不同索引。

索引预算不限制 VTM 首次解码生成的原始临时 trace；该文件可能很大，转换完成或取消后清理。超过索引预算/缓存不可写会退回逐请求扫描，因此不宣称所有环境都能永久避免重复解码。并发进程可重复构建同一索引，最终文件原子替换；总预算淘汰为尽力执行。

顺序解码保持现有输出序语义，尚未引入基于裸流时间戳的 seek。后退未缓存请求会重新打开和预滚；首帧仍可能等待完整索引。这些能力需在后续渐进索引和访问点工作中继续实现。

## HEVC 默认界面专项门禁

`python scripts/run_checks.py --profile hevc` 要求 libde265 internal+QP 和生成的 HEVC 素材；任何跳过都不能算通过。跨平台后端构建命令为 `python scripts/build_libde265.py --jobs 2`，详见 [Windows HEVC 指南](windows-hevc-blocks.md)。该后端已在当前 Linux 环境实际构建与重复构建，Windows 构建计划及打包资源路径有单元覆盖，但 Windows 实际编译/运行仍需 CI 或实机结果。

新增帧对齐检查会在 B 帧重排素材上比较真实显示位置，而非仅检查图层非空；VVC 还与 VTM 重建 Y 平面逐像素对比。界面用真实鼠标事件验证详情，覆盖缺后端、轻量索引升级、取消后恢复及播放等待叠加的时序。


工作区/解码阶段新增回归：

```sh
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software python -m pytest tests/gui/test_workspace_stages.py tests/unit/test_analysis_region.py tests/unit/test_stage_integrity.py -q
python scripts/run_checks.py --profile vvc-native
```

`vvc-native` 现在也要求六份原生素材的首帧/末帧预测、残差、环路滤波阶段核对通过，
需要用最新 `scripts/build_vtm.sh` 构建带只读分析补丁的 VTM。此门禁禁止跳过，素材与原始官方 hash 不变。
执行性能门禁时不要同时编译或运行原生解码验证。


Filmstrip / Intel 风格任务布局专项：

```sh
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software python -m pytest tests/gui/test_filmstrip_legend.py tests/gui/test_light_analysis_upgrade.py tests/unit/test_overlay_builder.py -q
```

覆盖可见帧请求边界、显示序映射、预览双上限、高位深下采样、主画面不被预览切帧、
图例清理及来源、任务布局、工作区恢复；性能仍使用原有门槛。


P0 语义回归与基线：

```sh
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software python -m pytest tests/unit/test_p0_navigation_features.py tests/gui/test_p0_workflow.py -q
python scripts/benchmark_analysis.py vendor/vvc-samples/STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit --out artifacts/benchmark.json
```

基线与性能门禁应串行运行，避免并发解码/编译影响数值。该基线隔离块/阶段缓存、不清 OS 页缓存，并分别记录主/子进程 RSS 与专属临时磁盘；不将单次短流结果视作长流或 Windows 性能承诺。

阶段停止与持久缓存专项：

```sh
python scripts/build_vtm.sh
QT_QPA_PLATFORM=offscreen python -m pytest tests/unit/test_stage_store.py tests/native/test_vvc_stage_cache.py tests/gui/test_native_stage_workflow.py -q
python scripts/run_checks.py --profile vvc-native
```

严格原生门禁覆盖目标停止、POC 重置、内存淘汰/重新打开后的磁盘复用、ALF 最终像素不一致后重采、输入/后端变化、取消和旧后端降级；纯单元检查覆盖格式、校验和、重建关系、配额和 schema 失效。测试隔离缓存目录与阶段预算，不继承其他测试的热数据。

`VIDEO_ANALYZER_STAGE_CACHE_DIR` 指定阶段缓存专用目录，默认是 VTM 缓存根目录下的 `stages`；`VIDEO_ANALYZER_STAGE_CACHE_MB` 默认 512 MiB，设 0 关闭持久化。该预算约束发布的 `.vastage` 文件，写入时淘汰旧项；临时压缩文件与块缓存另计。缓存由 JSON 和压缩原始平面组成，不含 pickle。命中缓存仍重新核对 ALF/最终像素。新版后端通过完成标记才允许写入持久缓存；旧后端完整流采集和内存缓存仍可用。

基准增加 `stage_execution`、真实原生启动次数、显式内存淘汰后的磁盘返回及新会话读取；取消测量预热最终像素并清除本次测试的阶段缓存。详见 [阶段缓存实施记录](p1-stage-cache.md)。

同坐标阶段对照专项：

```sh
QT_QPA_PLATFORM=offscreen python -m pytest tests/unit/test_stage_comparison_model.py tests/gui/test_stage_comparison.py -q
python scripts/run_checks.py --profile vvc-native
```

原生门禁纳入阶段对照界面，核对实际预测/残差/重建、各分量坐标与阶段差分。新增测试验证三视图缩放/平移和 ROI、边缘色度切回亮度、5×5 阵列、复制报告、换帧立即清旧、迟到结果/换源、取消后显式重试及播放期间不额外采集。六份官方素材首末帧同时核对 `stage_snapshot()` 的各分量样本与去块差分；12 位仅有合成模型覆盖，不算作原生 12 位门禁。说明见 [阶段对照记录](p1-stage-comparison.md)。

当前帧语法搜索回归：

```sh
QT_QPA_PLATFORM=offscreen python -m pytest tests/unit/test_syntax_search_model.py tests/gui/test_syntax_search_workflow.py -q
```

覆盖真实 VVC 树/ES 比特定位、同名字段路径、实际 AU 关联、范围切换、完整索引升级和请求归属；不以像素可解码代替语法可用。搜索测试不启动原生阶段采集。原生严格门禁已纳入该 GUI 工作流。
