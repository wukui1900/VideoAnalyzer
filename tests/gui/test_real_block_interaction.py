"""Use actual viewport mouse events rather than emitting block_clicked."""
import pytest
pytest.importorskip('PySide6')
from PySide6.QtCore import QPointF, Qt
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.models.enums import OverlayKind


@pytest.mark.parametrize('name', ['basic.mp4', 'vvc_ibc_off.266'])
def test_actual_viewport_click_opens_block_details(qtbot, fixture_path, name):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path(name))
    try:
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        point = window.picture.mapFromScene(QPointF(100, 100))
        assert window.picture.viewport().rect().contains(point)
        qtbot.mouseClick(window.picture.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.waitUntil(lambda: window.blocks_panel.rowCount() > 5, timeout=5000)
        assert window.blocks_dock.isVisible()
        assert window.blocks_panel.item(0, 0).text() == '位置'
        assert window.picture._selected_box.isVisible()
        assert window.picture._ctu_box.isVisible()
        unit = 'CTU' if name.endswith('.266') else '宏块'
        assert window.blocks_panel.item(4, 0).text() == f'块在 {unit} 内的偏移'
        window.picture._update_hover_box(0, 0)
        assert window.picture._selected_box.isVisible() and window.picture._ctu_box.isVisible()
        window._clear_fixed_selection()
        assert not window.picture._selected_box.isVisible() and not window.picture._ctu_box.isVisible()
    finally:
        window.runner.cancel_current()
        window.runner.wait(3000)


def test_missing_block_backend_shows_actionable_reason(qtbot, fixture_path, monkeypatch):
    from video_analyzer.adapters.vtm import blockdata
    def missing(*args):
        raise blockdata.VtmUnavailable('缺少带 ENABLE_TRACING 的 DecoderApp；请配置 VIDEO_ANALYZER_VTM_DECODER')
    monkeypatch.setattr(blockdata, 'find_decoder', missing)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('vvc_ibc_off.266'))
    try:
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert not window.picture._base_item.pixmap().isNull()
        window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert 'DecoderApp' in window.lbl_mode.text()
        pos = window.picture.mapFromScene(QPointF(100, 100))
        qtbot.mouseClick(window.picture.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert window.blocks_dock.isVisible()
        assert window.blocks_panel.rowCount() == 1
        assert 'VIDEO_ANALYZER_VTM_DECODER' in window.blocks_panel.item(0, 1).text()
    finally:
        window.runner.cancel_current()
        window.runner.wait(3000)
