# 分享分析采纳与代码核对记录

日期：2026-11-10。本次仅调整开发计划，没有修改运行时代码或实施下表待办。

后续资料：用户又提供了 [本地 Windows 启动诊断](2026-11-10-local-windows-startup-plan.md)，现行计划已加入环境定位、git 版本识别和面板构建专项。本记录的“未在 Windows 实机运行”指外部分享和本次云端核对，不否定已收到的用户本机摘要，也不表示已完成这些新问题的修复后复测。

## 来源与版本

- 来源：[VideoAnalyzer 代码审查与 Windows 桌面产品优化建议](https://chatgpt.com/share/6af27a3e-dce4-83ec-8ef0-1f54be910a1e)。已读取分享页内嵌的完整分析正文，不仅是链接预览。
- 原分析末尾明确的代码版本为 `3c7d3cbdf440`；本地核对版本为 `5806e8b`。两者之间已交付空窗口启动优化，见 [启动性能记录](../windows-startup-performance.md)。不能将旧版本的剩余问题直接覆盖新交付记录。
- 提取的 UTF-8 正文 SHA-256：`663aa90ea27d5311a5e7e08b39235cd2b266943ced8a94430837ee6775bcd25d`。部分原始引用卡片/文件名未进入文本，因此下表使用本地代码核对所得的文件链接，不补造缺失引用。
- 原分析关于“领先 main 10 个提交”的描述未重新核验，不作为排期依据；它未在 Windows 实机运行的范围说明继续保留。

## 结论采纳表

“确认”表示存在对应代码路径，不等于本轮已新增真实长流或 Windows 复现。[主计划现行排期](../intel-vpa-gap-plan.md#current-priorities) 是后续执行依据。

| 分析建议 | 当前代码核对 | 采纳与修正 |
|---|---|---|
| 临时 ES 缺少终态清理 | 确认：[会话](../../src/video_analyzer/core/session.py) 创建自有 `va_*/es.*`，但无终态 `close()`/所有权配对；[Widgets](../../src/video_analyzer/gui/main_window.py)、[Quick](../../src/video_analyzer/gui/quick/app.py) 退休会话主要清缓存 | **L1 / P0**。覆盖创建失败、候选取消、换源和 CLI/GUI 退出；先退休消费者，再释放句柄、删自有快照。缓存清理不是销毁，不能直接加 unlink；调用方文件不删 |
| 缺失 PTS/DTS 被压缩移位 | 确认：[收集函数](../../src/video_analyzer/demux/ffmpeg_demux.py) 分别过滤 `None`；[模型](../../src/video_analyzer/models/stream.py) 不接受逐条空值；[索引](../../src/video_analyzer/core/index_builder.py) 按 AU 下标读取 | **T1 / P0**。保存原始 packet 序列、缺失及来源，建立 packet→ES/AU→picture 证据；仅保留空值仍不证明 packet 与帧一一对应 |
| 时间基误用帧率倒数 | 确认：收集函数使用 `1/track.frame_rate`；[PyAV](../../src/video_analyzer/adapters/pyav/probe.py) 与 [ffprobe](../../src/video_analyzer/adapters/ffmpeg/probe.py) 的时间戳返回契约未携带真实 stream time_base | **T1 / P0**。使用所选流的真实有理数时间基，缺失保持未知；IVF 已按 header 保留真实时间基，不能重置为 fps 推测 |
| 时间错误影响码率分析 | 风险成立，但 [现有统计](../../src/video_analyzer/core/statistics.py) 主要用名义帧率估算，并没有消费上述 time_base | 不宣称所有码率图已经被错误 time_base 算坏。T1 后续区分真实时间轴与名义帧率估计，不把时序修复当作 HRD 已实现 |
| VVC POC 与身份约束不足 | 确认：[VVC 回调](../../src/video_analyzer/syntax/registry.py) 仍返回 LSB；[显示序](../../src/video_analyzer/core/poc.py) 按 IDR 域排序，限制已在原计划说明 | **D1a / P0**。先加可信度/拒绝歧义关联，再分增量修规范状态机；不把所有 VVC 一概标错，不把短样本外推到回绕/多层，不阻塞 AVC/HEVC 独立交付 |
| IVF 整文件读取和拼接 | 确认：[demux](../../src/video_analyzer/demux/ffmpeg_demux.py) `read_bytes()`；[IVF](../../src/video_analyzer/demux/ivf.py) 收集载荷后 join | **IO1 / P1**。有界读写、增量时间/字节索引、取消和原子清理；保留完整帧/截断告警语义，截断和用户取消分别处理 |
| 首图等待初始索引完成 | 确认：[prepare_session](../../src/video_analyzer/core/preparation.py) 完成初始索引/统计后才提交，随后加载首帧 | **PERF1 / P1**。原分析的“完整初始索引”应理解为初始扫描/索引结束：AVC/HEVC 已可使用 light，索引已有 mmap，并非所有路径都等完整深度分析。目标是渐进首图，不是从零做异步打开 |
| 缺可靠随机访问 | 确认：[顺序解码器](../../src/video_analyzer/adapters/pyav/decode.py) 后退未命中时关闭重开；VTM 已有目标停止及持久缓存 | **PERF1b / P1**。补访问点、依赖预滚和区间缓存，不重复已有常驻上下文/停止/缓存，不以最近 I 帧和任意 ES 裁剪替代规范 seek |
| 两前端控制逻辑分散 | 会话、请求、块加载/选块/统计分别维护；但 [准备流程](../../src/video_analyzer/core/preparation.py)、[请求归属](../../src/video_analyzer/core/presentation.py)、[共享提取](../../src/video_analyzer/gui/block_requests.py) 已存在 | **APP1 / P1**。先抽取三个具体工作流到 Qt 无关服务。文件行数不是重写理由，不重新设计已有底层管线，不全面迁到 QML |
| 不可变 AnalysisSnapshot | 方向采纳；分享示例含可变 dict/缓冲，`dataclass(frozen=True)` 本身不能保证嵌套不可变 | 快照需身份/来源/可用性、只读容器与缓冲及 L1 资源寿命；共享已有缓存，不每次深拷贝整帧；未知身份明确保留未知 |
| 优先级、任务集合、局部取消 | [TaskRunner](../../src/video_analyzer/gui/workers.py) 已有线程池及按 key 合并/取消，两前端仍有分散的 busy/状态回调 | **TASK1 / P1** 承接 U1。补任务身份、优先级/占用、请求取消与最终退出的区分；避免无关任务互相取消、旧结果抹去新状态，不从零做异步任务 |
| 显式能力契约 | [FeatureStatus](../../src/video_analyzer/models/features.py)、[能力呈现](../../src/video_analyzer/gui/capabilities.py) 已区分若干不可用状态，provider 特有接口仍动态发现 | **CAP1 / P1** 统一后端声明、构建/运行就绪和帧字段可用性；不是删除所有 `getattr`，也不强迫所有 provider 实现假接口 |
| 统一资源预算 | [配置](../../src/video_analyzer/core/config.py)、会话和前端有各自缓存限额，尚无统一会话/子进程/临时磁盘账本 | **RES1 / P1** 先观测再协调配额。640MiB/512MiB 是部分缓存上限，不代表空窗口已占用这些内存；受管字节、RSS 和共享数据分别统计 |
| 原生 worker 隔离 | `5806e8b` 已隔离 [启动探测](../../src/video_analyzer/adapters/probe_process.py)；[HEVC bindings](../../src/video_analyzer/adapters/libde265/bindings.py) 仍进程内加载，VTM/inspect 已是外部进程 | 解码隔离另做性能原型及恢复验收；访问违规是架构风险，本轮未复现原生崩溃。启动探测隔离不等于解码隔离 |
| Windows 目录 | [core TOML](../../src/video_analyzer/core/config.py) 默认 XDG/`~/.config`；[Widgets 偏好](../../src/video_analyzer/gui/workspace.py) 使用 QSettings；VTM 缓存已有 LOCALAPPDATA | **WIN1b / P1** 统一分类目录及可控迁移；不混为“所有配置都写 Linux 目录”，不盲目覆盖设置 |
| Windows 打包与 Quick | [当前 spec](../../packaging/video_analyzer.spec) 排除 QtQuick/Qml；[CI](../../.github/workflows/gui-checks.yml) 主要 offscreen/software | 当前 Widgets 包的排除是明确取舍，不是已确认的 Widgets 打包缺陷。Quick 正式包需独立配置；原生 Qt/DPI/多屏/干净机器、依赖/许可证及后端版本清单持续验收 |
| 导出取消不一致 | 确认：[Widgets 包装](../../src/video_analyzer/gui/main_window.py) 丢弃 cancel；[JSON](../../src/video_analyzer/export/json_export.py) 构建/写出及 [YUView CSV](../../src/video_analyzer/export/yuview_csv.py) 块提取/写出也缺全链路接口 | **E0 / P0** 承接 E1c，不只改包装器。已有 ES/PNG/NAL/当前帧统计的原子/取消路径复用；源/ES 保护与资源租期共同验证 |
| 图层、块预览/统计、PSNR、NAL | 已有相应子项，原分享亦认可；当前状态见 [矩阵](../intel-vpa-feature-matrix.md) 与主计划进度 | 保留成果，不计为从零待办。高级颜色/数字控件不抢占资源和时序修复优先级 |
| 树、引用、QM、bits、CABAC、双流 | 缺口与主计划大体一致；分享不提供额外原生树/符号/比特数据 | 沿用 D2/D3/A2/A4b/N1/R2 等编号，移至 P2/P3；真实树不从叶块猜，bits 不均摊帧大小；R2a 最终像素比较在身份/对齐可信后可独立推进 |

## 调整后的取舍

1. L1、T1、D1a 保护、E0 进入近期正确性主线。Windows 空窗口问题继续收集本机证据，不以 Linux 加速关闭它。
2. 分享的三个 PR 建议细化为资源、时间元数据、帧关联保护、公共导出、共享 coordinator 几个可审查增量；完整 VVC 状态机和全部 Mixin 抽取不放进一个巨型 PR。
3. 端到端性能覆盖所有权、打开、IVF 与访问点；已有轻量索引、顺序复用、共享提取、目标停止及缓存继续使用，资源与任务账本基于真实占用。
4. 100ms 交互/200ms 取消反馈是待 Windows 校准目标，不是已达成指标，不替换或放宽既有 200ms 图层门禁。
5. Windows 产品化贯穿每批；保留默认 Widgets，Quick 先共享业务服务再补 UI，包形态和后端分别验收。

本次没有实施新功能或修复上述确认问题，也没有重跑运行时测试。`5806e8b` 的 **812 通过 / 54 跳过**及启动基准属于已有记录；本次仅检查计划引用、代码证据与任务编号的一致性。
