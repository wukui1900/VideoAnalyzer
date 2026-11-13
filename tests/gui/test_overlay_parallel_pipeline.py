from threading import Event
from unittest.mock import Mock
import pytest
from video_analyzer.models.enums import OverlayKind


@pytest.mark.parametrize('frontend',['widgets','quick'])
@pytest.mark.parametrize('outcome',['pixels','unavailable','error'])
def test_requested_frame_analysis_overlaps_pixels_and_waits_to_present(qtbot,fixture_path,monkeypatch,frontend,outcome):
    if frontend=='widgets':
        from video_analyzer.gui.main_window import MainWindow
        import video_analyzer.gui.main_window as module
        view=MainWindow();qtbot.addWidget(view)
        view.open_file(fixture_path('basic.mp4'))
        shown=lambda:view._displayed_frame
        image_empty=lambda:view.picture._overlay_item.pixmap().isNull()
        target='_overlay_request_target'
    else:
        from video_analyzer.gui.quick.app import QuickBridge,FrameImages
        import video_analyzer.gui.quick.app as module
        view=QuickBridge(FrameImages());view.open_path(fixture_path('basic.mp4'))
        shown=lambda:view._shown
        image_empty=lambda:view.images.get('overlay').isNull()
        target='_overlay_target'
    release=Event();entered=Event();rendered=Event()
    try:
        qtbot.waitUntil(lambda:shown()==0 and not view.runner.busy,timeout=20000)
        if frontend=='widgets':view.overlay_actions[OverlayKind.QP_HEATMAP].setChecked(True)
        else:view.setLayer('qp_heatmap',True)
        qtbot.waitUntil(lambda:not view.runner.busy,timeout=20000)
        session=view.session;original_frame=session.frame;original_render=module.build_overlay_image
        getter=Mock(wraps=session.blocks);monkeypatch.setattr(session,'blocks',getter)
        def frame(number,**kwargs):
            if number==1:
                entered.set();assert release.wait(5)
                if outcome=='error':raise RuntimeError('pixel failure')
                if outcome=='unavailable':
                    from video_analyzer.models.frame import DecodedFrame
                    return DecodedFrame.failed(1,'pixel failure')
            return original_frame(number,**kwargs)
        def render(*args,**kwargs):
            result=original_render(*args,**kwargs);rendered.set();return result
        builder=Mock(side_effect=render)
        monkeypatch.setattr(session,'frame',frame);monkeypatch.setattr(module,'build_overlay_image',builder)
        (view.goto_frame if frontend=='widgets' else view.seek)(1)
        qtbot.waitUntil(lambda:entered.is_set() and rendered.is_set() and getattr(view,target,None) is None,timeout=10000)
        assert shown() is None and image_empty()
        getter.assert_called_once();builder.assert_called_once()
        release.set()
        qtbot.waitUntil(lambda:not view.runner.busy,timeout=20000)
        assert image_empty()==(outcome!='pixels')
        assert shown()==(1 if outcome=='pixels' else None)
        getter.assert_called_once();builder.assert_called_once()
        if frontend=='widgets' and outcome!='pixels':
            assert not view.progress.isVisibleTo(view)
            assert 'pixel failure' in view.lbl_mode.text()
    finally:
        release.set()
        if frontend=='widgets':view.close()
        else:view.shutdown()


def test_slow_raster_cannot_occupy_block_extraction_queue(qtbot):
    from video_analyzer.gui.workers import TaskRunner,Worker
    runner=TaskRunner(max_threads=1)
    release=Event();raster=Event();blocks=Event()
    def draw(cancel=None):
        raster.set();assert release.wait(5)
    runner.submit(Worker(draw),key='overlay')
    try:
        qtbot.waitUntil(raster.is_set)
        runner.submit(Worker(lambda cancel=None:blocks.set()),key='blocks')
        qtbot.waitUntil(blocks.is_set,timeout=2000)
        assert not release.is_set()
    finally:release.set()
    qtbot.waitUntil(lambda:not runner.busy,timeout=10000)
    assert runner.wait(1000)
