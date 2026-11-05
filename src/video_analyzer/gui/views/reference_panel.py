"""参考 YUV 的显式格式、顺序及帧偏移选项。"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget


class ReferencePanel(QWidget):
    changed = Signal()
    open_requested = Signal()
    close_requested = Signal()
    scan_requested = Signal()
    full_analysis_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        self.path.setPlaceholderText('尚未加载参考 YUV')
        open_button = QPushButton('打开参考 YUV')
        open_button.clicked.connect(self.open_requested)
        close_button = QPushButton('关闭参考')
        close_button.clicked.connect(self.close_requested)
        self.scan = QPushButton('查找首个差异')
        self.scan.clicked.connect(self.scan_requested)
        full_analysis = QPushButton('建立完整帧映射')
        full_analysis.clicked.connect(self.full_analysis_requested)
        self.layout_control = QComboBox()
        self.layout_control.addItem('Planar（高位深使用小端 16 位容器）', 'planar')
        self.layout_control.addItem('NV12（8 bit 4:2:0）', 'nv12')
        self.order = QComboBox()
        self.order.addItem('按显示顺序对齐', 'display')
        self.order.addItem('按解码顺序对齐', 'decode')
        self.offset = QSpinBox()
        self.offset.setRange(0, 2**31 - 1)
        self.offset.setPrefix('参考首帧序号 ')
        self.offset.setKeyboardTracking(False)
        self.mode = QComboBox()
        self.mode.addItem('参考 YUV', 'reference')
        self.mode.addItem('有符号分量差分（灰=相同）', 'difference')
        self.gain = QSpinBox()
        self.gain.setRange(1, 64)
        self.gain.setValue(4)
        self.gain.setPrefix('差分增益 ×')
        self.summary = QLabel('固定尺寸原始 YUV；格式和位深采用当前解码帧。PSNR 基于原始分量计算。')
        self.summary.setWordWrap(True)
        self.details = QLabel('')
        self.details.setWordWrap(True)
        row = QHBoxLayout()
        for widget in (open_button, self.path, close_button, full_analysis, self.scan):
            row.addWidget(widget)
        settings = QHBoxLayout()
        for widget in (self.layout_control, self.order, self.offset, self.mode, self.gain):
            settings.addWidget(widget)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addLayout(settings)
        layout.addWidget(self.summary)
        layout.addWidget(self.details)
        layout.addStretch()
        for control in (self.layout_control, self.order, self.mode):
            control.currentIndexChanged.connect(lambda *_: self.changed.emit())
        self.offset.valueChanged.connect(lambda *_: self.changed.emit())
        self.gain.valueChanged.connect(lambda *_: self.changed.emit())

    def show_result(self, result):
        values = []
        for plane in result['planes']:
            psnr = '∞（完全一致）' if plane['exact'] else f"{plane['psnr_db']:.3f} dB"
            values.append(f"{plane['component']}: {plane['mismatches']} / {plane['sample_count']} 样本不同 · PSNR {psnr}")
        self.summary.setText(f"解码帧 {result['frame']} ↔ 参考帧 {result['reference_frame']}\n" + '   |   '.join(values))
        self.summary.setToolTip(result['reference'])

    def show_sample(self, actual, reference, x, y):
        a, b = actual.pixel_yuv(x, y), reference.pixel_yuv(x, y)
        if a is not None and b is not None:
            self.details.setText(f'亮度坐标 ({x}, {y}) · 解码 YUV {a} · 参考 YUV {b} · '
                                 f'参考−解码 {tuple(v - u for u, v in zip(a, b))}')
