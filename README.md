# Video Analyzer

码流可视化分析工具。输入 MP4/TS/MKV 或裸流，抽取 ES，
展示所用的编码算法工具、逐帧解码图与逐块叠加分析。

对标 [Elecard StreamEye](https://elecard.com/products/video-analysis/streameye-studio) 与
[ViCueSoft VQ Analyzer](https://medium.com/vicuesoft-techblog/vq-analyzer-guided-tour-in-loop-filtering-da04c311e60d)。

**形态**: PySide6 桌面应用 + Python 分析库 + CLI
**状态**: 已实现四标准分析、CLI 与 Widgets GUI；Windows Qt Quick 界面处于验证阶段。

---

## 当前进展

实现位于 `src/video_analyzer/`，测试位于 `tests/`。以下规格文档记录设计依据。

| 文档 | 内容 |
|---|---|
| [`.specify/memory/constitution.md`](.specify/memory/constitution.md) | 项目章程：8 条不可协商原则 |
| [`specs/ROADMAP.md`](specs/ROADMAP.md) | 四个版本的划分与跨版本不变量 |
| [`specs/001-avc-core-mvp/`](specs/001-avc-core-mvp/) | v0.1 完整规格（spec/plan/research/data-model/contracts/tasks，118 个任务） |
| [`specs/002-hevc-analysis/`](specs/002-hevc-analysis/) | v0.2 HEVC（spec + plan；research/tasks 待 v0.1 交付后细化） |
| [`specs/003-av1-analysis/`](specs/003-av1-analysis/) | v0.3 AV1（spec + plan） |
| [`specs/004-vvc-analysis/`](specs/004-vvc-analysis/) | v0.4 VVC（spec + plan） |

v0.2–v0.4 的 plan 已包含架构增量、Constitution Check、Phase 0 待验证项与风险表；
其 `research.md` 与 `tasks.md` 按 spec-kit 流程在各自阶段启动时产出。

Windows 重构进展见 [实施状态](docs/windows-gui-status.md)，执行顺序见 [实施计划](docs/windows-gui-implementation-plan.md)，测试与基准命令见 [测试指南](docs/testing.md)。
`python analyze.py` 空窗口启动优化和 Windows 原生诊断命令见 [启动性能说明](docs/windows-startup-performance.md)。
PATH 含多个 Python/项目虚拟环境时，先确认解释器与 `video_analyzer` 包来源；用户本地慢启动、git 版 FFmpeg 及环境定位的后续排期见 [Windows 本地诊断](docs/reviews/2026-11-10-local-windows-startup-plan.md)。

入口错误现会显示实际解释器并区分缺项目/GUI 依赖与内部导入错误；FFmpeg git/N/vendor 构建按库 API 和必要特性核验，不把日期当发布版本。逐面板启动计时和本批验证见 [交付记录](docs/reviews/2026-11-10-startup-and-overlay-fixes.md)；叠加层切帧的并行调度与原生冷请求限制见 [切帧性能记录](docs/overlay-frame-performance.md)。

---

## 设计概要

三层解析架构，彼此独立可降级：

```
容器层   MP4·TS·MKV·裸流  →  ElementaryStream (Annex-B/OBU + 时间戳)
           │
   ┌───────┼────────────────┬──────────────────┐
   ▼       ▼                ▼                  ▼
语法层   自研比特流解析     像素层  FFmpeg     逐块层  参考软件/side data
NAL/参数集/slice header     单帧解码          CU 划分/MV/QP/工具标志
→ 语法树（含比特偏移）      → DecodedFrame    → BlockOverlay（标准无关）
   │                        │                  │
   └────────────────────────┴──────────────────┘
                            ▼
              索引 + 缓存 + 会话状态（按需加载）
                            ▼
              ┌─────────────┴──────────────┐
              ▼                            ▼
        PySide6 GUI                   CLI + 导出
        （薄展示层）              JSON / YUView CSV / PNG
```

分层的理由写在章程里，简要说：语法层不依赖解码，所以坏流也能分析；
容器与 ES 解耦，所以新增容器不动分析器；外部工具包在 adapter 后面，
所以缺 FFmpeg 也能启动。

## 版本路线

**H.264 由 FFmpeg 完全支持，其余标准从开源软件获取。**

| 版本 | 标准 | 逐块数据来源 | 集成方式 | 状态 |
|---|---|---|---|---|
| v0.1 | H.264/AVC | FFmpeg side data（`export_mvs` + `venc_params`） | 子进程 | ✅ 本机实测可用 |
| v0.2 | HEVC/H.265 | libde265 `internal` 的 `de265_internals` API | C API 绑定 | ✅ API 已核实 |
| v0.3 | AV1 | libaom `examples/inspect.c` → JSON | 子进程 | ✅ 源码已确认 |
| v0.4 | VVC/H.266 | VTM `D_BLOCK_STATISTICS_*` → VTMBMS 文本 | 子进程 | ✅ 源码已确认 |

四标准的语法层都可用 `ffmpeg -bsf trace_headers` 做正确性比对基准
（CBS 含 h264/h265/h266/av1 语法模板）。差异全在逐块层：H.264 有现成 side data，
其余三个引入开源软件。四条路径已核实到接口级；所需构建选项和补丁由各后端构建脚本管理。
HEVC 块级 QP 需要 internal+QP 后端，VVC 中间阶段需要带只读分析补丁的 VTM。

依据见 [research.md §3–4](specs/001-avc-core-mvp/research.md)，均为源码级核对或本机实测。

## 明确不做

原路线不包含编码/转码、传输流合规校验（TR 101 290）、网络流实时抓取、SSIM/VMAF、AVS3/APV。
最新 Intel Video Pro Analyzer 对标要求扩展了原范围：已加入参考 YUV 的分量 PSNR/样本差分；
VP9、MPEG-2、双码流和解码内部阶段检查已纳入差距清单，尚未完成，不能据此宣称支持。
详见 [Intel 功能和界面对照](docs/intel-vpa-feature-matrix.md)。

## 参考 YUV 与显示检查

Widgets 工具栏支持 YUV/Y/U/V、Rec.601/709/2020、直接 RGB/BGR 映射、画面/标注开关和原始采样表。
“参考 YUV 比较”面板支持固定格式 planar/NV12、顺序/帧偏移、PSNR、分量差分和首个差异查找。
参考文件格式、裁剪、位深和时间对齐必须匹配；不支持的格式会报错，不填充假样本。

```shell
va picture input.mp4 --frame 0 --component Y --out frame-y.png
va compare input.mp4 --reference reference.yuv --order display --frame 0 --json
va compare input.mp4 --reference reference.yuv --first-difference --json
```

已接入六份 ITU/JVET 官方原生 VVC `.bit` 素材并验证 113 帧重建哈希、语法和逐块链路；
下载、VTM 构建、支持范围和 IBC 限制见 [原生 VVC 素材指南](docs/vvc-native-samples.md)。

---

## 安装

前置：Python 3.11+、FFmpeg 8.x 在 PATH 中。

```bash
pip install -e .                      # 核心：CLI + 语法层 + 统计
pip install -e ".[gui]"               # 加图形界面
pip install -e ".[gui,blocks]"        # 加逐块叠加分析（推荐）
```

依赖是分层的，缺哪个只影响对应功能 —— `va doctor` 会如实列出可用性：

| 依赖 | 缺失时受影响的功能 |
|---|---|
| FFmpeg | 容器解封装、像素解码、逐块分析（**语法层与工具识别不受影响**） |
| PySide6 + pyqtgraph | 仅图形界面；CLI 全部可用 |
| PyAV | 仅逐块叠加、宏块详情、YUView CSV 导出 |

PyAV 是逐块分析的额外依赖：MV 与块级 QP 存在 libavcodec 的 side data 结构里，
而 ffprobe 只报 side data 类型不导出内容（实测 8.0.1）。

搭建与验收步骤见
[`specs/001-avc-core-mvp/quickstart.md`](specs/001-avc-core-mvp/quickstart.md)。

## Windows GUI 验证版

默认界面仍为 Widgets：`python analyze.py path/to/stream.mp4`。
Qt Quick 原型：`python -m video_analyzer.gui.quick.app path/to/stream.mp4`。
原型支持画布缩放/平移、帧导航、多图层、分量切换及选块详情，
尚未迁移完整语法树、统计和导出界面；Windows GPU 和安装包验收前不替换默认入口。

HEVC 能显示画面但没有叠加/块详情时，按 [Windows HEVC 后端指南](docs/windows-hevc-blocks.md) 检查 libde265 internal+QP；普通 FFmpeg/PyAV 安装不能替代该后端。


当前重点完成公共工作流和 VVC 解码阶段：工作区保存/恢复（`.vawork`）、最近文件、F11 专注查看、
像素网格/数值、Shift 区域统计、原始字节分页，以及统一分析模式。
带只读采集补丁的 VTM 可显示真实预测、带符号残差、重建、逆 LMCS、去块、SAO、ALF 阶段；
阶段数据必须通过完整覆盖、预测重建关系及最终像素核对。详细限制见
[工作台说明](docs/workbench-modernization.md#公共工作流与-vvc-解码阶段)。

顶部 Filmstrip 现在支持真实画面预览、按需可见帧生成及独立缓存。
工具栏“任务布局”可切换浏览、块分析、解码阶段；分析模式配有真实图例、各层来源和 QP 色标。

P0 首批优化已接入：显示序播放/导航、GOP 估计标记、真实阶段后端探测、画布常驻控制、固定像素与采样放大。流分析 JSON 更新为 1.1；兼容性、基线与已知边界见 [P0 实施记录](docs/p0-implementation.md)。

阶段性能优化已接入：新版 VTM 在目标帧完整完成后停止；阶段平面有内存和有界磁盘缓存，返回已分析帧、重新打开文件时可复用。缓存命中仍核对最终像素，旧后端保留完整流采集路径。配置和验证见 [阶段停止与持久缓存](docs/p1-stage-cache.md)。

启动、帧索引和逐块提取的优化及 Windows 后端更新要求见 [VVC 响应优化](docs/vvc-responsiveness.md)。

Windows 上 VVC 叠加层仍慢时，需同步更新原生 VTM 后端以启用增量块解码；构建命令、三轮对比数据和剩余限制见 [VVC 增量块会话](docs/vvc-incremental-blocks.md)。仅更新 Python 不会让旧 `DecoderApp.exe` 获得这项能力。

会话现支持终态 `close()`/上下文管理器：关闭、换源或候选打开取消后回收自建临时 ES，并等待在途消费者；显式 `es_out` 保留。`clear_caches()` 继续保留会话，详见 [资源所有权与关闭](docs/session-lifecycle.md)。

VVC 新增受限单层、内嵌 PH 的完整 POC 推导与身份保护，CRA/GDR 不作 IDR 重置，未知身份或原生块 POC/序号错配时拒绝关联。帧表及 `frames --json` 显示依据；VVC 全报告尚未纳入 1.5，改为明确返回不支持并保留旧目标。见 [VVC 身份与验收范围](docs/vvc-picture-identity.md)。

分析报告 1.5 覆盖 AVC/HEVC：完整 H.264 普通渐进、受限 HEVC 单层渐进索引在核对 ES、包/AU 和完整头部后恢复原始时间，并给出逐图像来源；HEVC 包含实际 VPS 引用与摘要。轻量索引、其他编码或未验证结构仍显示未知。见 [时间戳迁移](docs/timestamp-evidence.md)、[抽取证据](docs/packet-es-lineage.md)、[H.264 关联范围](docs/frame-timestamp-association.md) 和 [HEVC 关联范围](docs/hevc-timestamp-association.md)。

阶段导航新增同坐标三视图：预测/有符号残差/重建算式，以及逆 LMCS、去块、SAO、ALF 的相邻阶段差分。缩放、固定像素、局部采样与 ROI 联动；播放时暂停阶段采集。入口为画布“详情”或 `Ctrl+Shift+D`，见 [阶段对照说明](docs/p1-stage-comparison.md)。

当前帧语法可用 `Ctrl+F` 搜索、`F3`/`Shift+F3` 切换匹配，联动精确树节点与 ES 字节。搜索限定关联 AU 的已解析字段，推导值和不完整结果有明确标记，见 [语法搜索说明](docs/p1-syntax-search.md)。

默认 Widgets 界面的块划分边界保持 1 屏幕像素，QP 热力图在放大后显示实际数值；
块详情新增实际邻域/选块小图、分区和 MV。HEVC 连续提取复用解码器，已生成图层有界缓存，
切帧可取消过期提取。验证范围、VVC 冷跳转限制及 Intel 对标缺口见 [块叠加与详情改进](docs/block-inspection.md)。

Qt Quick 原型现已共用细边界、缩放 QP 数字、邻域/选块小图与详情字段，并共享块提取及图层缓存。
两种界面均支持数字密度和选块放大；CSV 使用对应编码的量化范围，AV1 标为 QIndex。

已从 Intel 原站归档 [Video Pro Analyzer User Guide 2.3.0](docs/references/intel-video-pro-analyzer-user-guide-2.3.0.pdf)。
按原文页码核对后的缺项、界面目标、数据依赖、实施批次与验收条件见 [界面与功能完善计划](docs/intel-vpa-gap-plan.md)。
