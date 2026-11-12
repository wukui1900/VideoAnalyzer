# HEVC 单层渐进编码图像时间关联（T1b.2b.1）

2026-11-12，基于 `bb1f1e3`。本批复用已有同次抽取、ES 摘要和包/AU 范围保护，增加独立的 HEVC 图像核验分支。H.264 路径保留，VVC/AV1 不按 HEVC 的规则开放时间。

## 开放范围与拒绝条件

完整索引、PyAV `hevc_mp4toannexb` 同次抽取，以及单包单 AU 的单层渐进编码图像可以进入核验。时间来自原始包，缺失字段不填零；轻量索引和 CLI 独立抽取/探测继续保持未知。关联对象仍以 `subject=primary_coded_picture` 明确编码图像语义，不代表解码输出、显示、像素、块或阶段身份。

准入按实际解析的 PTL 和参数集字段判断，不能根据编码器参数、文件名或播放器显示的 profile 名称推断。当前规则接受 profile_idc 1/2/3，并要求 VPS/SPS 的 progressive、frame-only 标志明确为 1，interlaced 为 0，profile space 为 0；色度为 4:2:0、位深 8/10，POC LSB 位宽和 CTB 尺寸有效。正向样本覆盖 Main 和 Main10；请求 `mainstillpicture` 的本机编码样本实际声明 idc=4，按扩展 profile 拒绝并保留原始时间证据。

VPS 必须完整解析、在 slice 前出现，而且对应 ID 只有一个版本。VPS 重定义暂不猜激活关系；VPS 最大层数为 1，全部 NAL 的 layer ID 为 0。SPS/PPS/VPS 的引用、版本及 NAL 类型/位置相互核对，不能使用另一个参数集的序号代替真实来源。

场序列、未明确的渐进标志、多层、未覆盖 profile、SPS/PPS/VPS 扩展、Tile、依赖 slice segment、额外保留头部位和 slice header extension 均保持未知。WPP 不改变本次独立 slice 的图像边界规则，可在其余条件成立时核验；不据此宣称解码工具、CTU 数据或 HRD 完整。

## Slice 与 AU 核验

所有 VCL 都必须有完整头部，且同一 AU 的独立 slice 使用相同 VPS/SPS/PPS 版本、NAL 类型、时间层、POC LSB 和图像输出标志。第一个 segment 的 first_slice 标志为 1、地址为 0，其余为 0 且地址唯一递增、落在实际 CTB 范围内。IRAP 类型及 I slice、时间层、IDR 的推定 POC 字段分别按 HEVC 检查，不套用 H.264 的 first_mb 或 IDR 标识。

原始 ticks 通过包到 AU 的实际字节包含关系取得，不按帧数、显示顺序或 POC LSB 猜配。跨包 AU、多 AU 包、截断/失败的 VCL、保留 NAL 类型及头部矛盾都拒绝时间关联。相邻非 IDR 图像标识重复时撤回两者，不能用递增时间戳“证明”它们不同；相邻 IDR 可以合法具有相同推定 POC，仍须分别拥有完整 AU、first_slice 和包证据。

本批同时修正 HEVC 后缀 SEI(40) 的 AU 归属：它跟随当前图像，不为下一图像开号。旧表将其列入 AU 前导，会把真实 `hash=1` 后缀数据算到后一个 AU，使包范围核对失真。单元测试和带真实图像哈希 SEI 的 x265 多 slice 容器均验证了修正；VVC 的 APS/SEI 规则没有一并改写。

## 报告与兼容

分析报告升级到 **1.5**，schema 首次明确覆盖 AVC/HEVC 两种报告。HEVC 导出实际 VPS 摘要，`parameter_sets.kind` 增加 `vps`；逐图像 `vps_ref` 能指向对应 ID/版本和真实 NAL 序号。不存在的 VPS 不补零，也不构造虚假的参数集对象。

时间关联子契约升级到 **1.1**，增加 `vps_ref`：

| 编码 | 核验契约 | VPS 字段 |
|---|---|---|
| H.264 | `h264-full-progressive-v1` | null |
| HEVC | `hevc-full-single-layer-progressive-v1` | 必须为已核对的 `[id, version]` |

schema 与模型继续接受旧 H.264 关联子版本 1.0，以及报告 1.0–1.4。旧报告保持原 AVC 范围，不因新版支持 HEVC 而把旧版 HEVC 或带 VPS 的报告误判为符合历史契约。1.5 校验编码与工具清单、关联算法一致；缺 VPS、错误子版本、错编码或缺失时间数值均不能发布为 verified。

HEVC 工具清单保留实际 `codec=hevc` 和已有工具项结构，报告 schema 的 `$defs/HevcCodingTools` 复用原工具项定义；原独立 `coding-tools.v1.schema.json` 的 AVC 范围不放宽。CLI `frames --json` 复用关联对象，Widgets tooltip 沿用真实时钟/包来源及编码图像提示。本批未完成 AV1 全报告修复或 E0 的统一导出取消。

## 验证与边界

[审计记录](benchmarks/hevc-timestamp-association-2026-11-12.json)保存源/ES 摘要、实际 profile/位深、VPS/SPS/PPS 引用、时间值和解码帧来源交叉核对。正向覆盖 MP4/MKV/TS、Main10 回封装、独立多 slice/后缀 SEI、B 重排、音频首轨/双视频轨、90 kHz 时间基、VFR 和非零起点。另保存实际扩展 profile 被拒绝的记录，临时源和会话自建 ES 已回收。

独立 ffprobe 解码以来源包位置核对可用 PTS，不用 AVFrame 输出侧 pkt_dts 替换原始 DTS，也不要求编码图像数等于显示输出数。负向测试覆盖缺失/重定义/迟到 VPS、参数集图关系错误、字段/扩展/多层/Tile/依赖段、slice 地址和标志、重复非 IDR、跨包、多 AU、未知时钟、缺时间及取消。

定向回归 **176 通过**；广泛回归 **1274 通过、29 跳过**，范围包含 HEVC 块数据及可用的交叉验证、现有 VVC 增量/缓存原生测试。跳过项保留各自的可选后端/测试条件，不等于已验收。CLI 实际核对 30 个 HEVC 编码图像及 VPS 引用，并校验 HEVC 工具对象。测试结果有重叠，不累计。

验证环境为 Linux/offscreen，未关闭 Windows 文件锁或性能验收。完整索引仍需顺序核对 ES 摘要，映射和逐图像证据占用随输入增长；这不是随机访问加速、资源预算或按 PTS 播放的完成声明。

## 下一步

T1b.2b.2 继续推进 VVC/AV1 的独立身份前置，以及 HEVC 依赖 segment、Tile、场/层、VPS 激活重定义和多包/多 AU 的可证明关联。VVC 完整 POC/回绕/访问点域按 D1a 单列，持续区分编码图像、容器裁剪/丢弃、解码输出和显示身份。E0、APP1、RES1 与 Windows 实机复测仍保留原计划。
