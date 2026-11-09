from types import SimpleNamespace
import numpy as np
import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QTransform
from video_analyzer.core.overlay_builder import build_overlay
from video_analyzer.gui.rendering import build_overlay_image
from video_analyzer.gui.views.overlay_layer import render_overlays
from video_analyzer.gui.views.block_annotations import BlockAnnotations, paint_block_annotations
from video_analyzer.models.blocks import BlockInfo, BlockInfoSet, Dot, LineSegment, MotionVector
from video_analyzer.models.enums import AvailabilityState, MbType, OverlayKind


def sample():
    return BlockInfoSet(frame_decode_order=0, availability=AvailabilityState.AVAILABLE,
        blocks=(BlockInfo(x=0,y=0,width=16,height=16,mb_type=MbType.INTER_16X16,
        motion_vectors=(MotionVector(part_x=0,part_y=0,part_w=16,part_h=16,
            mv_x=0,mv_y=0,list_idx=0,ref_idx=0),)),))


def test_reference_only_layer_retains_canvas_and_viewport_data(qapp):
    blocks = sample()
    session = SimpleNamespace(require_index=lambda:SimpleNamespace(entry=lambda n:object()),
        _dimensions=lambda e:(16,16))
    for opacity in (.6, 0):
        result = build_overlay_image(session,0,[OverlayKind.REFERENCE_INDEX],False,opacity,
            base=blocks, include_legends=True, screen_annotations=True)
        assert result[1] is not None
        assert result[1].width() == 16
        assert result[5].references.tolist() == [[0,0,16,16,0,-1]]
        assert result[5].nbytes == 48


def test_reference_labels_are_visible_only_when_they_fit_and_budget_allows(qapp):
    annotations = BlockAnnotations(references=np.array([[0,0,16,16,0,-1]]),reference_opacity=1)
    def render(scale,budget):
        image = QImage(128,128,QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setTransform(QTransform.fromScale(scale,scale))
        paint_block_annotations(painter, annotations, QRectF(0,0,16,16), label_budget=budget)
        painter.end()
        return image
    small = render(1,800)
    assert not any(small.pixelColor(x,y).alpha() for x in range(16) for y in range(16))
    visible = render(4,800)
    assert visible.pixelColor(32,32).alpha() > 0
    hidden = render(4,0)
    assert hidden.pixelColor(32,32).alpha() == 0


def test_dot_halves_and_line_styles_render(qapp):
    from video_analyzer.models.blocks import BlockOverlay, OverlayLegend
    def layer(*primitives):
        return BlockOverlay(kind=OverlayKind.SIMPLE_MOTION,frame_decode_order=0,
            opacity=1,legend=OverlayLegend(title_zh='test'),primitives=primitives)
    image = render_overlays([layer(Dot(x=8,y=8,radius=3,rgba=(255,0,0,255),secondary_rgba=(0,0,255,255)))],32,32)
    assert image.pixelColor(6,8).red()>200 and image.pixelColor(10,8).blue()>200
    def occupied(style):
        image = render_overlays([layer(LineSegment(x0=2,y0=16,x1=30,y1=16,
            rgba=(255,255,255,255),style=style))],32,32)
        return sum(image.pixelColor(x,16).alpha()>0 for x in range(2,30))
    assert occupied('solid') > occupied('dash') > occupied('dot')


def test_combined_quantizer_and_reference_numbers_do_not_overlap(qapp):
    from video_analyzer.models.enums import QpGranularity
    blocks = sample()
    info = blocks.blocks[0].model_copy(update={'qp': 23, 'qp_granularity': QpGranularity.BLOCK})
    blocks = BlockInfoSet(frame_decode_order=0, availability=AvailabilityState.AVAILABLE,
                          blocks=(info,))
    session = SimpleNamespace(require_index=lambda:SimpleNamespace(entry=lambda n:object()),
        _dimensions=lambda e:(16,16))
    result = build_overlay_image(session,0,[OverlayKind.QP_HEATMAP,OverlayKind.REFERENCE_INDEX],
        False,.6,base=blocks,include_legends=True,screen_annotations=True)
    assert result[5].qp is None and result[5].references is not None
    assert 'QP 填色保留' in result[2]


def test_widgets_mode_selection_and_workspace_accept_reference_layer(qtbot,fixture_path,monkeypatch,tmp_path):
    from unittest.mock import Mock
    from video_analyzer.gui.main_window import MainWindow
    from video_analyzer.gui.workspace import write_workspace,read_workspace
    window = MainWindow()
    qtbot.addWidget(window)
    window.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: window._displayed_frame==0 and not window.runner.busy,timeout=20000)
    try:
        getter = Mock(return_value=sample())
        window._reset_block_requests()
        window.session._block_cache.clear()
        monkeypatch.setattr(window.session,'blocks',getter)
        window.analysis_control.setCurrentIndex(window.analysis_control.findData('reference_index'))
        qtbot.waitUntil(lambda: not window.runner.busy,timeout=20000)
        assert window.state.overlays == ['reference_index']
        assert window.picture._annotations.annotations.references is not None
        assert window.picture._annotations.annotations.references[0,4] == 0
        getter.assert_called_once()
        path = tmp_path/'reference.vawork'
        write_workspace(path,window.workspace_snapshot())
        assert read_workspace(path)['view']['overlays'] == ['reference_index']
        window.analysis_control.setCurrentIndex(window.analysis_control.findData('simple_motion'))
        qtbot.waitUntil(lambda: not window.runner.busy,timeout=20000)
        getter.assert_called_once()
        assert window.state.overlays == ['simple_motion']
    finally:
        window.close()


def test_long_motion_legend_scrolls_instead_of_compressing_rows(qtbot):
    from video_analyzer.gui.views.analysis_legend import AnalysisLegendPanel
    panel = AnalysisLegendPanel()
    qtbot.addWidget(panel)
    panel.resize(300,100)
    panel.show()
    overlay = build_overlay(OverlayKind.SIMPLE_MOTION,sample())
    entries = [(overlay.kind,overlay.legend,True,'',True,'test source')]
    panel.set_legends(entries,0,'test source')
    qtbot.waitUntil(lambda: panel.verticalScrollBar().maximum()>0)
    assert panel.content.minimumHeight() > panel.viewport().height()
    panel.verticalScrollBar().setValue(panel.verticalScrollBar().maximum())
    panel.set_legends(entries,1,'test source')
    assert panel.verticalScrollBar().value() == 0
