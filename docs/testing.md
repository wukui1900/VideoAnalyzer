# 测试与 Windows GUI 验证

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
```

- core：单元、契约和导入边界，不要求原生逐块后端。
- regression：本次修复的严格门禁，包括四标准实际像素解码、GUI 异步与结果归属、取消、QML 真实像素/叠加/详情、VVC 原始 trace 对照。缺四标准素材或 VTM 时直接失败；任何跳过/预期失败也不能算通过。
- gui：包括 Widgets 和 Qt Quick 的界面测试；缺素材的情况按 pytest 如实跳过，不等同于验收通过。
- full：现有全套；large、serial 及缺后端/素材项目可能跳过，必须查看结果。
- performance：独立运行图层预算测试及 serial 用例。运行前停止编译等负载，不通过放宽阈值掩盖性能回退。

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
