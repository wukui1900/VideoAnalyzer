"""叠加层渲染（T091、FR-028）。

**整层预渲染为一张 QImage**，而非逐块建 QGraphicsItem ——
UHD 一帧 8160 个宏块，建那么多 item 不可行（plan 风险表）。
着色块用 numpy 直接写像素（最快），线与箭头用 QPainter（数量少）。

多层叠加在同一张 RGBA 图上按 alpha 合成。
"""

from __future__ import annotations

from PySide6.QtCore import QLineF, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from video_analyzer.models.blocks import (
    Arrow,
    BlockOverlay,
    BorderPath,
    ControlPoints,
    FilledPolygon,
    FilledRect,
    LineSegment,
)

ARROW_HEAD_RATIO = 0.3
"""箭头头部占矢量长度的比例（上限由 head_size 限制）。"""


def render_overlays(
    overlays: list[BlockOverlay],
    width: int,
    height: int,
    *, cancel=None,
) -> QImage | None:
    """把多个叠加层合成为一张 RGBA 图。

    返回 None 表示没有任何可绘制内容（全部不可用或为空）。
    """
    drawable = [o for o in overlays if o.ok and o.primitives]
    if not drawable or width <= 0 or height <= 0:
        return None

    # Premultiplied storage and Qt source-over avoid full-frame numpy scratch
    # arrays per layer and keep transparent RGB mathematically correct.
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        _paint_overlays(painter, drawable, cancel=cancel)
    finally:
        painter.end()
    return image


def _paint_overlays(painter, drawable, *, cancel=None):
    colors = {}
    arrow_pens = {}
    vectors = []
    for overlay in drawable:
        layer_vectors = []
        for index, prim in enumerate(overlay.primitives):
            if cancel is not None and index % 256 == 0:
                cancel.raise_if_cancelled()
            if isinstance(prim, FilledRect):
                key = (prim.rgba, overlay.opacity)
                color = colors.get(key)
                if color is None:
                    color = _qcolor(*key)
                    colors[key] = color
                painter.fillRect(prim.x, prim.y, prim.width, prim.height, color)
            else:
                layer_vectors.append(prim)
        vectors.append((overlay, layer_vectors))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for overlay, primitives in vectors:
        for index, prim in enumerate(primitives):
            if cancel is not None and index % 256 == 0:
                cancel.raise_if_cancelled()
            _draw_vector(painter, prim, overlay.opacity, arrow_pens=arrow_pens)


def _qcolor(rgba: tuple[int, int, int, int], opacity: float) -> QColor:
    r, g, b, a = rgba
    return QColor(r, g, b, int(min(255, max(0, a * opacity))))


def _draw_vector(painter: QPainter, prim, opacity: float, *, arrow_pens=None) -> None:
    if isinstance(prim, Arrow):
        _draw_arrow(painter, prim, opacity, pen_cache=arrow_pens)
    elif isinstance(prim, BorderPath):
        _draw_path(painter, prim, opacity)
    elif isinstance(prim, LineSegment):
        pen = QPen(_qcolor(prim.rgba, opacity))
        pen.setWidthF(prim.line_width)
        painter.setPen(pen)
        painter.drawLine(QLineF(prim.x0, prim.y0, prim.x1, prim.y1))
    elif isinstance(prim, FilledPolygon):
        color = _qcolor(prim.rgba, opacity)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon([QPointF(x, y) for x, y in prim.points])
    elif isinstance(prim, ControlPoints):
        pen = QPen(_qcolor(prim.rgba, opacity))
        pen.setWidthF(1.5)
        painter.setPen(pen)
        for x, y, dx, dy in prim.points:
            painter.drawLine(QLineF(x, y, x + dx, y + dy))
            painter.drawEllipse(QPointF(x, y), 1.5, 1.5)


def _draw_path(painter: QPainter, path: BorderPath, opacity: float) -> None:
    pen = QPen(_qcolor(path.rgba, opacity))
    pen.setWidthF(path.line_width)
    if path.dashed:
        pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pts = [QPointF(x, y) for x, y in path.points]
    for i in range(len(pts) - 1):
        painter.drawLine(QLineF(pts[i], pts[i + 1]))


def _draw_arrow(painter: QPainter, arrow: Arrow, opacity: float, *, pen_cache=None) -> None:
    """画带箭头的矢量。箭头大小随矢量长度缩放，避免短矢量被箭头淹没。"""
    # UHD commonly has tens of thousands of arrows but only two list colors.
    # Reuse immutable pen styles within this render, preserving primitive order
    # and source-over compositing for overlapping semi-transparent vectors.
    key = (arrow.rgba, opacity)
    pen = pen_cache.get(key) if pen_cache is not None else None
    if pen is None:
        pen = QPen(_qcolor(arrow.rgba, opacity))
        pen.setWidthF(1.0)
        if pen_cache is not None:
            pen_cache[key] = pen
    painter.setPen(pen)

    dx = arrow.x1 - arrow.x0
    dy = arrow.y1 - arrow.y0
    length = (dx * dx + dy * dy) ** 0.5
    shaft = QLineF(arrow.x0, arrow.y0, arrow.x1, arrow.y1)
    if length < 1.5:
        painter.drawLine(shaft)
        return

    head = min(arrow.head_size, length * ARROW_HEAD_RATIO)
    ux, uy = dx / length, dy / length
    # Preserve the same three independent source-over strokes while crossing
    # the Python/Qt boundary once instead of three times per motion vector.
    bx, by = -ux * 0.8660254037844386 * head, -uy * 0.8660254037844386 * head
    sx, sy = uy * .5 * head, ux * .5 * head
    painter.drawLines([
        shaft,
        QLineF(arrow.x1, arrow.y1, arrow.x1 + bx + sx, arrow.y1 + by - sy),
        QLineF(arrow.x1, arrow.y1, arrow.x1 + bx - sx, arrow.y1 + by + sy),
    ])
