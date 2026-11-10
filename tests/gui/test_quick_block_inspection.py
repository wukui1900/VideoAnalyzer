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


def test_custom_gradient_keeps_colors_when_range_changes_and_reuses_blocks(loaded):
    from PySide6.QtGui import QColor
    bridge, getter, _ = loaded
    bridge.setLayer('qp_heatmap', True)
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    bridge.setQuantizerColor('low', QColor('#c80000'))
    bridge.runner.tasks[-1].run()
    bridge.setQuantizerColor('high', QColor('#0000f0'))
    bridge.runner.tasks[-1].run()
    bridge.setQuantizerStyle('custom', True, -12, 63)
    bridge.runner.tasks[-1].run()
    assert bridge.quantizerConfig == dict(preset='custom', locked=True,
        minimum=-12, maximum=63, lowColor='#c80000', highColor='#0000f0')
    assert bridge.quantizerLegendAvailable
    assert bridge._quantizer_spec.low_color == (200, 0, 0)
    assert bridge._quantizer_spec.high_color == (0, 0, 240)
    assert '自定义渐变' in bridge.quantizerSummary
    getter.assert_called_once()
    style = bridge._quantizer_style
    bridge.setQuantizerColor('wrong', QColor('red'))
    bridge.setQuantizerColor('low', QColor())
    assert bridge._quantizer_style == style
    bridge.resetQuantizerStyle()
    bridge.runner.tasks[-1].run()
    assert bridge.quantizerConfig['preset'] == 'sequential'
    assert not bridge.quantizerConfig['locked']
    getter.assert_called_once()


def test_legend_clears_immediately_on_seek_and_rejects_old_style_results(loaded):
    from PySide6.QtGui import QColor
    bridge, getter, _ = loaded
    bridge.setLayer('qp_heatmap', True)
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    assert bridge.quantizerLegendAvailable
    bridge.setQuantizerColor('low', QColor('red'))
    obsolete = bridge.runner.tasks[-1]
    bridge.setQuantizerColor('low', QColor('blue'))
    current = bridge.runner.tasks[-1]
    current.run()
    obsolete.run()
    assert bridge._quantizer_spec.low_color == (0, 0, 255)
    bridge.seek(1)
    assert not bridge.quantizerLegendAvailable
    getter.assert_called_once()


def test_quantizer_scale_matches_custom_endpoints_and_clears_without_data(loaded):
    from PySide6.QtGui import QColor
    from video_analyzer.gui.quick.quantizer_scale import QuantizerScale
    bridge, _, _ = loaded
    bridge.setLayer('qp_heatmap', True)
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    bridge.setQuantizerColor('low', QColor('#c80000'))
    bridge.runner.tasks[-1].run()
    bridge.setQuantizerColor('high', QColor('#0000f0'))
    bridge.runner.tasks[-1].run()
    scale = QuantizerScale()
    scale.setWidth(258)
    scale.setHeight(40)
    scale.set_bridge(bridge)
    def render():
        image = QImage(258, 40, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        scale.paint(painter)
        painter.end()
        return image
    image = render()
    assert image.pixelColor(2, 8).red() >= 195
    assert image.pixelColor(255, 8).blue() >= 235
    middle = image.pixelColor(129, 8)
    assert abs(middle.red()-100) <= 4 and abs(middle.blue()-120) <= 4
    bridge.setLayer('qp_heatmap', False)
    assert not bridge.quantizerLegendAvailable
    assert render().pixelColor(129, 8).alpha() == 0


@pytest.mark.parametrize('missing_backend', [True, False])
def test_missing_quantizer_data_never_displays_valid_legend(loaded, missing_backend):
    from video_analyzer.models.blocks import BlockInfo, BlockInfoSet
    from video_analyzer.models.enums import AvailabilityState, MbType
    bridge, getter, original = loaded
    getter.return_value = (BlockInfoSet.unavailable(0, AvailabilityState.UNAVAILABLE_TOOL_MISSING,
        '缺少测试后端') if missing_backend else BlockInfoSet(
        frame_decode_order=0, source=original.source, availability=AvailabilityState.AVAILABLE,
        mb_width=1, mb_height=1, blocks=(BlockInfo(x=0, y=0, width=16, height=16,
            mb_type=MbType.INTRA_16X16, qp=None),)))
    bridge.setLayer('qp_heatmap', True)
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    assert not bridge.quantizerLegendAvailable
    if missing_backend:
        assert '缺少测试后端' in bridge.status


def test_new_motion_layers_share_extraction_and_reference_annotations(loaded):
    from video_analyzer.models.blocks import BlockInfo, BlockInfoSet, MotionVector
    from video_analyzer.models.enums import AvailabilityState, MbType
    bridge, getter, _ = loaded
    getter.return_value = BlockInfoSet(frame_decode_order=0,availability=AvailabilityState.AVAILABLE,
        blocks=(BlockInfo(x=0,y=0,width=16,height=16,mb_type=MbType.INTER_16X16,
            motion_vectors=(MotionVector(part_x=0,part_y=0,part_w=16,part_h=16,
                mv_x=0,mv_y=0,list_idx=0,ref_idx=0),)),))
    bridge.setLayer('simple_motion',True)
    bridge.setLayer('reference_index',True)
    bridge.selectBlock(8,8)
    bridge.runner.tasks[0].run()
    bridge.runner.tasks[-1].run()
    getter.assert_called_once()
    assert bridge.annotations.references.tolist() == [[0,0,16,16,0,-1]]
    assert 'L0' in bridge.layerLegend and '来源' in bridge.layerLegend
    bridge.setLabelBudget(0)
    getter.assert_called_once()
    assert bridge.detailSource


def test_quick_statistics_share_extraction_and_reset_on_seek(loaded):
    bridge,getter,_=loaded
    entry=bridge.session.index.entry(0)
    bridge._width,bridge._height=bridge.session._dimensions(entry)
    bridge.setLayer('mb_partition',True)
    bridge.requestBlockStatistics()
    bridge.selectBlock(8,8)
    assert len(bridge.runner.tasks)==1
    bridge.runner.tasks[0].run()
    for task in bridge.runner.tasks[1:]:task.run()
    getter.assert_called_once()
    assert bridge.blockStatistics['frame']==0
    assert bridge.blockStatistics['coverage_percent']==100
    assert '非块均值' in bridge.statisticsSummary
    bridge.requestBlockStatistics()
    obsolete=bridge.runner.tasks[-1]
    bridge.seek(1)
    obsolete.run()
    assert not bridge.blockStatistics
