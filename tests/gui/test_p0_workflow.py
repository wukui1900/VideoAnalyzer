from pathlib import Path
import pytest
from PySide6.QtWidgets import QTableView, QToolBar, QDockWidget
from PySide6.QtCore import Qt

from video_analyzer.gui.main_window import MainWindow
from video_analyzer.models.features import FeatureState as S, FeatureStatus


@pytest.fixture
def native(qtbot):
    from video_analyzer.adapters.vtm.blockdata import available
    path = Path(__file__).resolve().parents[2] / 'vendor/vvc-samples/STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not path.is_file() or not available():
        pytest.skip('官方 VVC 素材 / VTM 未准备')
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    w.open_file(path)
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=20000)
    yield w
    w.playback.stop()
    w.close()


def test_actual_b_frame_play_seek_first_last_bookmark_and_loop_follow_display_order(native, qtbot, monkeypatch):
    w = native
    callbacks, requests = [], []
    monkeypatch.setattr(w.playback, '_sleep_then', lambda delay, cb: callbacks.append(cb))
    original = w.goto_frame
    def goto(number):
        requests.append(number)
        original(number)
    monkeypatch.setattr(w, 'goto_frame', goto)
    w.act_display_order.setChecked(True)
    w.playback.play()
    for expected in (3, 2, 4, 1):
        assert callbacks
        callbacks.pop(0)()
        qtbot.waitUntil(lambda: w._displayed_frame == expected and not w.runner.busy, timeout=20000)
    callbacks.pop(0)()  # Display-order end pauses, no extra decoded frame requested.
    assert requests == [3, 2, 4, 1]
    assert not w.playback.state.playing
    assert w.seek.value() == 4 and w.frame_number.value() == 4
    w.act_bookmark.trigger()
    assert w._bookmarks == {1}
    w.seek.setValue(1)
    qtbot.waitUntil(lambda: w._displayed_frame == 3, timeout=10000)
    w.bookmark_menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: w._displayed_frame == 1, timeout=10000)
    w._jump_to(0)
    qtbot.waitUntil(lambda: w._displayed_frame == 0, timeout=10000)
    w._jump_to(4)
    qtbot.waitUntil(lambda: w._displayed_frame == 1 and not w.runner.busy, timeout=10000)
    w.playback.state.loop = True
    w.playback.play()
    callbacks.pop(0)()
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=10000)
    w.playback.pause()
    assert '显示序' in w.lbl_position.text()


def test_canvas_controls_are_live_when_detailed_toolbars_hidden_and_sample_popup_is_synced(native, qtbot):
    w = native
    w.resize(1366, 768)
    w.apply_layout_preset('stages')
    assert w.canvas_controls.isVisible()
    assert not next(t for t in w.findChildren(QToolBar)
                    if t.objectName() == 'display_toolbar').isVisible()
    w.canvas_component.setCurrentText('Y')
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=20000)
    assert w.component_control.currentText() == 'Y' and w.state.component == 'Y'
    w.canvas_opacity.setValue(37)
    assert w.state.overlay_opacity == .37 and w.opacity_control.value() == 37
    w._on_block_clicked(16, 16)
    qtbot.waitUntil(lambda: not w.runner.busy, timeout=20000)
    assert '固定像素 (16, 16)' in w.selection_summary.toolTip()
    w._on_pixel_hovered(100, 100)
    assert '固定像素 (16, 16)' in w.selection_summary.toolTip()
    w.samples_panel.open_large_view()
    dialog = w.samples_panel._large_view
    qtbot.wait(10)
    table = dialog.findChild(QTableView, 'large_sample_table')
    assert table.model() is w.samples_panel.model
    assert table.model().columnCount() == 9 and table.model().rowCount() == 9
    assert not table.horizontalScrollBar().isVisible()
    dialog.close()
    w.goto_frame(1)
    qtbot.waitUntil(lambda: w._displayed_frame == 1 and not w.runner.busy, timeout=20000)
    assert w._selected_pixel is None
    assert '未固定选择' in w.selection_summary.toolTip()


def test_backend_readiness_and_missing_backend_do_not_promise_verified_support(native, qtbot):
    w = native
    assert w.flow_dock.windowTitle() == '阶段导航'
    assert w.flow_dock.objectName() == 'dock_解码流程'
    assert w._stage_status('prediction').state is S.READY
    assert '当前帧' in w._stage_status('prediction').reason and '校验' in w._stage_status('prediction').reason
    w._select_stage('prediction')
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=20000)
    assert w._stage_status('prediction').state is S.VERIFIED
    w._stage_backend = FeatureStatus(S.BACKEND_MISSING, '后端缺失测试')
    w._sync_workbench()
    assert not w.flow_panel.buttons['residual'].isEnabled()
    assert not w.stage_control.model().item(w.stage_control.findData('residual')).isEnabled()
    assert '后端缺失测试' in w.flow_panel.buttons['residual'].toolTip()


def test_expanded_frame_drawer_and_selection_restore(native, qtbot, tmp_path):
    from video_analyzer.gui.workspace import write_workspace
    w = native
    w.resize(1600, 1000)
    w.apply_layout_preset('browse')
    w._set_frame_drawer('expanded')
    qtbot.wait(30)
    assert w.frame_table.table.viewport().height() >= w.frame_table.table.rowHeight(0)*5
    w._on_block_clicked(16, 16)
    qtbot.waitUntil(lambda: not w.runner.busy, timeout=20000)
    w.canvas_component.setCurrentText('U')
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=20000)
    path = tmp_path/'pinned.vawork'
    write_workspace(path, w.workspace_snapshot())
    w.canvas_component.setCurrentText('Y')
    w.load_workspace(path)
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=20000)
    assert w._selected_pixel == (16,16)
    assert w.samples_panel.position == (16,16)
    assert w.canvas_component.currentText() == 'U'
    assert w.component_control.currentText() == 'U'
    w._clear_fixed_selection()
    assert w._selected_pixel is None


def test_small_task_layout_does_not_expand_window_and_focus_restores_it(native, qtbot):
    w = native
    w.apply_layout_preset('stages')
    w.resize(1366, 768)
    qtbot.wait(30)
    assert (w.width(), w.height()) == (1366, 768)
    assert w.frames_dock.isHidden()
    assert w.canvas_component.isVisible() and w.drawer_button.isVisible()
    assert w.drawer_button.geometry().right() <= w.canvas_controls.width()
    before = {dock.objectName(): dock.isHidden() for dock in w.findChildren(QDockWidget)}
    w.act_focus.setChecked(True)
    assert w.canvas_controls.isHidden()
    assert w.frames_dock.isHidden()
    w.act_focus.setChecked(False)
    assert not w.canvas_controls.isHidden()
    assert {dock.objectName(): dock.isHidden() for dock in w.findChildren(QDockWidget)} == before


def test_gop_summary_visibly_labels_estimate():
    from video_analyzer.models.stats import GopSummary, StreamStatistics
    from video_analyzer.gui.views.stats_view import _summary_text
    stats = StreamStatistics(frame_count=3, gop_summary=GopSummary(gop_count=1,
        closed_gop_estimate=True, closed_gop_assessment='estimated',
        closed_gop_basis='display_order_within_idr_intervals'))
    text = _summary_text(stats)
    assert '估计' in text and '未核对参考关系' in text


def test_manual_frame_drawer_close_is_respected_on_resize(native, qtbot):
    w = native
    w.apply_layout_preset('browse')
    w._open_frame_window()
    assert w.frames_dock.isFloating()
    qtbot.wait(20)
    assert w.frame_table.table.viewport().height() >= 5*w.frame_table.table.rowHeight(0)
    w._set_frame_drawer('compact')
    assert not w.frames_dock.isFloating()
    w.frames_dock.close()
    w.resize(1600,1000)
    qtbot.wait(20)
    assert w.frames_dock.isHidden()


def test_full_mapping_action_prepares_light_native_stage(native, qtbot):
    from dataclasses import replace
    w = native
    w.session.index = replace(w.session.index, is_light=True)
    w.apply_layout_preset('stages')
    w._sync_workbench()
    assert w._stage_status('prediction').state is S.NEED_INDEX
    assert w.flow_panel.prepare_mapping.isVisible()
    w.flow_panel.prepare_mapping.click()
    qtbot.waitUntil(lambda: not w.runner.busy and not w.session.index.is_light and w._displayed_frame == 0, timeout=30000)
    assert w._stage_status('prediction').state is S.READY
    assert not w.flow_panel.prepare_mapping.isVisible()


def test_cancel_capture_is_explicit_and_late_results_cannot_replace_current_frame(native, qtbot, monkeypatch):
    import threading
    w = native
    entered = threading.Event()
    exited = threading.Event()
    def slow_stage(number, stage, *, cancel=None):
        entered.set()
        try:
            while not cancel.cancelled:
                exited.wait(.01)
            cancel.raise_if_cancelled()
        finally:
            exited.set()
    monkeypatch.setattr(w.session, 'stage_frame', slow_stage)
    w.apply_layout_preset('stages')
    w._select_stage('prediction')
    qtbot.waitUntil(entered.is_set, timeout=5000)
    assert w.flow_panel.cancel_capture.isVisible()
    w.flow_panel.cancel_capture.click()
    qtbot.waitUntil(lambda: exited.is_set() and not w.runner.busy, timeout=5000)
    assert w._stage_status('prediction').state is S.CANCELLED
    assert w._displayed_frame is None
    assert w.samples_panel.frame is None
    w._select_stage('final')
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=10000)
    assert w.samples_panel.frame.source.value == 'ffmpeg_decode'
