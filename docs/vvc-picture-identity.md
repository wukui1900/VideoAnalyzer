# VVC 图像身份与拒绝错配（D1a.1）

2026-11-12，基于 `32bf40b`。本批先保护现有 VVC 像素、块及阶段工作流，新增受限的完整 POC 推导与图像身份记录；不把它当作 VVC 时间戳关联或全部 D1a 的完成。

## 修正内容

原通用 VVC 回调直接把 `ph_pic_order_cnt_lsb` 当成完整 POC，且索引把 CRA 与 IDR 一并重置/分域。PH 未内嵌时也会用默认 PPS/POC 继续解析，解析 VCL 时总选最后出现的 SPS/PPS。这些行为在短样本上可能不显错，但不能保证回绕、交错参数集或不完整图像的身份。

现在按 PH 实际 PPS ID 和 PPS 引用的 SPS ID 选择激活对象。SPS/PPS 按 `(id, version)` 保存历史，并比较完整原始参数集载荷摘要；相同载荷重发复用版本，内容变化新增版本，不依赖只解析了一部分的树来判断整个参数集相同。既有对象的简化 `.key` 不是权威版本键，应使用 parser store 和 slice 引用。

SPS 保留 POC MSB cycle 开关/位宽和额外 PH/SH 位；PH 读取额外位和显式 MSB，保留非参考标志及恢复计数。没有内嵌 PH 时明确停止该 slice 解析，不再发布默认 PPS/POC。未覆盖的额外 SH 位或显式图像输出标志也不猜测后续字段。

完整 POC 使用显式 MSB 或 `PrevTid0` 推导，半周期边界采用 VTM 的不对称比较：向前回绕为 `>=`，向后回绕为 `>`。只有 temporal ID 0、非 RADL/RASL、且不是 non-reference picture 才更新 `PrevTid0`。参考实现为 [VTM-23.14 VLCReader](https://vcgit.hhi.fraunhofer.de/jvet/VVCSoftware_VTM/-/blob/VTM-23.14/source/Lib/DecoderLib/VLCReader.cpp) 的 `parseSliceHeader()` 和 `DecLib.h::xUpdatePreviousTid0POC()`；本地核对的提交及文件摘要见审计记录。

CRA 仍是 IRAP，但不再被 `is_idr` 当作重置点；GDR 单独标识。注册表保留 IRAP 判定，另提供可选 IDR 判定，其他编码沿用原路径。显示排序只按真正的 IDR 分域；同域出现重复完整 POC 时拒绝稳定排序猜配。IDR_N_LP 后的前导图像拒绝关联，IDR_W_RADL 可接 RADL，RASL 需有已覆盖的 CRA 上下文。GDR 标志也可能出现在 TRAIL 图像的 PH 中，不按 NAL 名称简单判错；当前只开放零恢复计数的受限形式。

HEVC 的前轮修正之外，本批也将 VVC 后缀 APS/SEI 和 EOS/EOB 保留在当前 AU，不再把它们当作下一图像的前导。

## 准入与未知状态

当前核验范围为：单层、frame-only PTL、SPS 自包含的单层上下文、单 slice、内嵌 PH、可解析头部、恒定的编码尺寸、显示窗口、位深和色度格式。固定右侧/底部 conformance window 已支持，见 [裁剪支持与 540×960 示例](vvc-conformance-window.md)；左/上裁剪、显式缩放窗口及 PPS 尺寸不同于 SPS 最大尺寸仍拒绝。SPS 的 RPR 能力标志为 1 不等于发生了重采样，仍检查实际 PPS/SPS 尺寸和窗口。

缺失/失败 VCL、损坏 NAL 头、未知参数集关联、多层/场/子图像、多 slice、未解析的 OPI/VPS/独立 PH、复杂恢复、丢弃先前输出、跨 EOS/EOB 序列，以及未覆盖的动态格式都保持 unknown。这是本实现的核验边界，不是标准宣称不支持这些结构。

任一图像无法核对时，本批保守撤回整流显示映射和完整 POC，保留 NAL/语法及原始 LSB 供检查；不会删掉未知图像后把剩余显示序压缩。此时索引行号不能当作已核验的原生解码序号，原生像素/块/阶段访问也会被拦截。

`FrameIndexEntry.picture_identity` 是冻结模型，子契约 1.0：

| 字段 | 含义 |
|---|---|
| `contract` | `vvc-single-layer-embedded-ph-v1`，限定算法及结构范围 |
| `status` | `derived` 为受限语法推导，`unknown` 为未确认；不是全局 native verified 标志 |
| `poc / poc_lsb / max_poc_lsb` | 完整 POC、原始 LSB、LSB 周期；unknown 不发布完整 POC |
| `layer_id / temporal_id / domain` | 层、时间层及真实 IDR 域 |
| `access_point` | `idr / cra / gdr / none / unknown` |
| `decode_order / nal_index` | 已核对范围内的原生解码序号及对应单个 VCL；未知时不可作原生寻址依据 |
| `reason_zh` | 推导依据或拒绝原因 |

帧表展示 CRA/GDR 标识，POC/显示序 tooltip 说明状态和原始 LSB。CLI `frames --json` 增加该对象，PTS/DTS 仍按既有规则保持未知，时间戳不会替代图像身份。

## 数据访问与缓存保护

会话在访问缓存之前检查身份、VCL 引用、显示映射和索引源快照。输入变化、旧索引缺少身份记录或 unknown 时，不会以缓存命中绕过检查。源快照采用文件身份/大小/修改时间核对，是常规变化检测，不是持续文件锁或逐字节防改承诺；同长度覆盖且观测元数据未变化时无法识别，包括文件系统时间精度造成的情况。2026-11-13 修复 Windows CPython 3.12 下 fstat/path stat 的 ctime 语义差异：两类基线独立前后核验，通过重新打开路径后的同类 fstat 绑定读取句柄，会话保存路径 stat 基线；保留全部身份/时间字段。根因及原生验证见 [Windows 切帧专项](windows-vvc-frame-performance.md)。

亮度 CODED、几何/仿射和色度路径都核对 VTM 来源、原生解码序号及完整 POC。只匹配 POC LSB、给返回结果改帧号，或恰好相同的完整 POC 都不足以通过。阶段继续要求原生完成标记和最终像素逐样本一致，再加上本批身份准入。VTM 对 IBC/Palette 的既有块统计限制继续如实返回，不为此制造空白成功数据。

正式分析报告 1.5 仍只定义 AVC/HEVC。新增版本仓库后，不让 VVC 全报告误标为符合该契约：`build_report()` 明确拒绝，CLI `analyze` 返回不支持的退出码 3；已有目标文件不替换。逐帧 `frames --json` 和语法浏览可用。VVC 正式报告契约仍属 E0 后续工作，不把本批类型记录算作全报告完成。

## 验证

[审计记录](benchmarks/vvc-picture-identity-2026-11-12.json)包含参考实现提交/摘要、六个官方流的 POC/显示序/IDR 标志、参数集版本和身份样本。最终官方验证覆盖 **113 帧**，YUV MD5 与官方值一致，CBS 语法、抽样原生块检查通过；阶段/缓存原生测试另外核对预测、残差和最终像素。

POC 半周期、正/负回绕、显式 MSB、non-reference/高时间层/RADL/RASL 的 PrevTid0 排除规则有离线固定答案测试。损坏/缺失头部、真实 PPS 选择、载荷版本历史、CRA 分域、GDR、前导图像、缓存输入变化及原生 POC/序号/来源错配均有反例。

广泛回归 **1278 通过、22 跳过**；随后补充来源/引用/前导及报告边界保护，最终定向检查 **134 通过、1 跳过**。前者覆盖两前端/契约与现有原生阶段，后者覆盖最终保护规则和 CLI；范围重叠，不累计。官方 113 帧在最终规则下再次通过。

验证运行于 Linux/offscreen。本批没有原生长流回绕、多层/场和完整恢复/输出域验收，也没有 Windows 实机性能结论；合成回绕答案不能关闭这些门禁。原生增量请求优化保留，不引入逐帧全流解析或额外原生进程。

## 下一批

继续准备原生长流回绕与恢复/序列边界素材，扩展独立 PH、多 slice、层/场和输出语义的可核验范围。在明确身份前置的子集中，再推进 VVC packet/AU/picture 时间关联及正式报告契约；AV1 和 HEVC 复杂结构保留各自的工作包。D1a、T1b.2b.2、E0 和 Windows 验收均未整包关闭。
