"""Selectable native-stage flow, with explicit sample-domain descriptions."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget

from video_analyzer.core.stages import STAGE_LABELS

DESCRIPTIONS = {
    'prediction': '实际预测平面：在残差相加前采集，使用编码域数值；不把最终重建画面当作预测。',
    'residual': '实际残差：逆变换、适用的色度残差缩放/颜色转换之后，相加之前。保留正负号。预览零值为 128，中灰；YUV 视图显示 Y，可切换 U/V。',
    'reconstruction': '预测与残差相加、按位深裁剪后的重建。亮度仍在编码域，尚未逆 LMCS、去块、SAO、ALF。',
    'pre_loop': '完成适用的逆 LMCS 后、去块滤波前的重建。未启用 LMCS 时，此阶段可与前阶段相同。',
    'deblocking': 'VTM 去块滤波调用后的真实平面。未启用或没有修改采样时，输入输出可相同。',
    'sao': 'SAO 调用后的真实平面；SAO 关闭时保留实际输入，不制造滤波变化。',
    'alf': 'ALF / CC-ALF 调用后的真实平面；与 FFmpeg 最终输出逐值核对通过后才显示。',
    'final': '最终输出由像素解码器提供，可与参考 YUV 对齐比较。中间阶段目前只接入单层、无输出裁剪的 VVC / VTM 路径。',
}


class DecodeFlowPanel(QWidget):
    stage_requested = Signal(str)
    full_mapping_requested = Signal()
    probe_requested = Signal()
    cancel_requested = Signal()
    comparison_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName('decode_flow_content')
        layout = QVBoxLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        title = QLabel('阶段导航 · 使用上方菜单切换，点击画面固定采样')
        title.setWordWrap(True)
        layout.addWidget(title)
        self.prepare_mapping = QPushButton('建立完整帧映射')
        self.prepare_mapping.clicked.connect(self.full_mapping_requested)
        self.prepare_mapping.hide()
        layout.addWidget(self.prepare_mapping)
        self.retry_probe = QPushButton('重新检查阶段后端')
        self.retry_probe.clicked.connect(self.probe_requested)
        self.retry_probe.hide()
        layout.addWidget(self.retry_probe)
        self.cancel_capture = QPushButton('取消当前采集')
        self.cancel_capture.clicked.connect(self.cancel_requested)
        self.cancel_capture.hide()
        layout.addWidget(self.cancel_capture)
        self.status = QLabel('请先打开码流')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.cache_note = QLabel()
        self.cache_note.setWordWrap(True)
        self.cache_note.setObjectName('stage_cache_note')
        layout.addWidget(self.cache_note)
        self.compare = QPushButton('同坐标阶段对照 / 重建算式…')
        self.compare.clicked.connect(self.comparison_requested)
        layout.addWidget(self.compare)
        expand = QToolButton()
        expand.setText('查看所有阶段 ▾')
        expand.setCheckable(True)
        layout.addWidget(expand)
        stage_buttons = QWidget()
        grid = QGridLayout(stage_buttons)
        grid.setContentsMargins(0, 0, 0, 0)
        stage_buttons.hide()
        expand.toggled.connect(stage_buttons.setVisible)
        self.buttons = {}
        order = ('prediction', 'residual', 'reconstruction', 'pre_loop', 'deblocking', 'sao', 'alf', 'final')
        for i, key in enumerate(order):
            label = STAGE_LABELS[key]
            button = QPushButton(label)
            button.setCheckable(True)
            button.clicked.connect(lambda _, stage=key: self.stage_requested.emit(stage))
            self.buttons[key] = button
            # Two columns keep the panel usable at normal dock widths.
            grid.addWidget(button, i // 2, i % 2)
        layout.addWidget(stage_buttons)
        path = QLabel('预测 + 残差 → 重建 → 逆 LMCS → 去块 → SAO → ALF → 最终输出')
        path.setWordWrap(True)
        layout.addWidget(path)
        layout.addStretch()
        self.set_context('', 'final')

    def set_context(self, codec, stage, statuses=None):
        status=statuses.get('reconstruction') if statuses else None
        self.compare.setEnabled(status.can_request if status else False)
        if status:
            self.compare.setToolTip(status.reason)
        for key, button in self.buttons.items():
            status = statuses.get(key) if statuses else None
            button.setEnabled(status.can_request if status else bool(codec) and key == 'final')
            if status:
                button.setToolTip(f'{status.label}：{status.reason}')
            button.setChecked(key == stage)
        self.prepare_mapping.setVisible(bool(statuses) and any(s.state.value == 'need_index' for s in statuses.values()))
        self.retry_probe.setVisible(bool(statuses) and any(s.state.value in ('backend_missing', 'backend_incompatible', 'probe_failed', 'cancelled') for s in statuses.values()))
        self.cancel_capture.setVisible(bool(statuses) and statuses[stage].state.value == 'running')
        self.description.setText(DESCRIPTIONS[stage])
        if statuses:
            self.status.setText(f'{statuses[stage].label}：{statuses[stage].reason}')

    def set_status(self, text):
        self.status.setText(text)

    def set_cache_note(self, visible, text):
        self.cache_note.setVisible(visible)
        self.cache_note.setText(text)

    def show_frame(self, frame):
        if not frame.ok:
            self.status.setText(f'不可用：{frame.error_zh}')
        else:
            self.status.setText(f'解码帧 {frame.decode_order} · {frame.width} × {frame.height} · '
                                f'{frame.bit_depth} bit · 来源 {frame.source.value}\n'
                                '采样表、区域与导出使用当前阶段原值。')
