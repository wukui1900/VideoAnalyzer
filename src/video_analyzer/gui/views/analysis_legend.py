"""Legends consume renderer metadata, so colours and unavailable states stay consistent."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QLinearGradient
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QScrollArea, QVBoxLayout, QWidget

from video_analyzer.models import palette


class HeatScale(QWidget):
    def __init__(self, spec, parent=None):
        super().__init__(parent)
        self.spec = spec
        self.setFixedHeight(42)

    def paintEvent(self, event):
        painter = QPainter(self)
        width = max(1, self.width()-2)
        gradient = QLinearGradient(1, 0, width, 0)
        for i in range(33):
            value = self.spec.min_value + (self.spec.max_value-self.spec.min_value)*i/32
            gradient.setColorAt(i/32, QColor(*palette.qp_color(round(value),
                minimum=self.spec.min_value, maximum=self.spec.max_value, ramp_name=self.spec.ramp_name,
                low_color=self.spec.low_color, high_color=self.spec.high_color)))
        painter.fillRect(1, 2, width, 13, gradient)
        painter.setPen(QColor('#b7cbdc'))
        painter.drawText(1, 32, f'{self.spec.min_value:g}')
        painter.drawText(self.rect().adjusted(1, 18, -1, 0), Qt.AlignmentFlag.AlignRight,
                         f'{self.spec.max_value:g}')


class AnalysisLegendPanel(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.content = QWidget()
        self.content.setObjectName('analysis_legend_content')
        self._layout = QVBoxLayout(self.content)
        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.setWidget(self.content)
        self.clear()

    def clear(self, text='选择分析模式，查看对应颜色、数值范围和数据来源。'):
        self.quantizer_range = None
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        label = QLabel(text)
        label.setWordWrap(True)
        self._layout.addWidget(label)
        self._layout.addStretch()
        self.verticalScrollBar().setValue(0)

    def set_legends(self, entries, frame_no, source):
        self.clear(f'解码帧 {frame_no} · 基础块来源 {source}\n颜色与当前叠加层共用定义；空白不表示数值为零。')
        self._layout.takeAt(self._layout.count()-1)
        for kind, legend, available, reason, drawable, layer_source in entries:
            title = QLabel(legend.title_zh)
            title.setObjectName('legend_title')
            title.setWordWrap(True)
            self._layout.addWidget(title)
            self._layout.addWidget(QLabel(f'本层来源：{layer_source}'))
            if not available or not drawable:
                from video_analyzer.core.overlay_builder import empty_overlay_reason
                text = reason if not available else empty_overlay_reason(kind)
                label = QLabel(text)
                label.setWordWrap(True)
                self._layout.addWidget(label)
                continue
            for entry in legend.entries:
                row = QWidget()
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 1, 0, 1)
                swatch = QLabel()
                swatch.setFixedSize(12, 12)
                color = f'rgb{entry.rgba[:3]}' if entry.rgba[3] else 'transparent'
                swatch.setStyleSheet(f'background: {color}; border: 1px solid #658099; border-radius: 2px;')
                label = QLabel(entry.label_zh)
                label.setWordWrap(True)
                line.addWidget(swatch)
                line.addWidget(label, 1)
                self._layout.addWidget(row)
            if legend.colormap:
                self._layout.addWidget(HeatScale(legend.colormap))
                self.quantizer_range = (int(legend.colormap.min_value), int(legend.colormap.max_value))
                description = {'heat': '蓝色为低值，红色为高值', 'sequential': '数值越大越亮', 'custom': '自定义低值→高值渐变'}[legend.colormap.ramp_name]
                note = QLabel(description + '；范围见色标。详情菜单可调色或锁定范围；超范围颜色饱和，数字保留原值，缺失值留空。切片级粒度见标题和块详情。')
                note.setWordWrap(True)
                self._layout.addWidget(note)
        self._layout.addStretch()
        self.verticalScrollBar().setValue(0)
