"""解码图视图（T076、FR-018/023/024）。

QGraphicsView 承载：底图 + 叠加层 + 缩放平移。
放大时用最近邻插值 —— 用户要看的是像素本身，不是平滑后的猜测。
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
)

from video_analyzer.models.frame import DecodedFrame

MIN_SCALE = 0.05
MAX_SCALE = 32.0
"""上限 32 倍 —— FR-023 要求至少 8 倍，留足余量看单像素。"""

NEAREST_NEIGHBOUR_THRESHOLD = 1.5
"""超过此缩放倍数切换为最近邻插值（放大看像素），以下用平滑（缩小防锯齿）。"""


def yuv420_to_rgb(frame: DecodedFrame) -> np.ndarray:
    """默认 BT.601 有限范围显示；共用无 Qt 的核心转换实现。"""
    from video_analyzer.core.color import frame_to_rgb
    if not frame.planes:
        return np.zeros((1, 1, 3), dtype=np.uint8)
    return frame_to_rgb(frame)


def numpy_to_qimage(rgb: np.ndarray) -> QImage:
    """RGB ndarray → QImage。**必须 copy()** —— 否则 numpy 缓冲释放后
    QImage 指向野内存，表现为随机花屏。"""
    h, w, _ = rgb.shape
    contiguous = np.ascontiguousarray(rgb)
    image = QImage(contiguous.data, w, h, 3 * w, QImage.Format.Format_RGB888)
    return image.copy()


class PictureView(QGraphicsView):
    """解码图视图。

    信号：
      * ``pixel_hovered(x, y)`` —— 鼠标所在的图像像素坐标
      * ``block_clicked(x, y)`` —— 点击的图像像素坐标（FR-030 的命中入口）
    """

    pixel_hovered = Signal(int, int)
    block_clicked = Signal(int, int)
    scale_changed = Signal(float)
    region_selected = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)

        self._base_item = QGraphicsPixmapItem()
        self._scene.addItem(self._base_item)
        self._overlay_item = QGraphicsPixmapItem()
        self._overlay_item.setZValue(10)
        self._scene.addItem(self._overlay_item)
        from video_analyzer.gui.views.block_annotations import BlockAnnotationItem
        self._annotations = BlockAnnotationItem()
        self._scene.addItem(self._annotations)

        # 悬停高亮框：始终在最上层，随光标对齐到块网格
        self._hover_box = QGraphicsRectItem()
        pen = QPen(QColor(255, 210, 60), 0)  # 宽度 0 = 缩放无关的 1px
        pen.setCosmetic(True)
        self._hover_box.setPen(pen)
        self._hover_box.setBrush(Qt.BrushStyle.NoBrush)
        self._hover_box.setZValue(20)
        self._hover_box.setVisible(False)
        self._scene.addItem(self._hover_box)

        self._ctu_box = QGraphicsRectItem()
        unit_pen = QPen(QColor('#46e4f2'), 3)
        unit_pen.setCosmetic(True)
        self._ctu_box.setPen(unit_pen)
        self._ctu_box.setZValue(21)
        self._ctu_box.hide()
        self._scene.addItem(self._ctu_box)
        self._selected_box = QGraphicsRectItem()
        self._selected_box.setPen(pen)
        self._selected_box.setZValue(22)
        self._selected_box.hide()
        self._scene.addItem(self._selected_box)
        self._selected_block = None
        self._selected_unit = None

        self._region_item = QGraphicsRectItem()
        self._region_item.setPen(QPen(QColor('#6de1ff'), 0))
        self._region_item.setZValue(25)
        self._region_item.hide()
        self._scene.addItem(self._region_item)
        self._difference_marker = QGraphicsRectItem()
        self._difference_marker.setPen(QPen(QColor('#ff5656'), 0))
        self._difference_marker.setZValue(30)
        self._difference_marker.hide()
        self._scene.addItem(self._difference_marker)
        self.region = None
        self._region_start = None
        self._sample_frame = None
        self.sample_component = 'Y'
        self.show_grid = False
        self.show_values = False
        self.show_ruler = True
        self._scale = 1.0
        self._frame_size = (0, 0)
        self._block_size = 16
        self._blocks = None
        self._info_visible = True
        self._picture_visible = True
        self._pending = False
        self._press_pos = None

        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setMouseTracking(True)
        self.setBackgroundBrush(Qt.GlobalColor.darkGray)

    # ------------------------------------------------------------ 内容

    def set_frame(self, frame: DecodedFrame, *, image: QImage | None = None) -> None:
        self.set_difference_marker(None)
        if not frame.ok:
            self.clear()
            return
        if image is None:
            image = numpy_to_qimage(yuv420_to_rgb(frame))
        self._sample_frame = frame
        pixmap = QPixmap.fromImage(image)
        first = self._frame_size != (frame.width, frame.height)
        self._base_item.setPixmap(pixmap)
        self._frame_size = (frame.width, frame.height)
        self._scene.setSceneRect(0, 0, frame.width, frame.height)
        if self.region and (self.region[0] + self.region[2] > frame.width or self.region[1] + self.region[3] > frame.height):
            self.set_region(None)
        if first:
            self.fit_to_window()

    def set_overlay(self, image: QImage | None) -> None:
        """设置叠加层图像。整层一张 QImage —— UHD 下不能逐块建 item
        （plan 风险表：8160 个 QGraphicsItem/帧不可行）。"""
        if image is None:
            self.set_annotations(None)
            self._overlay_item.setPixmap(QPixmap())
            return
        self._overlay_item.setPixmap(QPixmap.fromImage(image))

    def set_annotations(self, annotations):
        self._annotations.set_annotations(annotations, *self._frame_size)

    def set_label_budget(self, budget):
        from video_analyzer.gui.views.block_annotations import LABEL_BUDGETS
        if type(budget) is not int or budget not in LABEL_BUDGETS:
            raise ValueError('无效的 QP 数字密度')
        if self._annotations.label_budget != budget:
            self._annotations.label_budget = budget
            self._annotations.update()

    def zoom_to_block(self, block):
        if block is None:
            return
        viewport = self.viewport().size()
        self.set_scale(min(viewport.width()/(block.width*3), viewport.height()/(block.height*3)))
        self.centerOn(block.x+block.width/2, block.y+block.height/2)

    def clear(self) -> None:
        self.set_difference_marker(None)
        self._sample_frame = None
        self.set_pending(False)
        self.set_region(None)
        self._base_item.setPixmap(QPixmap())
        self._overlay_item.setPixmap(QPixmap())
        self.set_annotations(None)
        self._hover_box.setVisible(False)
        self._frame_size = (0, 0)
        self.set_blocks(None)

    def set_picture_visible(self, visible):
        self._picture_visible = visible
        self._base_item.setVisible(visible and not self._pending)

    def set_pending(self, pending):
        self._pending = pending
        self._base_item.setVisible(self._picture_visible and not pending)
        self.viewport().update()

    def set_info_visible(self, visible):
        self._info_visible = visible
        self._overlay_item.setVisible(visible)
        self._annotations.setVisible(visible)
        if not visible:
            self._hover_box.hide()
        self.select_block(self._selected_block, self._selected_unit)

    # ------------------------------------------------------------ 缩放

    @property
    def scale_factor(self) -> float:
        return self._scale

    def set_scale(self, scale: float) -> None:
        scale = max(MIN_SCALE, min(MAX_SCALE, scale))
        self.resetTransform()
        self.scale(scale, scale)
        self._scale = scale
        # 放大看像素用最近邻，缩小防锯齿用平滑（FR-023）
        self.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform,
            scale < NEAREST_NEIGHBOUR_THRESHOLD,
        )
        self.scale_changed.emit(scale)

    def zoom_in(self) -> None:
        self.set_scale(self._scale * 1.25)

    def zoom_out(self) -> None:
        self.set_scale(self._scale / 1.25)

    def zoom_actual(self) -> None:
        self.set_scale(1.0)

    def fit_to_window(self) -> None:
        w, h = self._frame_size
        if not w or not h:
            return
        vp = self.viewport().size()
        scale = min(vp.width() / w, vp.height() / h) * 0.98
        self.set_scale(scale)
        self.centerOn(w / 2, h / 2)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            self.set_scale(self._scale * (1.15 if delta > 0 else 1 / 1.15))
            event.accept()
        else:
            super().wheelEvent(event)

    # ------------------------------------------------------------ 交互

    def _image_pos(self, view_pos) -> tuple[int, int] | None:
        scene_pos: QPointF = self.mapToScene(view_pos)
        x, y = scene_pos.x(), scene_pos.y()
        w, h = self._frame_size
        if 0 <= x < w and 0 <= y < h:
            return int(x), int(y)
        return None

    def mouseMoveEvent(self, event) -> None:
        if self._region_start is not None:
            self._update_region(event.position().toPoint())
            event.accept()
            return
        pos = self._image_pos(event.position().toPoint())
        if pos:
            self.pixel_hovered.emit(*pos)
            self._update_hover_box(*pos)
        else:
            self._hover_box.setVisible(False)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_box.setVisible(False)
        super().leaveEvent(event)

    # ------------------------------------------------------ 悬停高亮

    def set_block_size(self, size: int) -> None:
        """设置块网格尺寸。H.264 为 16；后续标准的 CTU/superblock 更大。"""
        self._block_size = max(1, size)

    def set_blocks(self, blocks) -> None:
        self._blocks = blocks
        self._hover_box.setVisible(False)

        if blocks is None:
            self.select_block(None)

    def select_block(self, block, coding_unit=None) -> None:
        self._selected_block = block
        self._selected_unit = coding_unit
        self._hover_box.hide()
        self._selected_box.setVisible(self._info_visible and block is not None)
        self._ctu_box.setVisible(self._info_visible and block is not None and coding_unit is not None)
        if block is not None:
            self._selected_box.setRect(block.x, block.y, block.width, block.height)
        if coding_unit is not None:
            _, x, y, size = coding_unit
            width, height = self._frame_size
            self._ctu_box.setRect(x, y, min(size, width-x), min(size, height-y))

    def _update_hover_box(self, x: int, y: int) -> None:
        block = self._blocks.block_at(x, y) if self._info_visible and self._blocks is not None else None
        self._hover_box.setVisible(block is not None and self._selected_block is None)
        if self._hover_box.isVisible():
            self._hover_box.setRect(block.x, block.y, block.width, block.height)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            start = self._image_pos(event.position().toPoint())
            if start:
                self._region_start = start
                self._press_pos = None
                self._update_region(event.position().toPoint())
                event.accept()
                return
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._region_start is not None:
            self._update_region(event.position().toPoint())
            self._region_start = None
            self.region_selected.emit(self.region)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            from PySide6.QtWidgets import QApplication
            end = event.position().toPoint()
            if (end - self._press_pos).manhattanLength() < QApplication.startDragDistance():
                pos = self._image_pos(end)
                if pos:
                    self.block_clicked.emit(*pos)
            self._press_pos = None
        super().mouseReleaseEvent(event)

    def set_difference_marker(self, point):
        self._difference_marker.setVisible(point is not None)
        if point is not None:
            self._difference_marker.setRect(point[0],point[1],1,1)

    def set_region(self, rect):
        self.region = tuple(rect) if rect is not None else None
        self._region_item.setVisible(self.region is not None)
        if self.region:
            self._region_item.setRect(*self.region)

    def _update_region(self, position):
        point = self.mapToScene(position)
        width, height = self._frame_size
        if not width or not height:
            return
        x, y = max(0, min(width-1, int(point.x()))), max(0, min(height-1, int(point.y())))
        sx, sy = self._region_start
        self.set_region((min(sx, x), min(sy, y), abs(x-sx)+1, abs(y-sy)+1))

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        width, height = self._frame_size
        if not width or not height:
            return
        import math
        x0, y0 = max(0, math.floor(rect.left())), max(0, math.floor(rect.top()))
        x1, y1 = min(width, math.ceil(rect.right())), min(height, math.ceil(rect.bottom()))
        painter.save()
        if self.show_grid and self._scale >= 8:
            painter.setPen(QPen(QColor(120, 190, 220, 110), 0))
            for x in range(x0, x1+1):
                painter.drawLine(QPointF(x, y0), QPointF(x, y1))
            for y in range(y0, y1+1):
                painter.drawLine(QPointF(x0, y), QPointF(x1, y))
        painter.resetTransform()
        if self.show_values and not self._pending and self._scale >= 24 and self._sample_frame is not None:
            index = {'Y': 0, 'U': 1, 'V': 2}.get(self.sample_component, 0)
            if index < len(self._sample_frame.planes):
                plane = self._sample_frame.planes[index]
                ph, pw = plane.shape
                font = painter.font()
                font.setPointSize(8)
                painter.setFont(font)
                # Only visible cells are visited; cap labels even on unusually large displays.
                remaining = 800
                for y in range(y0, y1):
                    for x in range(x0, x1):
                        if remaining <= 0:
                            break
                        remaining -= 1
                        point = self.mapFromScene(QPointF(x+.5, y+.5))
                        box = QRectF(point.x()-self._scale/2, point.y()-7, self._scale, 14)
                        painter.fillRect(box, QColor(0, 0, 0, 160))
                        painter.setPen(QColor('#ffffff'))
                        painter.drawText(box, Qt.AlignmentFlag.AlignCenter,
                                         str(int(plane[y*ph//height, x*pw//width])))
                    if remaining <= 0:
                        break
        if self.show_ruler:
            # A pixel scale, independent of display DPI or physical dimensions.
            target = 100 / self._scale
            power = 10 ** math.floor(math.log10(max(target, .001)))
            units = max(1, next((factor*power for factor in (5, 2, 1) if factor*power <= target), power))
            length = units * self._scale
            y = self.viewport().height()-22
            painter.fillRect(QRectF(12, y-21, max(130, length+18), 36), QColor(0, 0, 0, 170))
            painter.setPen(QPen(QColor('#c6eaff'), 1))
            painter.drawLine(QPointF(20, y), QPointF(20+length, y))
            painter.drawLine(QPointF(20, y-4), QPointF(20, y+4))
            painter.drawLine(QPointF(20+length, y-4), QPointF(20+length, y+4))
            painter.drawText(QPointF(20, y-7), f'{units:g} px · {self._scale*100:.0f}%')
        painter.restore()
