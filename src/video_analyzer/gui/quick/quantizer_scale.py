"""A bounded Quick legend drawn from the accepted overlay's colour specification."""
from PySide6.QtCore import QObject, Property, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient
from PySide6.QtQuick import QQuickPaintedItem
from video_analyzer.models import palette


class QuantizerScale(QQuickPaintedItem):
    bridgeChanged = Signal()
    textColorChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bridge = None
        self._text_color = QColor("#333333")
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def set_bridge(self, bridge):
        if self._bridge is bridge:
            return
        if self._bridge is not None:
            self._bridge.quantizerChanged.disconnect(self.update)
        self._bridge = bridge
        if bridge is not None:
            bridge.quantizerChanged.connect(self.update)
        self.bridgeChanged.emit()
        self.update()

    analysisBridge = Property(QObject, lambda self: self._bridge, set_bridge, notify=bridgeChanged)

    def set_text_color(self, color):
        if color != self._text_color:
            self._text_color = QColor(color)
            self.textColorChanged.emit()
            self.update()

    textColor = Property(QColor, lambda self: self._text_color, set_text_color,
                         notify=textColorChanged)

    def paint(self, painter):
        spec = self._bridge._quantizer_spec if self._bridge is not None else None
        if spec is None:
            return
        width = max(1, self.width() - 2)
        gradient = QLinearGradient(1, 0, 1 + width, 0)
        for i in range(33):
            value = spec.min_value + (spec.max_value - spec.min_value) * i / 32
            gradient.setColorAt(i/32, QColor(*palette.qp_color(round(value),
                minimum=spec.min_value, maximum=spec.max_value, ramp_name=spec.ramp_name,
                low_color=spec.low_color, high_color=spec.high_color)))
        painter.fillRect(QRectF(1, 2, width, 14), gradient)
        painter.setPen(self._text_color)
        rect = QRectF(1, 18, width, max(16, self.height() - 18))
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft, f'{spec.min_value:g}')
        painter.drawText(rect, Qt.AlignmentFlag.AlignRight, f'{spec.max_value:g}')
