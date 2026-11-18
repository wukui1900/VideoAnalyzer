"""宏块详情（T093、FR-030）。

点击宏块显示其完整属性。**不可得字段显示「不可用」而非 0**，
且 QP 若只有 slice 级则明确标注粒度（章程 I）。
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QPushButton, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from video_analyzer.gui.i18n import labels
from video_analyzer.models.blocks import BlockInfo
from video_analyzer.models.enums import QpGranularity

UNAVAILABLE = "不可用"

QP_GRANULARITY_LABELS = {
    QpGranularity.BLOCK: "块级",
    QpGranularity.SLICE: "切片级（非块级）",
    QpGranularity.UNAVAILABLE: UNAVAILABLE,
}


class BlockDetailPanel(QWidget):
    """Selected block crop, context and source-backed properties."""

    difference_requested = Signal(object)
    context_clicked = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.stage_selector = QComboBox()
        self.stage_selector.setAccessibleName('选块解码阶段')
        self.stage_selector.hide()
        layout.addWidget(self.stage_selector)
        self.preview = QLabel()
        self.preview.mousePressEvent = self._preview_clicked
        self._context_mapping = None
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.hide()
        self.preview_caption = QLabel()
        self.preview_caption.setWordWrap(True)
        self.preview_caption.hide()
        layout.addWidget(self.preview)
        layout.addWidget(self.preview_caption)
        self.secondary_summary = QLabel()
        self.secondary_summary.setWordWrap(True)
        self.secondary_summary.hide()
        layout.addWidget(self.secondary_summary)
        self.reference_frames = QComboBox()
        self.reference_frames.hide()
        layout.addWidget(self.reference_frames)
        self.table = QTableWidget(0, 2, self)
        self.block = None
        self._comparison_rows = 0
        self.comparison_report = None
        self.comparison_status = QLabel('选中块并打开参考 YUV，可查看块级 PSNR')
        self.comparison_status.setWordWrap(True)
        self.comparison_copy = QPushButton('复制块比较')
        self.comparison_copy.clicked.connect(self._copy_comparison)
        self.comparison_component = QComboBox()
        self.comparison_jump = QPushButton('定位首差')
        self.comparison_jump.clicked.connect(self._jump_difference)
        controls = QHBoxLayout()
        for widget in (self.comparison_copy,self.comparison_component,self.comparison_jump):
            controls.addWidget(widget)
        layout.addWidget(self.comparison_status)
        layout.addLayout(controls)
        layout.addWidget(self.table, 1)
        self.clear_comparison()
        self.table.setHorizontalHeaderLabels(labels.BLOCK_DETAIL_HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 140)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(140)
        self.preview_image = None

    def rowCount(self):
        return self.table.rowCount()

    def item(self, row, column):
        return self.table.item(row, column)

    def show_block(self, block: BlockInfo | None, *, reason_zh: str = "", image=None,
                   component='YUV', stage='final', coding_unit=None, blocks=None) -> None:
        self.clear_block()
        if block is None:
            self.table.setRowCount(1)
            self.table.setItem(0, 0, QTableWidgetItem("状态"))
            item = QTableWidgetItem(reason_zh or "未选中宏块")
            item.setToolTip(item.text())
            self.table.setItem(0, 1, item)
            self.table.resizeRowToContents(0)
            return

        self.block = block
        self.stage_selector.setVisible(self.stage_selector.count() > 0)
        rows = block_rows(block)
        transform_units = ()
        neighbors = ()
        if blocks is not None and coding_unit is not None:
            import numpy as np

            _, x, y, size = coding_unit
            array = blocks.blocks.array
            xs, ys, widths, heights = (array.column(name) for name in ('x', 'y', 'width', 'height'))
            indexes = np.flatnonzero((xs < x+size) & (xs+widths > x) & (ys < y+size) & (ys+heights > y))
            neighbors = tuple((xs[i], ys[i], widths[i], heights[i]) for i in indexes)
            grid = blocks.transform_grid
            if grid is not None and block.width == block.height:
                transform_units = grid.units_at(block.x, block.y, block.width)
                for index, (tx, ty, tw, th) in enumerate(transform_units):
                    rows.append((f'TU[{index}]', f'({tx}, {ty}) · {tw}×{th}'))
        if coding_unit is not None:
            name, x, y, size = coding_unit
            rows[2:2] = [
                (f"{name} 网格坐标", f"({x // size}, {y // size})"),
                (f"{name} 原点 / 尺寸", f"({x}, {y}) / {size}×{size}"),
                (f"块在 {name} 内的偏移", f"({block.x-x}, {block.y-y}) px"),
            ]

        self.table.setRowCount(len(rows))
        for r, (k, v) in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(k))
            item = QTableWidgetItem(v)
            item.setToolTip(v)
            self.table.setItem(r, 1, item)

        if image is not None and not image.isNull():
            self.preview_image = block_preview(block, image, coding_unit=coding_unit, neighbors=neighbors, transform_units=transform_units)
            if coding_unit is not None and self.preview_image is not None:
                _, x, y, size = coding_unit
                source = QRect(x, y, size, size).intersected(image.rect())
                self._context_mapping = (source, _fit_preview(QRectF(6, 24, 160, 140), source))
        if self.preview_image is not None:
            self.preview.setPixmap(QPixmap.fromImage(self.preview_image))
            self.preview.setToolTip('左图显示选块位置，右图显示选块、分区和运动矢量。')
            self.preview.show()
            self.preview_caption.setText(f'{component} · {stage} · ({block.x}, {block.y}) · {block.width}×{block.height} · QP {_or_unavailable(block.qp)}')
        else:
            self.preview_caption.setText('当前帧图像不可用；不生成示意像素')
        self.preview_caption.show()

    def _preview_clicked(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._context_mapping is None:
            return
        source, target = self._context_mapping
        point = event.position()
        point.setX(point.x() - (self.preview.width() - self.preview_image.width()) / 2)
        point.setY(point.y() - (self.preview.height() - self.preview_image.height()) / 2)
        if target.contains(point):
            x = min(source.right(), source.x() + int((point.x()-target.x()) * source.width()/target.width()))
            y = min(source.bottom(), source.y() + int((point.y()-target.y()) * source.height()/target.height()))
            self.context_clicked.emit(x, y)

    def clear_comparison(self, text='选中块并打开参考 YUV，可查看块级 PSNR'):
        for _ in range(self._comparison_rows):
            self.table.removeRow(0)
        self._comparison_rows = 0
        self.comparison_report = None
        self.comparison_status.setText(text)
        self.comparison_copy.setEnabled(False)
        self.comparison_jump.setEnabled(False)
        self.comparison_component.clear()
        self.comparison_component.setEnabled(False)

    def show_comparison(self, report):
        self.clear_comparison()
        self.comparison_report = report
        context = report['reference_context']
        self.comparison_status.setText(f"D{report['frame']} ↔ 参考帧 {context['reference_frame']} · 选块原始分量 PSNR" +
            (' · 仅统计画面内有效区域' if report['clipped'] else ''))
        self.comparison_status.setToolTip(f"参考快照：{context['reference']} · {context['order']} · {context['layout']}\n亮度区域 {report['luma_rect']}")
        for row,plane in enumerate(report['planes']):
            value = '∞ / exact' if plane['exact'] else f"{plane['psnr_db']:.4f} dB"
            value += f" · MSE {plane['mse']:.6g} · 不同 {plane['mismatches']}/{plane['sample_count']}\n分量区域 {plane['rect']}"
            self.table.insertRow(row)
            self.table.setItem(row,0,QTableWidgetItem(f"{plane['component']} 块 PSNR"))
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            self.table.setItem(row,1,item)
            self.table.resizeRowToContents(row)
            if plane['first_difference'] is not None:
                self.comparison_component.addItem(plane['component'],plane['first_difference'])
        self._comparison_rows = len(report['planes'])
        self.comparison_copy.setEnabled(True)
        self.comparison_component.setEnabled(self.comparison_component.count()>0)
        self.comparison_jump.setEnabled(self.comparison_component.count()>0)

    def _copy_comparison(self):
        if self.comparison_report is not None:
            import json
            QApplication.clipboard().setText(json.dumps(self.comparison_report,ensure_ascii=False,allow_nan=False,indent=2))

    def _jump_difference(self):
        point = self.comparison_component.currentData()
        if point is not None:
            self.difference_requested.emit(dict(point,component=self.comparison_component.currentText()))

    def clear_block(self) -> None:
        self.clear_comparison()
        self.block = None
        self.table.setRowCount(0)
        self._context_mapping = None
        self.stage_selector.hide()
        self.secondary_summary.hide()
        self.reference_frames.hide()
        self.preview.clear()
        self.preview.hide()
        self.preview_caption.clear()
        self.preview_caption.hide()
        self.preview_image = None


def _fit_preview(area, source):
    scale = min(area.width() / source.width(), area.height() / source.height())
    target = QRectF(0, 0, source.width() * scale, source.height() * scale)
    target.moveCenter(area.center())
    return target


def block_preview(block, image, *, coding_unit=None, neighbors=(), transform_units=()):
    """Bounded context and nearest-neighbour block crops from the displayed frame."""
    rect = QRect(block.x, block.y, block.width, block.height).intersected(image.rect())
    if rect.isEmpty():
        return None
    context = rect.adjusted(-max(16, rect.width()), -max(16, rect.height()),
                            max(16, rect.width()), max(16, rect.height())).intersected(image.rect())
    context_title = '邻域 · 黄色为选块'
    if coding_unit is not None:
        name, x, y, size = coding_unit
        context = QRect(x, y, size, size).intersected(image.rect())
        context_title = f'{name} · 黄色为选块'
    result = QImage(340, 170, QImage.Format.Format_RGB32)
    result.fill(QColor('#111923'))
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    for index, (area, source, title) in enumerate((
            (QRectF(6, 24, 160, 140), context, context_title),
            (QRectF(174, 24, 160, 140), rect, f'选块 · {block.width}×{block.height}'))):
        target = _fit_preview(area, source)
        scale = target.width() / source.width()
        painter.setPen(QColor('#dbeaff'))
        painter.drawText(QRectF(area.left(), 2, area.width(), 20), Qt.AlignmentFlag.AlignCenter, title)
        painter.drawImage(target, image, QRectF(source))
        painter.save()
        painter.setClipRect(target)
        painter.translate(target.left(), target.top())
        painter.scale(scale, scale)
        painter.translate(-source.x(), -source.y())
        pen = QPen(QColor('#ffdc6a'), 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(rect))
        if index == 0:
            painter.setPen(QPen(QColor('#131921'), 0))
            for x, y, width, height in neighbors:
                if (x, y, width, height) != (block.x, block.y, block.width, block.height):
                    painter.drawRect(QRectF(int(x), int(y), int(width), int(height)))
        else:
            for part in block.partitions:
                painter.drawRect(QRectF(part.x, part.y, part.width, part.height))
            painter.setPen(QPen(QColor('#55daee'), 0, Qt.PenStyle.DotLine))
            for geometry in transform_units:
                painter.drawRect(QRectF(*geometry))
            from video_analyzer.gui.views.overlay_layer import _draw_arrow
            from video_analyzer.models.blocks import Arrow
            from video_analyzer.models import palette
            for mv in block.motion_vectors:
                x, y = mv.center
                color = palette.MV_L0_COLOR if mv.list_idx == 0 else palette.MV_L1_COLOR
                mv_pen = QPen(QColor(*color), 1)
                mv_pen.setCosmetic(True)
                _draw_arrow(painter, Arrow(x0=x, y0=y, x1=x+mv.pixel_dx, y1=y+mv.pixel_dy,
                    rgba=color), 1, pen_cache={(color, 1): mv_pen})
        painter.restore()
    painter.end()
    return result


def _or_unavailable(value) -> str:
    return UNAVAILABLE if value is None else str(value)


def _bool_or_unavailable(value: bool | None) -> str:
    if value is None:
        return UNAVAILABLE
    return "是" if value else "否"


def _extra_value(stat) -> str:
    if stat.value is None:
        return UNAVAILABLE
    if isinstance(stat.value, tuple):
        return f"({stat.value[0]}, {stat.value[1]})"
    return str(stat.value)


def block_rows(block: BlockInfo) -> list[tuple[str, str]]:
    """Shared source-backed details; formatting never substitutes values for missing data."""
    rows: list[tuple[str, str]] = [
        ("位置", f"({block.x}, {block.y})"),
        ("尺寸", f"{block.width}x{block.height}"),
        ("块索引", _or_unavailable(block.mb_addr)),
        ("类型", labels.block_type_label(block)),
        ("原始类型值", _or_unavailable(block.mb_type_raw)),
        ("QP", _or_unavailable(block.qp)),
        ("QP 粒度", QP_GRANULARITY_LABELS[block.qp_granularity]),
        ("CBP", _or_unavailable(block.cbp)),
        ("帧内预测方向", _or_unavailable(block.intra_pred_mode)),
        ("切片索引", _or_unavailable(block.slice_index)),
        ("Skip", _bool_or_unavailable(block.is_skip)),
        ("分区数", str(len(block.partitions)) if block.partitions else UNAVAILABLE),
        ("运动矢量数", str(len(block.motion_vectors))),
        ("数据来源", block.source.value),
    ]

    for i, mv in enumerate(block.motion_vectors[:8]):
        direction = "前向 L0" if mv.list_idx == 0 else "后向 L1"
        ref = " ref=" + _or_unavailable(mv.ref_idx) + " POC=" + _or_unavailable(mv.ref_poc)
        rows.append(
            (
                f"MV[{i}] {direction}",
                f"({mv.pixel_dx:+.2f}, {mv.pixel_dy:+.2f}) px  "
                f"[原始 {mv.mv_x},{mv.mv_y} 1/4px]  "
                f"分区 {mv.part_w}x{mv.part_h}{ref}",
            )
        )
    if len(block.motion_vectors) > 8:
        rows.append(("…", f"另有 {len(block.motion_vectors) - 8} 个矢量"))

    for index, part in enumerate(block.partitions[:32]):
        rows.append((f"分区[{index}]", f"({part.x}, {part.y}) {part.width}×{part.height} · {len(part.motion_vectors)} 个 MV"))
    if len(block.partitions) > 32:
        rows.append(('其余分区', f'{len(block.partitions) - 32} 个（图中保留全部边界）'))

    for name, stat in sorted(block.extra.items()):
        rows.append((f"[扩展] {name}", _extra_value(stat)))
    return rows
