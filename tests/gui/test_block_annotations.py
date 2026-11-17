"""Screen-space borders, real QP labels and selected-block image provenance."""
import numpy as np
import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem

from video_analyzer.core.overlay_builder import build_overlay
from video_analyzer.gui.views.block_annotations import (
    BlockAnnotationItem, BlockAnnotations, partition_paths, qp_cells,
)
from video_analyzer.gui.views.block_detail import BlockDetailPanel
from video_analyzer.models.blocks import BlockInfo, BlockInfoSet
from video_analyzer.models.enums import AvailabilityState, OverlayKind, QpGranularity


def blocks(*items):
    return BlockInfoSet(frame_decode_order=0, availability=AvailabilityState.AVAILABLE, blocks=items)


def paint(item, scale):
    image = QImage(256, 256, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(scale, scale)
    option = QStyleOptionGraphicsItem()
    option.exposedRect = QRectF(0, 0, 64, 64)
    item.paint(painter, option)
    painter.end()
    return image


@pytest.mark.parametrize('scale', [1, 2, 8])
def test_partition_border_remains_one_screen_pixel_at_every_zoom(qapp, scale):
    data = blocks(BlockInfo(x=0, y=0, width=16, height=16),
                  BlockInfo(x=16, y=0, width=16, height=8),
                  BlockInfo(x=16, y=8, width=16, height=8))
    overlay = build_overlay(OverlayKind.MB_PARTITION, data, opacity=1)
    item = BlockAnnotationItem()
    item.set_annotations(BlockAnnotations(partition_paths(overlay)), 32, 16)
    image = paint(item, scale)
    # A T-junction's shared vertical edge has one stroke and no doubled alpha.
    row = [image.pixelColor(x, 4*scale).alpha() for x in range(16*scale-3, 16*scale+4)]
    assert sum(alpha > 0 for alpha in row) == 1
    assert max(row) == 255


def test_qp_labels_are_exact_culled_and_missing_values_are_blank(qapp):
    data = blocks(BlockInfo(x=0, y=0, width=8, height=8, qp=0),
                  BlockInfo(x=8, y=0, width=8, height=8, qp=None),
                  BlockInfo(x=16, y=0, width=8, height=8, qp=63))
    item = BlockAnnotationItem()
    item.set_annotations(BlockAnnotations(qp=qp_cells(data)), 24, 8)
    assert not len(item.label_cells(QRectF(0, 0, 24, 8), 1))
    assert [int(row[4]) for row in item.label_cells(QRectF(0, 0, 24, 8), 4)] == [0, 63]
    assert [int(row[4]) for row in item.label_cells(QRectF(16, 0, 8, 8), 4)] == [63]
    image = paint(item, 4)
    assert any(image.pixelColor(x, y).alpha() for x in range(32) for y in range(32))
    assert all(image.pixelColor(x, y).alpha() == 0 for x in range(32, 64) for y in range(32))


def test_labels_have_a_fixed_visible_work_budget(qapp):
    item = BlockAnnotationItem()
    cells = np.array([(x*16, y*16, 16, 16, 26) for y in range(50) for x in range(50)])
    item.set_annotations(BlockAnnotations(qp=cells), 800, 800)
    assert len(item.label_cells(QRectF(0, 0, 800, 800), 4)) == 800
    sampled = item.label_cells(QRectF(0, 0, 800, 800), 4)
    assert sampled[0, :2].tolist() == [0, 0]
    assert sampled[-1, :2].tolist() == [784, 784]
    item.label_budget = 200
    assert len(item.label_cells(QRectF(0, 0, 800, 800), 4)) == 200
    item.label_budget = 0
    assert len(item.label_cells(QRectF(0, 0, 800, 800), 4)) == 0


def test_preview_uses_displayed_pixels_and_clears_on_frame_change(qtbot):
    panel = BlockDetailPanel()
    qtbot.addWidget(panel)
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    block = BlockInfo(x=8, y=8, width=8, height=8, qp=0, qp_granularity=QpGranularity.BLOCK)
    panel.show_block(block, image=image, component='Y', stage='residual')
    assert panel.preview_image is not None
    # Right crop centre stays red, rather than synthesized grey or another frame.
    assert panel.preview_image.pixelColor(254, 94).red() == 255
    assert panel.preview_image.pixelColor(254, 94).green() == 0
    assert 'residual' in panel.preview_caption.text()
    assert 'QP 0' in panel.preview_caption.text()
    panel.clear_block()
    assert panel.preview_image is None
    assert panel.preview.isHidden()
    assert panel.rowCount() == 0
    panel.show_block(None, reason_zh='数据缺失')
    assert panel.item(0, 1).text() == '数据缺失'
    assert panel.preview_image is None
