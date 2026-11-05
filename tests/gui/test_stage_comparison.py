"""Real native samples, synchronized viewports and owned comparison requests."""
import json
import os
from pathlib import Path
import threading

import numpy as np
import pytest
from PySide6.QtCore import QPointF,Qt
from PySide6.QtWidgets import QApplication

from video_analyzer.gui.main_window import MainWindow
from video_analyzer.models.features import FeatureState as S,FeatureStatus


@pytest.fixture
def native(qtbot):
    from video_analyzer.adapters.vtm.blockdata import available
    root=Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES',Path(__file__).resolve().parents[2]/'vendor/vvc-samples'))
    path=root/'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not path.is_file() or not available():
        pytest.skip('官方 VVC 素材 / VTM 未准备')
    w=MainWindow()
    qtbot.addWidget(w)
    w.resize(1600,1000)
    w.show()
    w.open_file(path)
    wait(qtbot,w)
    yield w
    w.close()


def wait(qtbot,w,*,comparison=False):
    qtbot.waitUntil(lambda:not w.runner.busy and w._displayed_frame==w.state.current_frame and
        (not comparison or (w._comparison_dialog is not None and w._comparison_dialog.rendered)),timeout=30000)


def test_real_reconstruction_component_samples_copy_and_mode_changes_reuse_one_capture(native,qtbot):
    w=native
    w._on_block_clicked(16,16)
    wait(qtbot,w)
    w.flow_panel.compare.click()
    wait(qtbot,w,comparison=True)
    d=w._comparison_dialog
    assert d.snapshot.has_signals
    row=d.snapshot.sample('Y',16,16)
    assert row['matched'] and '样本一致' in d.formula.text()
    assert str(row['stages']['residual']) in d.formula.text()
    assert w.session._stage_metrics['captures']==1
    for component in ('U','V','Y'):
        d.component.setCurrentText(component)
        d.gain.setCurrentIndex(3)
        wait(qtbot,w,comparison=True)
        assert w.samples_panel.component.currentText()==component
        for view,model in zip(d.views,d.models):
            assert view._frame_size==tuple(reversed(d.snapshot.plane('reconstruction',component).shape))
            assert model.plane is view._sample_frame.planes[0]
    d.mode.setCurrentIndex(1)
    d.pair.setCurrentIndex(2)
    wait(qtbot,w,comparison=True)
    assert d.views[2]._sample_frame.sample_domain=='stage_difference'
    assert d.views[2]._sample_frame.source.value=='derived'
    assert '阶段差分' in d.formula.text() and '滤波原因' in d.domain_note.text()
    d.copy_button.click()
    report=json.loads(QApplication.clipboard().text())
    a,b=d.pair.currentData()
    assert report['stage_difference']==report['stages'][b]-report['stages'][a]
    assert report['component_position']==[16,16] and report['poc']==0
    assert report['report_type']=='native_stage_sample'
    assert w.session._stage_metrics['captures']==1


def test_zoom_pan_gain_and_roi_are_synchronized_without_losing_raw_samples(native,qtbot):
    w=native
    w._open_stage_comparison()
    wait(qtbot,w,comparison=True)
    d=w._comparison_dialog
    source=d.views[1]
    source.set_scale(4)
    source.centerOn(100,80)
    qtbot.wait(20)
    center=source.mapToScene(source.viewport().rect().center())
    for view in d.views:
        assert view.scale_factor==4
        actual=view.mapToScene(view.viewport().rect().center())
        assert abs(actual.x()-center.x())<1 and abs(actual.y()-center.y())<1
    raw=d.views[1]._sample_frame.planes[0].copy()
    d.gain.setCurrentIndex(3)
    wait(qtbot,w,comparison=True)
    assert d.views[0].scale_factor==4
    actual=d.views[0].mapToScene(d.views[0].viewport().rect().center())
    assert abs(actual.x()-center.x())<1 and abs(actual.y()-center.y())<1
    assert np.array_equal(raw,d.views[1]._sample_frame.planes[0])
    d.mode.setCurrentIndex(1)
    d.pair.setCurrentIndex(1)
    wait(qtbot,w,comparison=True)
    d.views[0].region_selected.emit((3,5,11,7))
    wait(qtbot,w,comparison=True)
    assert w.picture.region==(3,5,11,7)
    assert all(view.region==(3,5,11,7) for view in d.views)
    assert d.statistics['count']==77 and '选区' in d.delta_summary.text()
    w._clear_region()
    wait(qtbot,w,comparison=True)
    assert all(view.region is None for view in d.views)
    assert d.statistics['count']==416*240


def test_clicking_chroma_picture_and_table_updates_main_pin_and_all_three_tables(native,qtbot):
    w=native
    w._open_stage_comparison()
    wait(qtbot,w,comparison=True)
    d=w._comparison_dialog
    d.component.setCurrentText('U')
    wait(qtbot,w,comparison=True)
    view=d.views[0]
    point=view.mapFromScene(QPointF(10.5,11.5))
    qtbot.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,pos=point)
    wait(qtbot,w,comparison=True)
    assert w._selected_pixel==(20,22)
    assert d.position==(20,22) and '分量坐标 (10, 11)' in d.formula.text()
    assert all(v.pin==(10,11) for v in d.views)
    model=d.models[1]
    index=model.index(2,3)
    expected=(model.origin[0]+3,model.origin[1]+2)
    rect=d.tables[1].visualRect(index)
    qtbot.mouseClick(d.tables[1].viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
    wait(qtbot,w,comparison=True)
    assert w._selected_pixel==d.snapshot.luma_point('U',*expected)
    assert all(v.pin==expected for v in d.views)
    w._clear_fixed_selection()
    assert d.position is None and not d.copy_button.isEnabled()


def test_frame_change_clears_old_values_before_native_work_and_follows_b_frame_identity(native,qtbot):
    w=native
    w._on_block_clicked(16,16)
    wait(qtbot,w)
    w._open_stage_comparison()
    wait(qtbot,w,comparison=True)
    d=w._comparison_dialog
    w.goto_frame(3)
    assert d.snapshot is None and not d.rendered and not d.copy_button.isEnabled()
    assert all(m.rowCount()==0 for m in d.models)
    assert all(v._base_item.pixmap().isNull() for v in d.views)
    wait(qtbot,w,comparison=True)
    assert d.snapshot.decode_order==3 and d.snapshot.poc==1 and d.snapshot.display_order==1
    assert 'D3 / S1 / POC 1' in d.header.text()
    assert d.position is None


def test_cancelled_late_snapshot_cannot_repopulate_dialog_and_retry_is_explicit(native,qtbot,monkeypatch):
    w=native
    snapshot=w.session.stage_snapshot(0)
    entered,release=threading.Event(),threading.Event()
    def slow_snapshot(*a,**kw):
        entered.set()
        assert release.wait(10)
        return snapshot
    monkeypatch.setattr(w.session,'stage_snapshot',slow_snapshot)
    try:
        w._open_stage_comparison()
        qtbot.waitUntil(entered.is_set,timeout=5000)
        d=w._comparison_dialog
        assert d.cancel.isVisible()
        d.cancel.click()
        assert '已取消' in d.status.text()
        release.set()
        wait(qtbot,w)
        assert not d.rendered and d.snapshot is None and not d.copy_button.isEnabled()
        w.goto_frame(0)
        wait(qtbot,w)
        assert not d.rendered
        d.retry.click()
        wait(qtbot,w,comparison=True)
        assert d.snapshot.decode_order==0
    finally:
        release.set()


def test_loop_only_capture_remains_usable_when_prediction_combination_is_unavailable(native,qtbot,monkeypatch):
    w=native
    original=w.session.stage_snapshot
    def limited(number,*,signals=True,cancel=None):
        if signals:
            raise ValueError('测试工具组合：预测覆盖不完整')
        return original(number,signals=False,cancel=cancel)
    monkeypatch.setattr(w.session,'stage_snapshot',limited)
    w._open_stage_comparison()
    wait(qtbot,w)
    d=w._comparison_dialog
    assert not d.rendered and '预测覆盖不完整' in d.status.text()
    d.mode.setCurrentIndex(1)
    wait(qtbot,w,comparison=True)
    assert not d.snapshot.has_signals
    assert d.views[2]._sample_frame.sample_domain=='stage_difference'
    assert '跨逆 LMCS' in d.domain_note.text()
    d.mode.setCurrentIndex(0)
    wait(qtbot,w)
    assert not d.rendered and d.snapshot is None and '预测覆盖不完整' in d.status.text()
    assert w.samples_panel.frame.source.value=='ffmpeg_decode'


def test_closing_comparison_releases_views_and_reopening_reuses_session_cache(native,qtbot):
    w=native
    w._open_stage_comparison()
    wait(qtbot,w,comparison=True)
    old=w._comparison_dialog
    old.close()
    assert w._comparison_dialog is None and old.snapshot is None
    assert all(model.plane is None for model in old.models)
    w._open_stage_comparison()
    wait(qtbot,w,comparison=True)
    assert w._comparison_dialog is not old
    assert w.session._stage_metrics['captures']==1


def test_missing_backend_is_explained_before_comparison_and_does_not_request_samples(native,qtbot,monkeypatch):
    w=native
    original=w.session.stage_snapshot
    w._stage_backend=FeatureStatus(S.BACKEND_MISSING,'缺少测试阶段后端')
    w._sync_workbench()
    assert not w.flow_panel.compare.isEnabled() and not w.act_stage_comparison.isEnabled()
    monkeypatch.setattr(w.session,'stage_snapshot',lambda *a,**kw:pytest.fail('unavailable stage must not be requested'))
    w._open_stage_comparison()
    assert not w._comparison_dialog.rendered
    assert '缺少测试阶段后端' in w._comparison_dialog.status.text()
    monkeypatch.setattr(w.session,'stage_snapshot',original)
    w._retry_stage_probe()
    wait(qtbot,w,comparison=True)
    assert w._comparison_dialog.snapshot.decode_order==0


def test_late_snapshot_cannot_overwrite_a_new_frame_or_new_source(native,qtbot,monkeypatch):
    w=native
    previous=w.session.stage_snapshot(0)
    original=w.session.stage_snapshot
    entered,release=threading.Event(),threading.Event()
    recorded=[]
    submit=w.runner.submit
    def record(worker,**kwargs):
        if kwargs.get('key')=='stage_comparison':
            recorded.append(worker)
        submit(worker,**kwargs)
    monkeypatch.setattr(w.runner,'submit',record)
    def slow(number,**kwargs):
        if number==0:
            entered.set()
            assert release.wait(30)
            return previous
        return original(number,**kwargs)
    monkeypatch.setattr(w.session,'stage_snapshot',slow)
    try:
        w._open_stage_comparison()
        qtbot.waitUntil(entered.is_set,timeout=5000)
        old=recorded[0]
        d=w._comparison_dialog
        w.goto_frame(3)
        qtbot.waitUntil(lambda:d.rendered and d.snapshot.decode_order==3,timeout=20000)
        current=d.snapshot
        old.signals.finished.emit(previous)
        assert d.snapshot is current and d.snapshot.decode_order==3
        source=w.session.source.path.parent.parent/'8b420_A_Bytedance_2/8b420_A_Bytedance_2.bit'
        assert source.is_file()
        w.open_file(source)
        qtbot.waitUntil(lambda:d.rendered and d.snapshot.bit_depth==8,timeout=20000)
        current=d.snapshot
        old.signals.finished.emit(previous)
        assert d.snapshot is current and d.snapshot.bit_depth==8
        assert '8b420_A_Bytedance_2' in d.header.text()
    finally:
        release.set()
    wait(qtbot,w,comparison=True)


def test_dialog_controls_fit_small_logical_window_and_component_follows_canvas(native,qtbot):
    w=native
    w.resize(1366,768)
    w._open_stage_comparison()
    wait(qtbot,w,comparison=True)
    d=w._comparison_dialog
    d.resize(1180,700)
    qtbot.wait(20)
    assert d.width()==1180 and d.height()==700
    assert d.copy_button.geometry().bottom()<d.height()
    assert d.gain.isVisible() and d.views[2].viewport().width()>100
    assert all(model.rowCount()==5 and model.columnCount()==5 for model in d.models)
    assert all(table.viewport().height()>=5*table.rowHeight(0) for table in d.tables)
    w.canvas_component.setCurrentText('V')
    wait(qtbot,w,comparison=True)
    assert w.samples_panel.component.currentText()=='V' and d.component.currentText()=='V'
    w._on_block_clicked(400,220)
    wait(qtbot,w,comparison=True)
    d.component.setCurrentText('Y')
    wait(qtbot,w,comparison=True)
    assert all(view.pin==(400,220) for view in d.views)


def test_playback_suspends_comparison_capture_and_pause_reuses_current_snapshot(native,qtbot,monkeypatch):
    w=native
    callbacks=[]
    monkeypatch.setattr(w.playback,'_sleep_then',lambda delay,callback:callbacks.append(callback))
    w._open_stage_comparison()
    wait(qtbot,w,comparison=True)
    d=w._comparison_dialog
    w.playback.play()
    assert not d.rendered and d.snapshot is None and '播放中暂停' in d.status.text()
    d.component.setCurrentText('U')
    assert w._comparison_loading_key is None
    assert w.session._stage_metrics['captures']==1
    w.playback.pause()
    wait(qtbot,w,comparison=True)
    assert d.component.currentText()=='U' and d.snapshot.decode_order==0
    assert w.session._stage_metrics['captures']==1
