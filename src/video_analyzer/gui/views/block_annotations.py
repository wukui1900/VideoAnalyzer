"""One canvas item for cosmetic partition lines and readable, zoom-aware QP/reference values."""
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
    references: np.ndarray | None = None
    reference_opacity: float = .6

    @property
    def nbytes(self):
        return sum(path.elementCount() * 24 for _, path in self.paths) + sum(0 if cells is None else cells.nbytes for cells in (self.qp, self.references))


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


LABEL_BUDGETS = (0, 200, 800, 1600)


def visible_qp_cells(annotations, exposed, scale, *, min_width=22, min_height=16, budget=800):
    """Cull before labelling and distribute a bounded sample across the viewport."""
    cells = annotations.qp
    return visible_cells(cells, exposed, scale, min_width=min_width, min_height=min_height, budget=budget)


def visible_cells(cells, exposed, scale, *, min_width, min_height, budget):
    if cells is None or not len(cells) or scale <= 0 or budget == 0:
        return ()
    x, y, width, height = cells[:, :4].T
    mask = ((x < exposed.right()) & (x + width > exposed.left()) &
            (y < exposed.bottom()) & (y + height > exposed.top()) &
            (width * scale >= min_width) & (height * scale >= min_height))
    indices = np.flatnonzero(mask)
    if len(indices) > budget:
        indices = indices[np.linspace(0, len(indices)-1, budget, dtype=int)]
    return cells[indices]


def paint_block_annotations(painter, annotations, exposed, *, label_budget=800):
    """Shared Widgets/Quick paint path; callers supply the image-to-viewport transform."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    for (rgba, opacity, dashed), path in annotations.paths:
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
    cells = visible_qp_cells(annotations, exposed, scale,
                             min_width=metrics.horizontalAdvance('-63') + 6,
                             min_height=metrics.height() + 2, budget=label_budget)
    painter.resetTransform()
    for x, y, width, height, qp in cells:
        box = transform.mapRect(QRectF(int(x), int(y), int(width), int(height)))
        text = str(int(qp))
        label = QRectF(0, 0, metrics.horizontalAdvance(text) + 6, metrics.height())
        label.moveCenter(box.center())
        painter.fillRect(label, QColor(12, 18, 26, 195))
        painter.setPen(QColor('#ffffff'))
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)
    from video_analyzer.gui.views.reference_labels import draw_reference_pair
    references = visible_cells(annotations.references, exposed, scale,
        min_width=metrics.horizontalAdvance('0 / 0')+6,
        min_height=metrics.height()+2, budget=label_budget)
    for x, y, width, height, l0, l1 in references:
        box = transform.mapRect(QRectF(int(x), int(y), int(width), int(height)))
        draw_reference_pair(painter, box, int(l0) if l0 >= 0 else None,
                            int(l1) if l1 >= 0 else None, annotations.reference_opacity)
    painter.restore()


class BlockAnnotationItem(QGraphicsItem):
    def __init__(self):
        super().__init__()
        self.annotations = BlockAnnotations()
        self.label_budget = 800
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
        return visible_qp_cells(self.annotations, exposed, scale, min_width=min_width,
                                min_height=min_height, budget=self.label_budget)

    def paint(self, painter, option, widget=None):
        paint_block_annotations(painter, self.annotations, option.exposedRect,
                                label_budget=self.label_budget)
