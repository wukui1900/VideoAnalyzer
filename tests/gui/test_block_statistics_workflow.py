import json
from threading import Event
from unittest.mock import Mock
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from video_analyzer.gui.main_window import MainWindow


@pytest.fixture
def window(qtbot,fixture_path):
    window=MainWindow();qtbot.addWidget(window);window.show()
    window.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda:window._displayed_frame==0 and not window.runner.busy,timeout=20000)
    yield window
    window.close()


def test_widgets_shared_blocks_report_and_export(window,qtbot,tmp_path,monkeypatch):
    window.session.blocks(0)
    getter=Mock(wraps=window.session.blocks)
    monkeypatch.setattr(window.session,'blocks',getter)
    window.request_block_statistics()
    qtbot.waitUntil(lambda:window.block_stats_panel.report is not None and not window.runner.busy,timeout=20000)
    report=window.block_stats_panel.report
    assert report['visible_records']>0 and report['coverage_percent']==100
    assert report['identity']['source'].endswith('basic.mp4')
    assert '非块均值' in window.block_stats_panel.summary.text()
    getter.assert_not_called()
    window.block_stats_panel.copy.click()
    assert json.loads(QApplication.clipboard().text())['report_type']=='frame_block_statistics'
    path=tmp_path/'stats.json'
    monkeypatch.setattr('video_analyzer.gui.block_statistics.QFileDialog.getSaveFileName',lambda *args:(str(path),''))
    window.block_stats_panel.export.click()
    qtbot.waitUntil(lambda:not window.runner.busy,timeout=20000)
    assert json.loads(path.read_text())==report
    window.goto_frame(1)
    assert window.block_stats_panel.report is None and not window.block_stats_panel.export.isEnabled()
    qtbot.waitUntil(lambda:window._displayed_frame==1 and not window.runner.busy,timeout=20000)
    assert window.block_stats_panel.report is None  # no implicit whole-stream extraction


@pytest.mark.parametrize('action',['seek','tree','cancel','task_cancel'])
def test_late_statistics_cannot_restore_obsolete_frame(window,qtbot,monkeypatch,action):
    import video_analyzer.gui.block_statistics as module
    original=module.compute_block_statistics
    entered,release=Event(),Event()
    def late(*args,**kwargs):
        entered.set();release.wait(5)
        return original(*args,**{**kwargs,'cancel':None})
    monkeypatch.setattr(module,'compute_block_statistics',late)
    try:
        window.request_block_statistics();qtbot.waitUntil(entered.is_set,timeout=10000)
        if action=='seek':window.goto_frame(1)
        elif action=='tree':window.act_chroma_tree.setChecked(True)
        elif action=='cancel':
            assert window.block_stats_panel.cancel.isEnabled()
            qtbot.mouseClick(window.block_stats_panel.cancel,Qt.MouseButton.LeftButton)
        else:window.runner.cancel_current()
    finally:release.set()
    qtbot.waitUntil(lambda:not window.runner.busy,timeout=20000)
    assert window.block_stats_panel.report is None
    assert not window.block_stats_panel.export.isEnabled()


def test_statistics_resume_automatically_after_full_mapping(window,qtbot):
    from video_analyzer.core.index_builder import build_index
    window.session.index=build_index(window.session.es,light=True)
    assert window.session.index.is_light
    window.request_block_statistics()
    qtbot.waitUntil(lambda:window.block_stats_panel.report is not None and not window.runner.busy,timeout=20000)
    assert not window.session.index.is_light
    assert window.block_stats_panel.report['frame']==0


def test_block_provider_failure_is_not_left_waiting(window,qtbot,monkeypatch):
    window._reset_block_requests();window.session._block_cache.clear()
    monkeypatch.setattr(window.session,'blocks',Mock(side_effect=RuntimeError('inspect failed')))
    window.request_block_statistics()
    qtbot.waitUntil(lambda:not window.runner.busy,timeout=20000)
    assert window.block_stats_panel.report is None
    assert 'inspect failed' in window.block_stats_panel.summary.text()
    assert not window.block_stats_panel.export.isEnabled()


@pytest.mark.parametrize('cancelled',[False,True])
def test_mapping_failure_does_not_automatically_restart_statistics(window,qtbot,monkeypatch,cancelled):
    from video_analyzer.core.index_builder import build_index
    from video_analyzer.adapters.ffmpeg.runner import Cancelled
    window.session.index=build_index(window.session.es,light=True)
    prepare=Mock(side_effect=Cancelled() if cancelled else RuntimeError('mapping failed'))
    monkeypatch.setattr('video_analyzer.core.preparation.prepare_full_analysis',prepare)
    window.request_block_statistics()
    qtbot.waitUntil(lambda:not window.runner.busy,timeout=20000)
    assert prepare.call_count==1
    assert window._pending_block_statistics is None
    assert window.block_stats_panel.report is None
    assert ('已取消' if cancelled else 'mapping failed') in window.block_stats_panel.summary.text()
