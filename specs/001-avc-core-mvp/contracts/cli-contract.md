# Contract: CLI 接口

**对应需求**: FR-040、SC-011、章程 V.1（所有分析能力必须有 headless 通路）

CLI 与 GUI 共享同一 `core/` 实现。CLI 存在的意义不只是自动化，
更是章程 V 的强制手段：任何分析能力必须先在 CLI 可用，GUI 才能消费它。

---

## 命令总览

```
va probe <input>                     # 列出容器与轨道信息
va extract <input> --out <file>       # 抽取 ES 到文件
va analyze <input> --out <dir>        # 全量分析并导出
va tools <input>                      # 只输出编码工具清单
va frames <input>                     # 只输出逐帧索引
va blocks <input> --frame <n>         # 输出指定帧的逐块数据
va doctor                             # 检查外部工具可用性
```

全局选项：

```
--track <index>       指定视频轨道（默认第一路可用视频轨）
--json                以 JSON 输出到 stdout（默认为人读表格）
--quiet               仅输出错误
--verbose             输出诊断日志到 stderr
--no-color            禁用彩色输出
```

---

## `va probe <input>`

对应 US1 验收场景 1–2、FR-002。

默认输出人读表格；`--json` 时输出符合 `stream-analysis.v1.schema.json`
的 `media_source` 子对象。

```
$ va probe sample.ts
容器: mpegts    大小: 12.4 MB    时长: 10.0 s

轨道  PID   编码    分辨率      帧率   Profile      Level  支持
0     0x101 h264    1920x1080   25/1   High         4.0    是
1     0x102 aac     -           -      LC           -      否（非视频）
```

---

## `va extract <input> --out <file>`

对应 FR-003、FR-004、US1 验收场景 3–4。

- 输出为 Annex-B 格式，SPS/PPS 从 extradata 前置
- `--out` 扩展名建议 `.h264`
- TS 输入时若检测到 `continuity_counter` 不连续，写入成功但 stderr 输出警告，
  退出码为 `0`（数据已尽力抽取）；`--strict` 时该情况退出码为 `4`

```
$ va extract sample.mp4 --out sample.h264
已抽取 ES: sample.h264  (11.8 MB, 1250 NAL, 250 AU)
```

---

## `va analyze <input> --out <dir>`

对应 FR-037、FR-038、SC-008。这是主命令。

产出文件：

| 文件 | 内容 | 契约 |
|---|---|---|
| `<basename>_analysis.json` | 流分析报告 | `stream-analysis.v1.schema.json` |
| `<basename>_stats.csv` | 逐块统计 | `yuview-stats-csv.md` |
| `<basename>.h264` | 抽取的 ES（`--with-es` 时） | Annex-B |

选项：

```
--frames <spec>     限定分析帧范围，如 0-99 / 0,10,20 / all（默认 all）
--no-blocks         跳过逐块提取（大幅加速，CSV 不产出）
--with-es           同时导出 ES
--fail-on <level>   遇到指定级别及以上的 issue 时返回非零退出码
                    取值 warning / error / critical（默认不因 issue 失败）
```

```
$ va analyze sample.mp4 --out ./report
索引中... 250/250 帧
逐块提取... 250/250 帧
已写出:
  ./report/sample_analysis.json   (412 KB)
  ./report/sample_stats.csv       (3.1 MB)
问题: 0 critical, 0 error, 1 warning
```

**大流行为**：`--frames all` 且启用逐块时，逐块提取为主要耗时项。
进度输出到 stderr，可被 `--quiet` 抑制。中断（SIGINT）时已写出的文件保持有效
（JSON 在全部分析完成后原子写出；CSV 为流式写出，中断时截断但头部完整）。

---

## `va tools <input>`

对应 US3、FR-014–017、SC-005。

```
$ va tools sample.h264
类别      工具                 状态    取值        依据
profile   Profile/Level        -       High 4.0    sps.profile_idc=100, sps.level_idc=40
entropy   熵编码模式           启用    CABAC       pps.entropy_coding_mode_flag=1
transform 8x8 变换             启用    是          pps.transform_8x8_mode_flag=1
prediction 加权预测(P)         禁用    否          pps.weighted_pred_flag=0
prediction 直接预测模式         启用    空域        slice.direct_spatial_mv_pred_flag=1
filter    去块滤波             启用    默认参数    slice.disable_deblocking_filter_idc=0
reference 参考帧数             -       3           sps.max_num_ref_frames=3
chroma    色度格式             -       4:2:0 8bit  sps.chroma_format_idc=1
```

`--json` 输出符合 `coding-tools.v1.schema.json`。

工具状态为 `varies` 时表格显示 `变化`，`--json` 中含 `variations` 数组（FR-016）。

---

## `va frames <input>`

```
$ va frames sample.h264 --json | head
```

输出 `stream-analysis.v1.schema.json` 的 `frame_index` 数组。
人读模式为表格：解码序号、显示序号、POC、类型、IDR、大小、slice QP。

选项 `--type <I|P|B>` 过滤帧类型。

---

## `va blocks <input> --frame <n>`

对应 FR-026、SC-007。输出符合 `block-info.v1.schema.json`。

`--frame` 接受解码序号；`--display-order` 时按显示序号解释。

逐块数据不可用时（章程 I.1、FR-031）：输出 `availability` 非 `available`
且 `blocks` 为空数组，**退出码为 0**（这不是错误，是如实报告），
stderr 输出中文原因说明。

---

## `va doctor`

对应 FR-044、SC-011、章程 IV.2/IV.3。

```
$ va doctor
外部工具检查:
  ffmpeg    ✓  8.0.1        /opt/homebrew/bin/ffmpeg
  ffprobe   ✓  8.0.1        /opt/homebrew/bin/ffprobe

能力可用性:
  语法层分析    ✓ 可用（自研解析器，无外部依赖）
  容器解封装    ✓ 可用（ffmpeg 8.0.1）
  像素层解码    ✓ 可用（ffmpeg 8.0.1）
  逐块 MV       ✓ 可用（h264 export_mvs）
  逐块 QP       ✓ 可用（h264 venc_params）
```

工具缺失时对应行显示 `✗` 与中文说明，**退出码仍为 0**（doctor 的职责是报告而非判定失败）；
`--strict` 时任一能力不可用返回退出码 `5`。

---

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（含"数据不可用但已如实报告"的情况） |
| 1 | 用法错误（参数非法、缺少必需参数） |
| 2 | 输入文件不存在或不可读 |
| 3 | 输入格式不支持（非视频、不支持的容器或编码） |
| 4 | 分析过程中产生达到 `--fail-on` 阈值的 issue |
| 5 | 必需的外部工具不可用（且该命令无法降级完成） |
| 130 | 被用户中断（SIGINT） |

**退出码设计原则**：区分"工具坏了"（5）、"输入不对"（2/3）、"数据有问题"（4）。
自动化流程可据此决定重试还是告警。

---

## stdout / stderr 约定

- `--json` 时 stdout **只含 JSON**，无进度与日志（可安全管道给 `jq`）
- 进度、警告、诊断一律走 stderr
- 人读模式的表格走 stdout

---

## 测试要求

2026-11-12 D1a.1：VVC `frames --json` 增加 `picture_identity` 子契约 1.0，区分 derived/unknown、完整 POC/原始 LSB 与 IDR/CRA/GDR。未知身份不能作原生像素/块/阶段寻址依据。VVC 正式分析报告尚未纳入 1.5；`analyze` 明确返回退出码 3，保留已有目标，避免误发格式版本。此条不改变 AVC/HEVC 报告。详见 [VVC 身份范围](../../../docs/vvc-picture-identity.md)。

2026-11-12 T1b.2b.1：报告 1.5 支持 AVC/HEVC，时间关联子契约 1.1 增加 `vps_ref`（H.264 为 null，HEVC 必需）；HEVC 参数集列表包含实际 VPS。HEVC 工具对象按报告 schema 的 `$defs/HevcCodingTools` 校验，复用原工具项定义；旧独立 AVC 工具 schema 不放宽。受限完整 HEVC 索引可发布原始编码图像时间，其余结构未知，见 [HEVC 关联范围](../../../docs/hevc-timestamp-association.md)。

2026-11-12 T1b.2a：报告 1.4 的每个帧项增加必需的 `timestamp_association`；`verified` 要求非空逐编码图像关联和至少一个原始时间值，未知字段为 null。CLI `frames --json` 同时输出该字段。当前仅完整 H.264 普通渐进结构可通过核验；编码图像时间不证明解码输出/显示身份。子契约及兼容范围见 [帧时间关联](../../../docs/frame-timestamp-association.md)。

2026-11-12 T1b.1 补充：报告 1.3 增加必需的 `elementary_stream.extraction_lineage`（子版本 1.0），包含包序号、ES 输出范围、摘要及未验证帧关联状态。原始时间子版本仍为 2.0；CLI 回退无同次范围时明确不可用。帧时间保持 T1a 的未知语义，详见 [同次抽取证据](../../../docs/packet-es-lineage.md)。

2026-11-12 时间契约补充：`probe --json` 的轨道增加真实 `time_base`；`frames --json` 保持数组形式，增加 `timestamp_status`、`timestamp_reason_zh`、`legacy_timestamp_claim`。未验证关联时帧 PTS/DTS 为 null。`analyze` 写出的报告为 1.2，原始时间子契约为 2.0；完整包/解封装记录、时钟和轨道来源在报告的 `elementary_stream.timestamps` 中，CLI `--json` 完成摘要不代替该报告。历史版本兼容与迁移见 [时间证据说明](../../../docs/timestamp-evidence.md)。

`tests/integration/test_cli_contract.py` 必须覆盖：

1. 每个命令的 `--json` 输出通过对应 schema 校验
2. 每个退出码至少一个触发场景
3. `--json` 模式下 stdout 为合法 JSON（无进度污染）
4. FFmpeg 不可用时（通过 PATH 隔离模拟）`va tools` 仍成功（SC-011）
