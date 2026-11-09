"""Shared pair layout for raster previews and viewport reference labels."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from video_analyzer.models import palette


def draw_reference_pair(painter, box, l0, l1, opacity):
    texts = (str(l0) if l0 is not None else '-', ' / ', str(l1) if l1 is not None else '-')
    metrics = painter.fontMetrics()
    widths = [metrics.horizontalAdvance(text) for text in texts]
    width, height = sum(widths) + 6, metrics.height() + 2
    if box.width() < width or box.height() < height:
        return
    label = QRectF(0, 0, width, height)
    label.moveCenter(box.center())
    painter.fillRect(label, QColor(12, 18, 26, round(195*opacity)))
    x = label.left() + 3
    for text, advance, color in zip(texts, widths,
            (palette.REF_L0_COLOR, (255, 255, 255, 255), palette.REF_L1_COLOR)):
        painter.setPen(QColor(*color[:3], round(color[3]*opacity)))
        painter.drawText(QRectF(x, label.top(), advance, height), Qt.AlignmentFlag.AlignCenter, text)
        x += advance
