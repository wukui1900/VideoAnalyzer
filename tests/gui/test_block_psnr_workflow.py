import json
from threading import Event
from unittest.mock import Mock
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from video_analyzer.gui.main_window import MainWindow


@pytest.fixture
def loaded(qtbot,fixture_path,tmp_path):
    window=MainWindow()
    qtbot.addWidget(window)
    window.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: window._displayed_frame==0 and not window.runner.busy,timeout=20000)
    path=tmp_path/'reference.yuv'
    with path.open('wb') as stream:
        for n in range(2):
            for i,plane in enumerate(window.session.frame(n).planes):
                plane=plane.copy()
                if n==0 and i==0:plane[6,5] ^= 1
                if n==0 and i==1:plane[2,2] ^= 1
                stream.write(plane.tobytes())
    window.reference_panel.order.setCurrentIndex(1)
    window.configure_reference(path)
    qtbot.waitUntil(lambda: window._reference_samples is not None and not window.runner.busy,timeout=20000)
    yield window
    window.close()


def select(window,qtbot,x=1,y=1):
    window._on_block_clicked(x,y)
    qtbot.waitUntil(lambda: window.blocks_panel.comparison_report is not None and not window.runner.busy,timeout=20000)
    return window.blocks_panel.comparison_report


def test_selected_block_metrics_copy_and_component_difference_navigation(loaded,qtbot):
    report=select(loaded,qtbot)
    assert report['luma_rect']==(0,0,16,16)
    y,u,v=report['planes']
    assert y['mismatches']==u['mismatches']==1 and v['exact']
    assert y['mse']==pytest.approx(1/256) and u['mse']==pytest.approx(1/64)
    assert v['psnr_db'] is None
    panel=loaded.blocks_panel
    panel.comparison_copy.click()
    copied=json.loads(QApplication.clipboard().text())
    assert copied['report_type']=='block_reference_comparison'
    assert '已完成选块参考比较' in loaded.lbl_mode.text()
    assert copied['identity']['source'].endswith('basic.mp4')
    assert copied['reference_context']['reference_frame']==0
    assert copied['planes'][2]['exact'] and copied['planes'][2]['psnr_db'] is None
    loaded.picture.set_region((20,20,4,4))
    panel.comparison_component.setCurrentText('U')
    panel.comparison_jump.click()
    assert loaded._selected_pixel==(4,4)
    assert loaded.samples_panel.component.currentText()=='U'
    assert loaded.picture._difference_marker.isVisible()
    assert loaded.picture._difference_marker.rect().x()==4
    assert loaded.picture.region==(20,20,4,4)
    assert loaded.picture.scale_factor>=8
    select(loaded,qtbot,33,1)
    assert not loaded.picture._difference_marker.isVisible()
    assert all(p['exact'] for p in panel.comparison_report['planes'])
    assert not panel.comparison_jump.isEnabled()


def test_selecting_blocks_does_not_decode_or_reread_reference(loaded,qtbot,monkeypatch):
    loaded.session.blocks(0)  # warm the shared actual block provider
    decoder=Mock(wraps=loaded.session.frame)
    reader=Mock(side_effect=AssertionError('block selection reread the reference'))
    monkeypatch.setattr(loaded.session,'frame',decoder)
    monkeypatch.setattr('video_analyzer.core.reference.read_reference_frame',reader)
    select(loaded,qtbot)
    select(loaded,qtbot,33,1)
    decoder.assert_not_called()
    reader.assert_not_called()


def test_reference_change_close_and_unsupported_tree_clear_old_metrics(loaded,qtbot,tmp_path):
    select(loaded,qtbot)
    loaded.state.show_chroma_tree=True
    loaded._refresh_block_comparison()
    assert loaded.blocks_panel.comparison_report is None
    assert '色度树' in loaded.blocks_panel.comparison_status.text()
    loaded.state.show_chroma_tree=False
    loaded._refresh_block_comparison()
    qtbot.waitUntil(lambda: loaded.blocks_panel.comparison_report is not None)
    loaded.configure_reference(tmp_path/'missing.yuv')
    assert loaded.blocks_panel.comparison_report is None
    qtbot.waitUntil(lambda: not loaded.runner.busy)
    assert '不可用' in loaded.blocks_panel.comparison_status.text()
    assert not loaded.blocks_panel.comparison_copy.isEnabled()
    loaded.close_reference()
    assert loaded.blocks_panel.comparison_report is None
    assert not loaded.blocks_panel.comparison_jump.isEnabled()


@pytest.mark.parametrize('action',['close','seek','clear'])
def test_late_comparison_cannot_restore_obsolete_selection(loaded,qtbot,monkeypatch,action):
    import video_analyzer.core.block_comparison as module
    original=module.compare_block
    entered,release=Event(),Event()
    def late(*args,**kwargs):
        entered.set()
        release.wait(5)
        return original(*args,**{**kwargs,'cancel':None})
    monkeypatch.setattr(module,'compare_block',late)
    try:
        loaded._on_block_clicked(1,1)
        qtbot.waitUntil(entered.is_set,timeout=10000)
        if action=='close':loaded.close_reference()
        elif action=='seek':loaded.goto_frame(1)
        else:loaded._clear_fixed_selection()
        assert loaded.blocks_panel.comparison_report is None
    finally:release.set()
    qtbot.waitUntil(lambda: not loaded.runner.busy,timeout=20000)
    assert loaded.blocks_panel.comparison_report is None
    assert not loaded.blocks_panel.comparison_copy.isEnabled()
    assert not loaded.picture._difference_marker.isVisible()
