"""有界帧条带：紧凑帧大小柱或可见区域的真实缩略图。"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QImage, QColor, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from video_analyzer.gui.i18n import labels
from video_analyzer.models.frame import FrameIndexEntry
from video_analyzer.models.cache import LruCache

CELL_WIDTH = 14
CELL_HEIGHT = 56
LABEL_HEIGHT = 14


class ThumbnailBar(QWidget):
    """帧类型条带。

    信号 ``frame_selected(decode_order)``。
    """

    frame_selected = Signal(int)
    viewport_changed = Signal()
    range_selected = Signal(int, int)
    zoom_requested = Signal(int, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._entries: list[FrameIndexEntry] = []
        self.mode = "size"
        self._cell_width = CELL_WIDTH
        self._drag_start = None
        self._range = None
        self._bitrate = {}
        self._bitrate_basis = ""
        self._max_bitrate = self._qp_span = 1
        self._qp_floor = 0
        self._images = LruCache(max_items=96, max_bytes=8 * 1024**2,
            sizeof=lambda item: item[0].sizeInBytes() if item[0] is not None else 0)
        self._bookmarks = set()
        self._current = 0
        self._display_order = False
        self._display_entries = []
        self._decode_cells = {}
        self._display_cells = {}
        self._max_size = 1
        self.setMinimumHeight(CELL_HEIGHT + LABEL_HEIGHT + 4)
        self.setMouseTracking(True)
        self.setToolTip("点击跳转到该帧")

    # ------------------------------------------------------------ 数据

    def set_entries(self, entries: list[FrameIndexEntry], frame_rate=None, bitrate=None) -> None:
        self._images.clear()
        self._entries = list(entries)
        self._range = self._drag_start = None
        from video_analyzer.core.timeline_metrics import rolling_bitrate
        self._bitrate, self._bitrate_basis = bitrate if bitrate is not None else rolling_bitrate(self._entries, frame_rate)
        self._max_bitrate = max(1, max(self._bitrate.values(), default=0))
        qp = [e.slice_qp for e in self._entries if e.slice_qp is not None]
        self._qp_floor = min(0, min(qp, default=0))
        self._qp_span = max(1, max(qp, default=0) - self._qp_floor)
        # Build order and normalization once per index, never per repaint/hover.
        self._display_entries = (sorted(self._entries, key=lambda e: e.display_order)
                                 if all(e.display_order is not None for e in self._entries)
                                 else self._entries)
        self._decode_cells = {e.decode_order: i for i, e in enumerate(self._entries)}
        self._display_cells = {e.decode_order: i for i, e in enumerate(self._display_entries)}
        self._max_size = max((e.size_bytes for e in self._entries), default=1) or 1
        self._update_width()
        self.update()

    def set_display_order(self, enabled: bool) -> None:
        """按显示顺序排列（FR-022）。"""
        self._display_order = enabled
        self.update()
        self.viewport_changed.emit()

    def set_current(self, decode_order: int) -> None:
        self._current = decode_order
        self.update()

    def _ordered(self) -> list[FrameIndexEntry]:
        return self._display_entries if self._display_order else self._entries

    def cell_for_decode(self, decode_order):
        return (self._display_cells if self._display_order else self._decode_cells).get(decode_order)

    @property
    def preview_mode(self):
        return self.mode == "preview"

    @property
    def cell_width(self):
        # Keep the native QWidget extent below Qt's 24-bit geometry limit.
        return 104 if self.preview_mode and len(self._entries) <= 100000 else min(self._cell_width, max(1, 16777215 // max(1, len(self._entries))))

    @property
    def shows_previews(self):
        return self.preview_mode and self.cell_width == 104

    def set_preview_mode(self, enabled):
        self.set_mode("preview" if enabled else "size")

    def set_mode(self, mode):
        self.mode = mode
        self.setMinimumHeight(94 if self.shows_previews else 74)
        self._update_width()
        self.resize(self.sizeHint())
        self.update()
        self.viewport_changed.emit()

    def set_range(self, start, end):
        if all(self.cell_for_decode(n) is not None for n in (start, end)):
            self._range = (start, end)
            self.update()

    def set_bookmarks(self, marks):
        self._bookmarks = set(marks)
        self.update()

    def put_thumbnail(self, number, image, reason=''):
        self._images.put(number, (image, reason))
        self.update()

    def missing_previews(self, left, width, limit=3):
        if not self.shows_previews or width <= 0:
            return []
        entries = self._ordered()
        first = max(0, left // self.cell_width)
        last = min(len(entries), first + 64, (left + width - 1) // self.cell_width + 1)
        return [entry.decode_order for entry in entries[first:last]
                if self._images.peek(entry.decode_order) is None][:limit]

    def _update_width(self) -> None:
        self.setMinimumWidth(min(16777215, max(1, len(self._entries)) * self.cell_width))

    def sizeHint(self) -> QSize:
        return QSize(
            min(16777215, max(1, len(self._entries)) * self.cell_width), 94 if self.shows_previews else 74
        )

    # ------------------------------------------------------------ 绘制

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.fillRect(self.rect(), QColor("#111c28"))
        entries = self._ordered()
        if not entries:
            painter.setPen(QColor(150, 150, 150))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, "未打开文件"
            )
            return

        if self.mode == "bitrate" and not self._bitrate:
            painter.setPen(QColor("#b7cbdc"))
            painter.drawText(event.rect(), Qt.AlignmentFlag.AlignCenter, self._bitrate_basis)
            return
        width = self.cell_width
        bounds = sorted(self.cell_for_decode(n) for n in self._range) if self._range else None
        visible = event.rect()

        first = max(0, visible.left() // self.cell_width)
        last = min(len(entries), visible.right() // self.cell_width + 1)
        for i in range(first, last):
            entry = entries[i]
            x = i * width
            if self.shows_previews:
                self._paint_preview(painter, entry, x)
                if bounds and bounds[0] <= i <= bounds[1]:
                    painter.fillRect(QRect(x, 90, width, 3), QColor("#a8ddff"))
                continue
            if x + width < visible.left() or x > visible.right():
                continue  # 视口裁剪 —— 万帧流不能全画

            r, g, b = labels.frame_type_color(entry.frame_type)
            # 柱高按帧大小 —— 一眼看出 I 帧峰值与异常大帧
            ratio = {
                "structure": 1,
                "size": entry.size_bytes / self._max_size,
                "qp": None if entry.slice_qp is None else (entry.slice_qp-self._qp_floor) / self._qp_span,
                "bitrate": self._bitrate.get(entry.decode_order, 0) / self._max_bitrate,
            }.get("size" if self.mode == "preview" else self.mode)
            bar_h = max(3, int(CELL_HEIGHT * ratio)) if ratio is not None else 0
            top = CELL_HEIGHT - bar_h + 2

            painter.fillRect(
                QRect(x + min(1, width-1), top, max(1, width - 2), bar_h), QColor(r, g, b)
            )
            if self.mode == "structure":
                painter.setPen(QColor("#121a24"))
                painter.drawText(QRect(x, 18, width, 20), Qt.AlignmentFlag.AlignCenter,
                                 entry.frame_type.value[:1].upper())
            if entry.decode_order in self._bookmarks:
                painter.fillRect(QRect(x+max(0, (width-6)//2), 2, min(width, 6), 3), QColor("#ffd23c"))
            if bounds and bounds[0] <= i <= bounds[1]:
                painter.fillRect(QRect(x, CELL_HEIGHT - 1, width, 3), QColor("#a8ddff"))
            if entry.is_idr:
                painter.setPen(QColor(255, 255, 255))
                painter.drawRect(QRect(x + 1, 2, max(0, width - 3), CELL_HEIGHT))

            if entry.decode_order == self._current:
                painter.setPen(QColor(255, 210, 60))
                painter.drawRect(QRect(x, 0, width - 1, CELL_HEIGHT + 2))

            # 帧号：太密时只标每 5 帧
            if len(entries) <= 40 or i % 5 == 0:
                painter.setPen(QColor(190, 190, 190))
                num = (
                    entry.display_order
                    if self._display_order and entry.display_order is not None
                    else entry.decode_order
                )
                painter.drawText(
                    QRect(x - 6, CELL_HEIGHT + 2, width + 12, LABEL_HEIGHT),
                    Qt.AlignmentFlag.AlignCenter,
                    str(num),
                )

    # ------------------------------------------------------------ 交互

    def _entry_at(self, x: int) -> FrameIndexEntry | None:
        entries = self._ordered()
        idx = x // self.cell_width
        if 0 <= idx < len(entries):
            return entries[idx]
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        entry = self._entry_at(int(event.position().x()))
        if entry is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._drag_start = entry.decode_order
            self._range = (entry.decode_order, entry.decode_order)
            self.update()
        else:
            self.frame_selected.emit(entry.decode_order)

    def mouseReleaseEvent(self, event):
        if self._drag_start is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = None
            ordered = self._ordered()
            columns = sorted(self.cell_for_decode(n) for n in self._range)
            self.range_selected.emit(ordered[columns[0]].decode_order, ordered[columns[1]].decode_order)

    def wheelEvent(self, event):
        if self.shows_previews or not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(event)
            return
        old = self.cell_width
        self._cell_width = max(4, min(64, old + (4 if event.angleDelta().y() > 0 else -4)))
        if self.cell_width != old:
            x = int(event.position().x())
            self._update_width()
            self.resize(self.sizeHint())
            self.update()
            self.zoom_requested.emit(x, round(x * self.cell_width / old))
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        entry = self._entry_at(int(event.position().x()))
        if entry is None:
            self.setToolTip("")
            return
        if self._drag_start is not None:
            self._range = (self._drag_start, entry.decode_order)
            self.update()
        bitrate = self._bitrate.get(entry.decode_order)
        rate = f"\n1 秒码率 {bitrate/1000:.1f} kb/s · {self._bitrate_basis}" if bitrate is not None else ""
        disp = "-" if entry.display_order is None else entry.display_order
        qp = "-" if entry.slice_qp is None else f"{entry.slice_qp:.1f}"
        self.setToolTip(
            f"解码序 {entry.decode_order} / 显示序 {disp}\n"
            f"{labels.FRAME_TYPE_LABELS.get(entry.frame_type, '')}"
            f"{' (IDR)' if entry.is_idr else ''}\n"
            f"大小 {labels.format_bytes(entry.size_bytes)}  QP {qp}"
            + rate + ("\n预览不可用：" + self._images.peek(entry.decode_order)[1]
               if self._images.peek(entry.decode_order) and self._images.peek(entry.decode_order)[0] is None else "")
        )

    def _paint_preview(self, painter, entry, x):
        width = self.cell_width
        painter.fillRect(QRect(x+2, 2, width-4, 88), QColor('#1b2b3c'))
        r, g, b = labels.frame_type_color(entry.frame_type)
        painter.fillRect(QRect(x+2, 2, width-4, 3), QColor(r, g, b))
        painter.setPen(QColor(r, g, b))
        painter.drawText(QRect(x+7, 6, width-14, 16), Qt.AlignmentFlag.AlignLeft,
                         f'D{entry.decode_order}  {entry.frame_type.value}' + ('  ◆' if entry.is_idr else ''))
        cached = self._images.peek(entry.decode_order)
        box = QRect(x+6, 24, width-12, 49)
        if cached and cached[0] is not None:
            image = cached[0]
            size = image.size().scaled(box.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(box.center())
            painter.drawImage(target, image)
        else:
            painter.setPen(QColor('#8ba1b7'))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, '不可用' if cached else '按需预览')
        painter.setPen(QColor('#acbfd1'))
        painter.drawText(QRect(x+6, 74, width-12, 14), Qt.AlignmentFlag.AlignLeft,
                         f'POC {entry.poc if entry.poc is not None else "—"} · {labels.format_bytes(entry.size_bytes)}')
        if entry.decode_order in self._bookmarks:
            painter.setPen(QColor('#ffd23c'))
            painter.drawText(QRect(x+width-24, 6, 18, 16), Qt.AlignmentFlag.AlignCenter, '★')
        if entry.decode_order == self._current:
            painter.setPen(QColor('#66cbff'))
            painter.drawRect(QRect(x+1, 1, width-3, 90))

    def showEvent(self, event):
        super().showEvent(event)
        self.viewport_changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewport_changed.emit()
