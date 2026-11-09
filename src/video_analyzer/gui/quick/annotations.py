"""Viewport-sized Quick annotations; zooming never allocates a full scaled texture."""
from PySide6.QtCore import QObject, Property, QRectF, Qt, Signal
from PySide6.QtQuick import QQuickPaintedItem

from video_analyzer.gui.views.block_annotations import paint_block_annotations


class AnnotationCanvas(QQuickPaintedItem):
    geometryChanged = Signal()
    bridgeChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bridge = None
        self._zoom = 1.
        self._offset_x = self._offset_y = 0.
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def set_bridge(self, bridge):
        if bridge is self._bridge:
            return
        if self._bridge is not None:
            self._bridge.annotationsChanged.disconnect(self.update)
        self._bridge = bridge
        if bridge is not None:
            bridge.annotationsChanged.connect(self.update)
        self.bridgeChanged.emit()
        self.update()

    def set_zoom(self, value):
        value = max(.05, min(32., value))
        if value != self._zoom:
            self._zoom = value
            self.geometryChanged.emit()
            self.update()

    def set_offset_x(self, value):
        if value != self._offset_x:
            self._offset_x = value
            self.geometryChanged.emit()
            self.update()

    def set_offset_y(self, value):
        if value != self._offset_y:
            self._offset_y = value
            self.geometryChanged.emit()
            self.update()

    analysisBridge = Property(QObject, lambda self: self._bridge, set_bridge, notify=bridgeChanged)
    zoom = Property(float, lambda self: self._zoom, set_zoom, notify=geometryChanged)
    offsetX = Property(float, lambda self: self._offset_x, set_offset_x, notify=geometryChanged)
    offsetY = Property(float, lambda self: self._offset_y, set_offset_y, notify=geometryChanged)

    def paint(self, painter):
        bridge = self._bridge
        if bridge is None:
            return
        painter.save()
        painter.translate(self._offset_x, self._offset_y)
        painter.scale(self._zoom, self._zoom)
        exposed = QRectF(-self._offset_x/self._zoom, -self._offset_y/self._zoom,
                         self.width()/self._zoom, self.height()/self._zoom)
        paint_block_annotations(painter, bridge.annotations, exposed,
                                label_budget=bridge.labelBudget)
        painter.restore()
