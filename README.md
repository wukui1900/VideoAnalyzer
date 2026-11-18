# Video Analyzer

码流可视化分析工具。输入 MP4/TS/MKV 或裸流，抽取 ES，
展示所用的编码算法工具、逐帧解码图与逐块叠加分析。

对标 [Elecard StreamEye](https://elecard.com/products/video-analysis/streameye-studio) 与
[ViCueSoft VQ Analyzer](https://medium.com/vicuesoft-techblog/vq-analyzer-guided-tour-in-loop-filtering-da04c311e60d)。

**形态**: PySide6 桌面应用 + Python 分析库 + CLI
**状态**: 已实现四标准分析、CLI 与 Widgets GUI；Windows Qt Quick 界面处于验证阶段。

---

## 安装与启动

以下命令均在**仓库根目录**执行。需要 Python 3.11+（建议 64 位 Python 3.12）及 PATH 中可用的 `ffmpeg`、`ffprobe`；建议使用 FFmpeg 8.x。git/N/vendor 构建按实际库 API 与特性核验，版本日期不代表所有解码能力可用。

### Windows：推荐独立环境

先安装 Python 和 FFmpeg，再在 PowerShell 执行；`py -3.12` 要求已安装 Python 3.12 和 Python Launcher，没有 Launcher 时可换成所选 Python 的完整路径。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui,blocks]"
ffmpeg -version
ffprobe -version
.\.venv\Scripts\va.exe doctor

# 先打开空窗口，也可在窗口中按 Ctrl+O 选择文件
.\.venv\Scripts\python.exe .\analyze.py
# 或直接打开文件；路径包含空格时保留引号
.\.venv\Scripts\python.exe .\analyze.py "D:\videos\sample.mp4"
```

这些命令不依赖虚拟环境激活脚本，也不会误用 PATH 中其他项目的 Python。已有环境可直接使用其 `python.exe` 安装和启动；始终使用**同一个解释器**执行 `-m pip` 与 `analyze.py`。入口报错会显示实际解释器和包来源，缺包时应先核对环境。

### Linux

需要系统提供 Git、FFmpeg 和 Qt 所需的桌面运行库；构建原生后端时还需要 CMake 和 C++ 编译器。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[gui,blocks]"
ffmpeg -version
ffprobe -version
.venv/bin/va doctor
.venv/bin/python analyze.py "path/to/sample.mp4"
```

只需 CLI/语法分析时安装 `python -m pip install -e .`；需要 GUI 时选择 `.[gui]`，通常建议 `.[gui,blocks]`。Python 安装项与外部分析后端分别安装：

| 组件 | 用途与安装建议 |
|---|---|
| PySide6 + pyqtgraph（`gui`） | 桌面界面；未安装仍可使用 CLI |
| PyAV（`blocks`） | AVC 的 MV/QP side data；也用于可用时的像素解码和容器抽取路径 |
| FFmpeg / ffprobe | 输入探测、容器解封装和像素解码等；实际支持取决于构建 |
| libde265 internal+QP | HEVC 的块划分、QP、MV；按 [Windows HEVC 指南](docs/windows-hevc-blocks.md) 安装，普通 DLL 不一定含所需接口 |
| libaom inspect | AV1 逐块分析；Unix 构建入口为 `scripts/build_libaom.sh` |
| 带项目补丁的 VTM | VVC 逐块及内部阶段分析；安装/更新方式见下节 |

`pip install` 不会自动编译或下载上述原生后端。**能显示画面，不代表块数据或内部阶段已就绪**；`va doctor` 用于检查通用工具能力，VVC 新版后端还需单独核验。

## VVC / H.266 后端安装与更新

VVC 顺序切帧的增量解码，以及最新的受限 IDR 冷跳加速，需要与当前代码匹配的 `DecoderApp.exe`。**只执行 `git pull` 或更新 Python 包，旧 exe 不会自动获得新能力。** 更新前关闭正在使用后端的程序。

Windows 可选以下方式：

- **使用已验证产物**：从 [Windows VVC 专项产物](https://github.com/wukui1900/VideoAnalyzer/actions/runs/43359647259/artifacts/14007562991) 下载并解压，将其中 `vendor/vtm/DecoderApp.exe`、`COPYING`、`build-manifest.json` 一起放到本地 `vendor/vtm/`。产物保留 30 天；过期后可按下方命令自行构建。
- **自行构建**：安装 Git、Visual Studio 2022 C++ Build Tools（桌面 C++ 工作负载及 x64 工具链），在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -m pip install "cmake>=3.26,<4"
# 让当前 PowerShell 能找到安装在该环境中的 cmake；不修改系统 PATH
$env:Path = (Resolve-Path .\.venv\Scripts).Path + ";" + $env:Path
.\scripts\build_vtm.ps1
```

两种安装方式完成后都应执行：

```powershell
.\.venv\Scripts\python.exe scripts/verify_vtm_build.py
.\.venv\Scripts\python.exe .\analyze.py "D:\videos\sample.266"
```

核验检查固定源码、补丁摘要、exe 摘要及实际通道，失败时先更新对应后端。构建脚本支持从已有项目补丁继续升级；源码版本不同或有冲突时会保留源码并报错，不要直接删除有本地修改的目录。

若使用其他目录中的后端，可为当前 PowerShell 指定；同时向核验脚本传入同一路径，相邻目录中须有匹配的构建清单：

```powershell
$env:VIDEO_ANALYZER_VTM_DECODER = "C:\tools\vtm\DecoderApp.exe"
.\.venv\Scripts\python.exe scripts/verify_vtm_build.py --decoder $env:VIDEO_ANALYZER_VTM_DECODER
```

Linux 可用 `.venv/bin/python -m pip install "cmake>=3.26,<4"`，再执行 `bash scripts/build_vtm.sh`；脚本固定 VTM 版本并检查分析通道。完整支持范围、IBC 限制和官方样本见 [VVC 素材指南](docs/vvc-native-samples.md)。

固定右侧／底部的显示裁剪现已支持，例如编码画布 `544×960` 从右侧裁掉 4 像素后显示 `540×960`。更新 Python 代码并重启即可使用此修复，无需为裁剪修复重新编译 VTM；IDR 加速的后端更新要求仍如上。左侧／顶部裁剪、缩放和动态格式尚未覆盖时会明确提示，详见 [VVC 裁剪支持](docs/vvc-conformance-window.md)。

## 日常使用

1. **打开与定位**：启动默认 Widgets 界面，按 `Ctrl+O` 打开视频/裸流，在帧表或 Filmstrip 选帧；`Left` / `Right` 前后逐帧，`Shift+Left` / `Shift+Right` 前后 10 帧。留意显示序与解码序，导出时按所选顺序解释帧号。
2. **查看叠加层**：在“分析模式”选择划分、QP 或运动矢量，使用“任务布局”切换浏览/块分析/解码阶段。先只选需要的图层；放大画面查看小块、QP 数字，并按需调整数字密度。
3. **检查块详情**：点击画面中的块，查看邻域/选块小图、位置、尺寸、QP、MV 和数据来源。缺失字段保持不可用；AV1 量化值为 QIndex，不能当作 AVC/HEVC/VVC QP 比较。
4. **检查语法与阶段**：`Ctrl+F` 搜索当前帧已解析语法，`F3` / `Shift+F3` 切换匹配。VVC 内部阶段需兼容后端；按需打开阶段导航和对照，平时使用最终重建画面即可。
5. **保存与导出**：用 `.vawork` 保存工作区配置，恢复时仍需原视频文件；需要可分享的图像/数据时使用 PNG、块数据或分析导出。参考 YUV 比较前先核对尺寸、位深、采样格式及帧偏移，不能把未对齐的差异当作解码错误。

块划分采用黑色细线，子分区使用黑色虚线。块类型叠加层按预测方式着色。时间线支持 QP/QIndex 和一秒滚动码率，Ctrl+滚轮缩放，Shift+拖动选择帧区间。双码流与缓冲分析的范围见 [StreamEye 对标实施计划](docs/streameye-workflow-plan.md)。

### CLI 示例

以下为未激活环境的 Windows 命令；Linux 将 `.\.venv\Scripts\va.exe` 换成 `.venv/bin/va`。`blocks` 和 `picture` 的 `--frame` 默认指**从 0 开始的解码序号**；`blocks` 可加 `--display-order` 改按显示序选帧。

```powershell
.\.venv\Scripts\va.exe doctor --json
.\.venv\Scripts\va.exe probe "input.mp4" --json
.\.venv\Scripts\va.exe frames "input.mp4" --limit 20 --json
.\.venv\Scripts\va.exe blocks "input.mp4" --frame 0 --json
.\.venv\Scripts\va.exe picture "input.mp4" --frame 0 --component Y --out frame-y.png
```

更多子命令可执行 `va --help` 或 `va <子命令> --help`（使用上方对应环境的 `va` 路径）。VVC 可使用逐帧/逐块等已支持入口；目前 `va analyze` 的完整报告不覆盖 VVC，详见 [身份与验收范围](docs/vvc-picture-identity.md)。

## 性能建议与排错

- **浏览优先**：先关闭不需要的叠加层和内部阶段，定位后再开启。逐块/阶段分析需要实际解码，播放速度可能低于视频帧率；遇到长请求可用窗口的“取消”按钮停止任务。
- **顺序查看优先复用**：新版 VTM 顺序前进会复用解码上下文，已完成帧的缓存可用于回看。首次提取、未缓存后退和远跳应分别评估；不要把反复清缓存当作日常提速操作。更换源文件/后端版本后，缓存失效并重新提取是正常行为。
- **正确理解 IDR 加速**：仅对完整身份索引已确认的单层、单 slice、内嵌 PH、IDR_N_LP 开放；程序自动选择，不需要手工传跳帧参数。单 GOP、没有更近可用 IDR 或旧后端仍需依赖预滚；像素与阶段路径尚未使用该快路径，不能承诺任意跳转即时完成。

Windows 同机三组成对多 IDR 测试中，冷请求中位约 **9.31s → 2.03s**，未缓存块后退 **6.91s → 3.30s**，每轮块重建 **117 → 21 帧**；VVC 专项 98 项检查通过。素材为官方 1080p 样本重复三次的派生测试流，不代表所有视频或用户硬件。新后端更新步骤、原始报告和后续计划见 [IDR 冷访问优化](docs/vvc-idr-access-performance.md)；全量 CI 的既有失败也在该文档单列。

| 现象 | 建议检查 |
|---|---|
| `No module named video_analyzer` / GUI 依赖缺失 | 查看入口显示的解释器；用同一解释器重新安装 `.[gui,blocks]`，避免调用其他项目环境的 `python` |
| 空窗口尚未打开文件就卡 | 与视频提取分开定位，按 [启动性能说明](docs/windows-startup-performance.md) 对比默认布局/已保存布局，记录解释器、Qt、DPI 和心跳 |
| 画面正常，但没有划分/QP/块详情 | 核对相应编码的原生后端和界面给出的不可用原因；VVC 额外运行构建核验，不只看 FFmpeg 能否播放 |
| VVC 一直显示正在提取块数据 | 先核验正在使用的 exe，确认没有环境变量指向旧后端；区分顺序前进、冷跳、后退，并记录编码、分辨率/位深和目标帧号。未知身份或不支持的工具组合不能靠强制关联取数 |
| Windows 控制台出现 `UnicodeEncodeError` | 可在当前 PowerShell 设置 `$env:PYTHONUTF8 = "1"` 后重跑诊断命令；该设置只影响当前终端及其子进程 |

需要提交性能反馈时，可在 Windows 运行下面的诊断脚本。第二条示例要求视频至少 32 帧；按实际帧数调整 `--frames`。它会自动启用 QP 并测量真实 GUI Paint，首个导航前清理其诊断会话的应用缓存/上下文并使用私有磁盘缓存，不清 OS 缓存，也不删除个人缓存。

```powershell
.\.venv\Scripts\python.exe scripts/benchmark_gui_startup.py --runs 3 --seconds 3 --fresh-layout --exercise-panels --output artifacts/windows-startup.json
.\.venv\Scripts\python.exe scripts/benchmark_gui_frames.py "D:\videos\sample.266" --runs 3 --cold-start --frames "31,16,1,2" --require-incremental --out artifacts/windows-vvc-frames.json
```

反馈时附上生成的 JSON 和 `va doctor --json` 输出，并说明卡在空窗口、首次打开还是切帧阶段；报告包含本地路径、环境及源文件摘要，分享前可检查这些信息。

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

Windows 上 VVC 叠加层需同步更新原生 VTM 后端以启用增量块解码及受限 IDR 冷跳；当前安装步骤见上方“VVC / H.266 后端安装与更新”，最新验收见 [IDR 冷访问优化](docs/vvc-idr-access-performance.md)，顺序解码原理见 [VVC 增量块会话](docs/vvc-incremental-blocks.md)。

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
