# 原生 VVC 素材与已验证支持

## 来源

素材来自 [ITU/JVET 官方 VVC FDIS 一致性码流目录](https://www.itu.int/wftp3/av-arch/jvet-site/bitstream_exchange/VVC/FDIS/)。
该地址可由 [Fraunhofer VVdeC 的原生测试清单](https://github.com/fraunhoferhhi/vvdec/blob/master/cmake/modules/define_bitstream_files.cmake) 交叉确认。
未转码或重编码，保留原始 `.bit`、说明、码流 MD5、重建 YUV MD5 和 OPL 文件。

二进制保存在忽略目录 `vendor/vvc-samples/`，不提交为普通测试 fixture。
固定下载 URL、ZIP/码流 SHA-256、官方码流 MD5 和预期帧数记录于 `scripts/data/vvc-samples.json`。
预期帧数与官方 OPL 记录一致，重建像素以官方 `.yuv.md5` 校验，不以本项目的输出自证。

## 已验证的六份原始码流

| 素材 | 帧数 | 尺寸、位深 | 验证重点 | 像素 | VTM 逐块 |
|---|---:|---|---|---|---|
| STILL_B_ERICSSON_1 | 5 | 416×240，10 bit | GDR、Main 10 Still Picture、B 帧重排 | 全部 YUV MD5 一致 | 可用 |
| 8b420_A_Bytedance_2 | 49 | 832×480，8 bit | 8-bit 4:2:0、参考列表与 ALF/LMCS | 全部 YUV MD5 一致 | 可用 |
| CodingToolsSets_A_Tencent_2 | 2 | 416×240，8 bit | 单时间层、32×32 CTU、编码工具集合 | 全部 YUV MD5 一致 | 可用 |
| APSALF_A_Qualcomm_2 | 8 | 1280×720，10 bit | ALF APS 更新和关联 | 全部 YUV MD5 一致 | 可用 |
| APSLMCS_D_Dolby_1 | 32 | 1920×1080，10 bit | LMCS、1080p 高位深重建、B 帧重排 | 全部 YUV MD5 一致 | 可用 |
| IBC_B_Tencent_2 | 17 | 416×240，10 bit | 帧内块拷贝、后端能力降级 | 全部 YUV MD5 一致 | VTM 23.14 trace 不支持 IBC，明确返回不可用 |

六份素材共 **113 帧**，完整重建 YUV 的 MD5 全部匹配官方值。
还逐字段对照了 FFmpeg CBS 的 **3,682 个实际 PH/SH/RPL 字段**，包括取值和 RBSP 比特偏移，未发现差异。
逐块验证覆盖首帧、重排后的第二个解码帧及末帧，校验真实 `vtm_trace` 来源和 POC 对齐。
这些结果不代表所有 VVC 扩展、子图像、多 tile、长期参考和独立 PH 形式均已支持。

## 打开与复现

已下载素材的 Widgets 窗口会显示“本地 VVC 样本”菜单，可直接选择；打开文件对话框也支持 `.bit`。

```shell
source .venv/bin/activate
python scripts/fetch_vvc_samples.py
python scripts/fetch_vvc_samples.py --verify-only
python analyze.py vendor/vvc-samples/STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit
va picture vendor/vvc-samples/APSALF_A_Qualcomm_2/APSALF_A_Qualcomm_2.bit --frame 0 --out artifacts/alf.png
```

`--only NAME` 可重复指定素材；重复运行复用已校验 ZIP。
下载保持 HTTPS/TLS 校验；解压前检查 ZIP SHA-256、CRC、文件名和总大小，码流再校验 SHA-256 及官方 MD5。
已有目标文件如果与官方内容不同会停止，不覆盖用户修改。
`VIDEO_ANALYZER_VVC_SAMPLES` 可指定已有样本目录，用于原生门禁和界面样本菜单。

## VTM 后端

已在当前 Linux 环境构建和重复构建 `VTM-23.14`：

- 来源：`https://vcgit.hhi.fraunhofer.de/jvet/VVCSoftware_VTM.git`
- 精确 commit：`ba166fd31acc050329d40012cd945b52023fdf57`
- Release，`ENABLE_TRACING=ON`，默认并行 3，产物 `vendor/vtm/DecoderApp`

```shell
python -m pip install 'cmake>=3.20,<4' ninja
bash scripts/build_vtm.sh
va doctor
```

构建脚本校验精确 commit，遇到不同版本不 reset 现有源码；可传入另一个目标目录。
修复了 VTM 正常 `--help` 返回 1 被 `pipefail` 误认为 tracing 缺失的问题。
未修改上游统计代码来伪造 IBC 数据。

## 修复的解析问题

1. 单时间层 SPS 中不存在 `sps_sublayer_dpb_params_flag`，原实现多读一位。
2. 32×32 CTU 中不存在 `sps_max_luma_transform_size_64_flag`，原实现再次错位。
3. 漏读 `ph_joint_cbcr_sign_flag` 导致 ALF APS 错误关联，误报缺失 APS。
4. 没有消费 SPS RPL 索引，也错误地总读取 list 1 的选择标志。
5. 漏读活动参考数覆盖与 collocated 索引，导致 B 帧 QP 读取位置错误。
6. CRA/GDR 同样携带 `sh_no_output_of_prior_pics_flag`，原实现只处理 IDR。

## 验收命令

```shell
python scripts/check_vvc_samples.py
python scripts/run_checks.py --profile vvc-native
```

第一条生成 `artifacts/vvc-native/validation.json`，记录每份素材的字段数、完整像素哈希和逐块状态。
第二条为严格门禁，要求已下载的六份样本、FFmpeg 和带 tracing 的 VTM；缺前置直接失败，任何跳过不能算通过。
当前门禁 **10 项通过、零跳过**，包含真实 GUI 打开、图层、鼠标选块和 IBC 降级检查。
普通核心测试仍无需网络，新增最小语法/下载校验回归也不依赖外部素材。

原先 `regression` 中要求的 `vvc_ibc_off.266` 等 VVenC 合成 fixture 仍是另一套资料，未用下载文件冒名替换。
IBC 可以查看像素和语法，但当前不能宣称支持其完整逐块统计。
