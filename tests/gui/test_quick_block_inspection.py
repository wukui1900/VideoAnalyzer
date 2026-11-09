"""Quick uses viewport annotations and shares real block extraction across consumers."""
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

from video_analyzer.core.session import AnalysisSession
from video_analyzer.gui.quick.annotations import AnnotationCanvas
from video_analyzer.gui.quick.app import FrameImages, QuickBridge, create_engine
from video_analyzer.gui.views.block_annotations import BlockAnnotations, partition_paths
from video_analyzer.gui.views.picture_view import numpy_to_qimage, yuv420_to_rgb
from video_analyzer.core.overlay_builder import build_overlay
from video_analyzer.models.enums import OverlayKind


class ManualRunner:
    def __init__(self):
        self.tasks = []

    def submit(self, worker, **kwargs):
        self.tasks.append(worker)

    def cancel_current(self):
        for task in self.tasks:
            task.cancel()

    def wait(self, *args):
        return True

    def clear(self):
        self.tasks.clear()


@pytest.fixture
def loaded(qapp, fixture_path, monkeypatch):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    session.build_index()
    blocks = session.blocks(0)
    assert blocks.ok
    session._block_cache.clear()
    getter = Mock(return_value=blocks)
    monkeypatch.setattr(session, 'blocks', getter)
    bridge = QuickBridge(FrameImages())
    bridge.runner = ManualRunner()
    bridge.session = session
    bridge._shown = 0
    bridge.images.put('base', numpy_to_qimage(yuv420_to_rgb(session.frame(0))))
    yield bridge, getter, blocks
    bridge.shutdown()
    session.clear_caches()


def test_layers_and_repeated_clicks_share_one_extraction_and_latest_selection(loaded):
    bridge, getter, blocks = loaded
    bridge.setLayer('mb_partition', True)
    bridge.selectBlock(10, 10)
    bridge.selectBlock(120, 100)
    bridge.setLayer('qp_heatmap', True)
    assert len(bridge.runner.tasks) == 1
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    getter.assert_called_once()
    block = blocks.block_at(120, 100)
    assert bridge.selected == [block.x, block.y, block.width, block.height]
    assert bridge.annotations.paths
    assert bridge.annotations.qp is not None
    assert not bridge.images.get('detail').isNull()
    assert bridge.detailSource
    assert 'QP 粒度' in bridge.detail


def test_seek_clears_old_picture_preview_and_rejects_late_blocks(loaded):
    bridge, _, _ = loaded
    bridge.selectBlock(100, 100)
    extraction = bridge.runner.tasks[0]
    bridge.seek(1)
    assert not bridge.baseSource
    assert not bridge.detailSource
    assert not bridge.annotations.paths
    extraction.run()
    assert bridge.selected == []
    assert not bridge.detailSource


def test_disabling_layer_during_extraction_keeps_it_disabled(loaded):
    bridge, getter, _ = loaded
    bridge.setLayer('mb_partition', True)
    bridge.selectBlock(100, 100)
    bridge.setLayer('mb_partition', False)
    bridge.runner.tasks[0].run()
    getter.assert_called_once()
    assert len(bridge.runner.tasks) == 1
    assert not bridge.annotations.paths
    assert not bridge.overlaySource
    assert bridge.detailSource


def test_cached_overlay_and_density_changes_do_not_repeat_native_work(loaded):
    bridge, getter, _ = loaded
    bridge.setLayer('mb_partition', True)
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    initial = bridge.annotations
    count = len(bridge.runner.tasks)
    bridge.setLabelBudget(200)
    bridge.setLabelBudget(0)
    assert bridge.labelBudget == 0
    bridge.setLabelBudget(999999)
    assert bridge.labelBudget == 0
    bridge._refresh_overlay()
    assert len(bridge.runner.tasks) == count
    assert bridge.annotations is initial
    getter.assert_called_once()


@pytest.mark.parametrize('zoom', [1, 2, 8])
def test_quick_cosmetic_lines_align_after_scroll_at_every_zoom(loaded, zoom):
    bridge, _, blocks = loaded
    overlay = build_overlay(OverlayKind.MB_PARTITION, blocks, opacity=1)
    bridge.annotations = BlockAnnotations(partition_paths(overlay))
    canvas = AnnotationCanvas()
    canvas.set_bridge(bridge)
    canvas.setWidth(128)
    canvas.setHeight(128)
    canvas.set_zoom(zoom)
    canvas.set_offset_x(-8*zoom)
    image = QImage(128, 128, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    canvas.paint(painter)
    painter.end()
    # Source x=16 moves to screen x=(16-8)*zoom, with a one-pixel stroke.
    row = [image.pixelColor(x, 4*zoom).alpha() for x in range(8*zoom-3, 8*zoom+4)]
    assert sum(value > 0 for value in row) == 1
    assert max(row) == 210


def test_quick_annotation_surface_stays_within_viewport_when_zoomed(qapp):
    engine, bridge = create_engine()
    try:
        root = engine.rootObjects()[0]
        canvas = root.findChild(AnnotationCanvas, 'blockAnnotations')
        assert canvas is not None
        root.setProperty('zoom', 32.)
        qapp.processEvents()
        assert canvas.width() <= root.width()
        assert canvas.width() >= root.width()*.5
        assert canvas.height() <= root.height()
        assert canvas.zoom == 32.
    finally:
        bridge.shutdown()
        for root in engine.rootObjects():
            root.close()
        engine.deleteLater()
        qapp.processEvents()


def test_quantizer_style_repaints_cached_blocks_without_extraction(loaded):
    bridge, getter, _ = loaded
    bridge.setLayer('qp_heatmap', True)
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    initial = bridge.images.get('overlay').copy()
    bridge.setQuantizerStyle('heat', True, 0, 63)
    bridge.runner.tasks[-1].run()
    getter.assert_called_once()
    assert bridge.images.get('overlay') != initial
    assert '0–63' in bridge.quantizerSummary
    assert '固定' in bridge.quantizerSummary
    previous = bridge._quantizer_style
    bridge.setQuantizerStyle('heat', True, 50, 10)
    assert bridge._quantizer_style == previous
