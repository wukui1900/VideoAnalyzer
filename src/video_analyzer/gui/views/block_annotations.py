"""One canvas item for cosmetic partition lines and readable, zoom-aware QP values."""
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from video_analyzer.models.block_array import NULL_INT


@dataclass(frozen=True)
class BlockAnnotations:
    paths: tuple = ()
    qp: np.ndarray | None = None

    @property
    def nbytes(self):
        return sum(path.elementCount() * 24 for _, path in self.paths) + (0 if self.qp is None else self.qp.nbytes)


def partition_paths(overlay, *, cancel=None):
    """Merge collinear shared edges, including unequal CU sizes and T junctions.

    Drawing each block rectangle independently doubles opacity on shared edges.
    Grouping also removes thousands of individual painter calls on UHD frames.
    """
    groups = {}
    for index, primitive in enumerate(overlay.primitives):
        if cancel is not None and index % 256 == 0:
            cancel.raise_if_cancelled()
        style = (primitive.rgba, overlay.opacity, primitive.dashed)
        for (x0, y0), (x1, y1) in zip(primitive.points, primitive.points[1:]):
            axis, position, start, end = ('h', y0, x0, x1) if y0 == y1 else ('v', x0, y0, y1)
            if start != end:
                groups.setdefault((style, axis, position), []).append((min(start, end), max(start, end)))
    paths = {}
    for index, ((style, axis, position), intervals) in enumerate(groups.items()):
        if cancel is not None and index % 256 == 0:
            cancel.raise_if_cancelled()
        path = paths.setdefault(style, QPainterPath())
        intervals.sort()
        start, end = intervals[0]
        for left, right in intervals[1:] + [(float('inf'), float('inf'))]:
            if left <= end:
                end = max(end, right)
                continue
            if axis == 'h':
                path.moveTo(start, position)
                path.lineTo(end, position)
            else:
                path.moveTo(position, start)
                path.lineTo(position, end)
            start, end = left, right
    return tuple(paths.items())


def qp_cells(blocks):
    """Copy only the fields used to draw labels, never materialize BlockInfo objects."""
    array = blocks.blocks.array
    values = np.column_stack([array.column(name) for name in ('x', 'y', 'width', 'height', 'qp')])
    return values[values[:, 4] != NULL_INT]


class BlockAnnotationItem(QGraphicsItem):
    def __init__(self):
        super().__init__()
        self.annotations = BlockAnnotations()
        self._rect = QRectF()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(11)

    def set_annotations(self, annotations, width, height):
        self.prepareGeometryChange()
        self.annotations = annotations or BlockAnnotations()
        self._rect = QRectF(0, 0, width, height)
        self.update()

    def boundingRect(self):
        return self._rect

    def label_cells(self, exposed, scale, *, min_width=22, min_height=16):
        """Bound label work to visible blocks large enough to hold a screen-space value."""
        cells = self.annotations.qp
        if cells is None or not len(cells) or scale <= 0:
            return ()
        x, y, width, height, _ = cells.T
        mask = ((x < exposed.right()) & (x + width > exposed.left()) &
                (y < exposed.bottom()) & (y + height > exposed.top()) &
                (width * scale >= min_width) & (height * scale >= min_height))
        return cells[np.flatnonzero(mask)[:800]]

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for (rgba, opacity, dashed), path in self.annotations.paths:
            pen = QPen(QColor(*rgba[:3], round(rgba[3] * opacity)))
            pen.setWidthF(1.0)
            pen.setCosmetic(True)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        transform = painter.worldTransform()
        scale = (transform.m11() ** 2 + transform.m12() ** 2) ** .5
        painter.setFont(QFont('Sans Serif', 9))
        metrics = painter.fontMetrics()
        cells = self.label_cells(option.exposedRect, scale,
                                 min_width=metrics.horizontalAdvance('-63') + 6,
                                 min_height=metrics.height() + 2)
        painter.resetTransform()
        for x, y, width, height, qp in cells:
            box = transform.mapRect(QRectF(int(x), int(y), int(width), int(height)))
            text = str(int(qp))
            label = QRectF(0, 0, metrics.horizontalAdvance(text) + 6, metrics.height())
            label.moveCenter(box.center())
            painter.fillRect(label, QColor(12, 18, 26, 195))
            painter.setPen(QColor('#ffffff'))
            painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()
