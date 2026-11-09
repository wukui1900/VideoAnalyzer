import pytest
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtWidgets import QDockWidget, QToolBar

from video_analyzer.gui.main_window import MainWindow
from video_analyzer.gui.workspace import read_workspace, write_workspace
from video_analyzer.models.enums import OverlayKind


@pytest.fixture
def window(qtbot, fixture_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: window._displayed_frame == 0 and not window.runner.busy, timeout=20000)
    yield window
    window.close()


def wait_frame(window, qtbot, number):
    qtbot.waitUntil(lambda: window._displayed_frame == number and not window.runner.busy, timeout=20000)


def test_workspace_restores_frame_bookmarks_display_and_region(window, qtbot, tmp_path):
    window.goto_frame(5)
    wait_frame(window, qtbot, 5)
    window.act_bookmark.trigger()
    window.component_control.setCurrentText('U')
    wait_frame(window, qtbot, 5)
    window.picture.set_scale(4)
    window.annotation_actions[200].trigger()
    window.picture.centerOn(100, 70)
    window.picture.set_region((3, 5, 21, 17))
    window.inspection_actions['show_grid'].setChecked(True)
    snapshot = window.workspace_snapshot()
    path = tmp_path / 'analysis.vawork'
    write_workspace(path, snapshot)
    window.component_control.setCurrentText('Y')
    window.goto_frame(1)
    wait_frame(window, qtbot, 1)
    window.load_workspace(path)
    wait_frame(window, qtbot, 5)
    assert window._bookmarks == {5}
    assert window.state.component == 'U'
    assert window.component_control.currentText() == 'U'
    assert window.picture.scale_factor == 4
    assert window.state.label_budget == 200
    assert window.picture._annotations.label_budget == 200
    assert window.annotation_actions[200].isChecked()
    assert window.picture.region == (3, 5, 21, 17)
    assert window.picture.show_grid
    assert window.region_copy.isEnabled()
    assert '帧 5' in window.region_summary.text()
    assert window.state.stage == 'final'


def test_invalid_workspace_keeps_current_session(window, tmp_path):
    session = window.session
    data = window.workspace_snapshot()
    data['source']['size'] += 1
    path = tmp_path / 'stale.vawork'
    write_workspace(path, data)
    with pytest.raises(ValueError, match='源文件已改变'):
        window.load_workspace(path)
    assert window.session is session
    data = window.workspace_snapshot()
    data['view']['scale'] = float('nan')
    write_workspace(path, data)
    with pytest.raises(ValueError):
        read_workspace(path)
    assert window.session is session


def test_legacy_workspace_defaults_label_density_and_rejects_invalid_budgets(window):
    from video_analyzer.gui.workspace import validate_workspace
    snapshot = window.workspace_snapshot()
    snapshot['view'].pop('label_budget')
    assert validate_workspace(snapshot)['view']['label_budget'] == 800
    for value in (True, -1, 999999, '800'):
        snapshot['view']['label_budget'] = value
        with pytest.raises(ValueError, match='视图参数'):
            validate_workspace(snapshot)


def test_annotation_controls_and_selected_block_zoom_do_not_reextract(window, qtbot, monkeypatch):
    from unittest.mock import Mock
    window.overlay_actions[OverlayKind.QP_HEATMAP].setChecked(True)
    qtbot.waitUntil(lambda: not window.runner.busy, timeout=20000)
    window._on_block_clicked(100, 100)
    qtbot.waitUntil(lambda: not window.runner.busy, timeout=20000)
    original = window.picture._annotations.annotations
    pixels, blocks = Mock(), Mock()
    monkeypatch.setattr(window.session, 'frame', pixels)
    monkeypatch.setattr(window.session, 'blocks', blocks)
    window.annotation_actions[0].trigger()
    assert window.picture._annotations.label_budget == 0
    window.annotation_actions[1600].trigger()
    assert window.picture._annotations.label_budget == 1600
    assert window.picture._annotations.annotations is original
    old_scale = window.picture.scale_factor
    window._zoom_selected_block()
    assert window.picture.scale_factor > old_scale
    pixels.assert_not_called()
    blocks.assert_not_called()


def test_focus_restores_exact_panel_visibility(window, qtbot):
    window.hex_dock.hide()
    widgets = window.findChildren(QDockWidget) + window.findChildren(QToolBar)
    before = {widget.objectName(): widget.isHidden() for widget in widgets}
    window.act_focus.setChecked(True)
    assert window.isFullScreen()
    assert all(widget.isHidden() for widget in widgets)
    qtbot.keyClick(window, Qt.Key.Key_Escape)
    assert not window.act_focus.isChecked()
    assert not window.isFullScreen()
    assert {widget.objectName(): widget.isHidden() for widget in widgets} == before


def test_analysis_presets_and_stage_failure_recover(window, qtbot):
    window.analysis_control.setCurrentIndex(window.analysis_control.findData(OverlayKind.QP_HEATMAP.value))
    qtbot.waitUntil(lambda: not window.runner.busy, timeout=20000)
    assert window.overlay_actions[OverlayKind.QP_HEATMAP].isChecked()
    assert sum(action.isChecked() for action in window.overlay_actions.values()) == 1
    window.analysis_control.setCurrentIndex(window.analysis_control.findData('picture'))
    assert not any(action.isChecked() for action in window.overlay_actions.values())
    assert not window.stage_control.model().item(window.stage_control.findData('residual')).isEnabled()
    # Programmatic requests are also safe, even if an unsupported stage bypasses the disabled UI.
    window.state.stage = 'residual'
    window.goto_frame(1)
    qtbot.waitUntil(lambda: not window.runner.busy, timeout=20000)
    assert window._displayed_frame is None
    assert window.samples_panel.frame is None
    assert window.picture._base_item.pixmap().isNull()
    window.state.stage = 'final'
    window.goto_frame(1)
    wait_frame(window, qtbot, 1)


def test_preferences_are_opt_in_and_restore_recent_files(window, qtbot, tmp_path):
    assert window._preferences is None
    ini = str(tmp_path / 'preferences.ini')
    settings = QSettings(ini, QSettings.Format.IniFormat)
    window.restore_preferences(settings)
    window._remember_source(window.session.source.path)
    window._save_preferences()
    other = MainWindow()
    qtbot.addWidget(other)
    other.restore_preferences(QSettings(ini, QSettings.Format.IniFormat))
    assert other._recent_paths == window._recent_paths
    other.close()


def test_shift_drag_selects_source_pixels_and_measures_current_frame(window, qtbot):
    window.picture.zoom_actual()
    window.picture.centerOn(100, 100)
    a = window.picture.mapFromScene(QPointF(30, 30))
    b = window.picture.mapFromScene(QPointF(50, 60))
    qtbot.mousePress(window.picture.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=a)
    qtbot.mouseMove(window.picture.viewport(), b)
    qtbot.mouseRelease(window.picture.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=b)
    qtbot.waitUntil(lambda: window.region_copy.isEnabled(), timeout=5000)
    assert window.picture.region == (30, 30, 21, 31)
    assert '651 样本' in window.region_values.text()


def test_quantizer_workspace_roundtrip_and_invalid_config(window, qtbot, tmp_path, monkeypatch):
    from video_analyzer.models.quantizer import QuantizerStyle
    from video_analyzer.gui.workspace import validate_workspace
    style = QuantizerStyle('custom', True, -12, 63, (10, 20, 30), (200, 240, 255))
    monkeypatch.setattr('video_analyzer.gui.views.quantizer_editor.edit_quantizer_style', lambda *args: style)
    window._edit_quantizer_style()
    assert window.state.quantizer_style == style.to_dict()
    snapshot = window.workspace_snapshot()
    path = tmp_path / 'palette.vawork'
    write_workspace(path, snapshot)
    assert read_workspace(path)['view']['quantizer_style']['minimum'] == -12
    window.load_workspace(path)
    wait_frame(window, qtbot, 0)
    assert QuantizerStyle.from_dict(window.state.quantizer_style) == style
    snapshot['view']['quantizer_style']['minimum'] = 255
    with pytest.raises(ValueError):
        validate_workspace(snapshot)


def test_widgets_palette_edit_uses_existing_blocks_and_keeps_range(window, qtbot, monkeypatch):
    from unittest.mock import Mock
    from video_analyzer.models.quantizer import QuantizerStyle
    window.overlay_actions[OverlayKind.QP_HEATMAP].setChecked(True)
    wait_frame(window, qtbot, 0)
    getter = Mock(wraps=window.session.blocks)
    monkeypatch.setattr(window.session, 'blocks', getter)
    style = QuantizerStyle('custom', True, -12, 63, (10, 20, 30), (200, 240, 255))
    monkeypatch.setattr('video_analyzer.gui.views.quantizer_editor.edit_quantizer_style', lambda *args: style)
    window._edit_quantizer_style()
    wait_frame(window, qtbot, 0)
    getter.assert_not_called()
    assert window.legend_panel.quantizer_range == (-12, 63)
    window.goto_frame(1)
    wait_frame(window, qtbot, 1)
    assert window.legend_panel.quantizer_range == (-12, 63)
    assert QuantizerStyle.from_dict(window.state.quantizer_style) == style
