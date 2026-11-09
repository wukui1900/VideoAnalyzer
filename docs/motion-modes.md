# 简化运动与引用索引图层

2026-11-09，完善计划 A1 的共享模型与界面增量。依据 Intel VPA 指南 p48、50、117、119；仅消费后端真实导出的块类型、矩形 MV 分区和 `ref_idx`，不从 `ref_poc` 推测列表索引。

Widgets 在“分析模式”中选择“简化运动”或“引用索引 L0 / L1”；Quick 勾选对应图层。原有运动箭头模式保留。

## Simple Motion

- 帧内块：在真实块中心显示绿色点。
- L0 / L1：分别使用紫色 / 橙色简单线段，无箭头头部。
- 实际位移长度小于 0.5 像素：显示点，包含实际零矢量；双向短矢量共中心时使用左紫右橙双色点。
- 长矢量 `ref_idx=0` 使用实线，`ref_idx>0` 使用虚线。
- 引用索引缺失或负值：仍可显示真实 MV，但使用点线注明索引未知（项目增强）；短/零矢量点不编码索引状态，未知数量在图例说明。
- 未导出 MV 的帧间/未知块留空，不以零矢量点补齐；未知类型不冒充帧内。

这一区分让“实际为零”“没有 MV”和“有 MV 但没有引用索引”具有不同语义。

## 引用索引

按真实 MV 矩形分区合并 L0/L1，显示 `L0 / L1`：L0 橙色，L1 紫色，与 Simple Motion 的两列表配色不同，分别提供图例。

- 0 是有效索引，正常显示；单列表缺失显示 `-`。
- 两列表均缺失时不显示数字，也不会用 POC 代替索引。
- 同一矩形/列表有冲突记录时不任取一个值，保留该列表为空并在图例报告冲突。
- 帧内块不画引用索引。

Widgets 和 Quick 共用可见区标注，不逐块创建 Qt item。文字仅在块放大到足够容纳时显示，使用画布“数值标注密度（QP / 引用）”控制数量；修改密度不重提取块。图层缓存和请求归属继续使用原有机制。

自定义组合同时启用 QP 与引用数字时，保留 QP 填色、数字优先显示引用，并提示该规则，避免两套数字重叠。

## 导出与覆盖边界

PNG 的无 Qt 合成路径支持简单线、虚/点线、单/双色点和实际引用数字。PNG 是源尺寸栅格图，引用数字使用小型位图字形，空间不足时省略；GUI 的可见区数字可随放大显示，不能据此把小尺寸 PNG 当作完整数值报告。精确数值继续看块详情或数据导出。

当前 FFmpeg side data、libde265、AV1 inspect 适配器不提供 `ref_idx`，只有真实 MV/POC 时引用索引层可能为空，Simple Motion 会明确索引未知。VTM 仅在实际记录含 `RefIdxL0/L1` 时显示索引。本次没有新增解码器字段、没有自动触发 `_ALL` 通道，也没有扩展原生后端验收范围。

当前几何限已有矩形 MV 分区；不替代完整 PU/TU 树、非矩形分区引用关系或 D3 的精确引用/DPB 模型。源/帧/树切换、取消和迟到回调继续遵循公共请求生命周期。

## 验证记录

Linux/offscreen 的 `pytest tests/unit tests/gui -q`：**750 通过 / 54 跳过**。补充新模式的构建取消检查与 Widgets 模式/工作区验证后，执行最终专项：

```shell
QT_QPA_PLATFORM=offscreen .venv/bin/pytest tests/unit/test_motion_modes.py tests/unit/test_overlay_builder.py tests/gui/test_motion_overlay_views.py tests/gui/test_quick_frontend.py tests/gui/test_quick_block_inspection.py tests/gui/test_overlay_compositing.py tests/gui/test_export_menu.py -q
```

结果：**91 通过 / 1 跳过**，无失败。覆盖实际零矢量/缺失 MV、未知/非首引用、双色短点、单/双列表及冲突、PNG 新图元、Qt 线型与点色、可见区/密度、组合数字优先级、两入口复用提取、新工作区枚举及取消。

上述结果有重叠；跳过仍不计为后端/平台验收。原生逐编码边界保持不变。XML 为本地忽略产物，位于 `artifacts/checks/motion-modes*.xml`，测试源码随提交保留。

真实 `basic.mp4` 的第 1 解码帧已在软件渲染界面检查 Simple Motion。发现并修复小图例面板压缩长说明的问题，改为保持内容最小高度并滚动，切换结果回到顶部。末轮图例/工作台/工作区专项：`pytest tests/gui/test_motion_overlay_views.py tests/gui/test_workbench.py tests/gui/test_workspace_stages.py -q`，**26 通过**；它与上述测试有重叠，不能相加。
