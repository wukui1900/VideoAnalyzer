# QP / QIndex 色标与范围

2026-11-09，落实完善计划 U3 的首个增量。

Widgets 在画布“详情 ▾ → QP / QIndex 色标与范围…”中设置：

- 顺序亮度：低值暗、高值亮，作为 GUI 默认预设，对应 Intel 指南 p47。
- 蓝→绿→红：保留原有配色；自定义两端渐变可通过颜色对话框编辑。
- 固定范围：跨帧使用指定上下限；关闭后恢复按编码及当前帧有效值自动确定。

固定范围之外只让颜色饱和，数字和导出原始量化值不改变。缺失值留空；Slice 级值仍保留粒度说明。QP 与 AV1 QIndex 单位分开，自动范围覆盖负 QP、VVC 63 和 AV1 255。

Qt Quick 提供顺序亮度/蓝绿红预设、范围上下限和固定开关，并显示当前量程与单位；自定义颜色编辑和完整图形色标尚待接入。

配色配置为不可变公共模型，参与两入口的图层缓存键，调色请求复用已有帧/树块数据。Widgets `.vawork` 保存并校验配置；旧工作区缺字段时使用默认值。无效范围、颜色和开关不能替换当前有效工作区。

Widgets PNG 导出使用调用时的配色快照，并在 PNG 的 `VideoAnalyzer` tEXt JSON 中记录版本、解码序号、阶段、分量、矩阵、显示范围、预设及图例。CSV 继续采用既有 YUView 量化值/heat 色带契约，尚未支持将自定义 GUI 色带传递给 YUView；不将其算作 U3 完整导出配置支持。

后续 U3 工作：Quick 自定义渐变与图形色标、CSV 配置可追溯契约、多控制点渐变，以及更完整的真实用户交互验收。本增量不代表所有 U3 或 W1a 已完成。

## 验证记录

本增量在 Linux、`QT_QPA_PLATFORM=offscreen` 下验证：

- `pytest tests/unit tests/gui -q`：703 通过、54 跳过，无失败；跳过不视为原生后端或平台通过。
- 最后修正及 PNG 元数据测试加入后，`pytest tests/unit/test_quantizer_style.py tests/gui/test_quick_block_inspection.py tests/gui/test_workspace_stages.py tests/gui/test_quick_frontend.py -q`：35 通过、1 跳过。
- 另增 Widgets 调色/跨帧集成测试 `test_widgets_palette_edit_uses_existing_blocks_and_keeps_range`：1 通过；验证调色不调用 `session.blocks()`，跳帧后固定范围不变。
- 软件渲染下打开真实 `basic.mp4` 并检查 QP 界面；不代表 Windows GPU/DPI 验收。

测试源码随本次提交保留；本地 XML 运行产物位于被忽略的 `artifacts/checks/quantizer-style.xml`。上述两组测试有重叠，不相加作为通过总数。
