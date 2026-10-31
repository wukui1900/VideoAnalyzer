"""VVC must reach the actual Widgets viewport, overlays and detail panel."""
import pytest
pytest.importorskip('PySide6')
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.models.enums import OverlayKind
from video_analyzer.adapters.vtm.blockdata import available


def test_vvc_pixels_and_block_workflow(qtbot, fixture_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.open_file(fixture_path('vvc_ibc_off.266'))
    try:
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert window._displayed_frame == 0, window.lbl_mode.text()
        assert not window.picture._base_item.pixmap().isNull()
        if not available():
            pytest.skip('VTM not installed: pixel workflow passed; block workflow unverified')
        for kind in (OverlayKind.MB_PARTITION, OverlayKind.QP_HEATMAP, OverlayKind.MOTION_VECTOR):
            window.overlay_actions[kind].setChecked(True)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert not window.picture._overlay_item.pixmap().isNull(), window.lbl_mode.text()
        window.picture.block_clicked.emit(10, 10)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        values = {window.blocks_panel.item(i, 0).text(): window.blocks_panel.item(i, 1).text()
                  for i in range(window.blocks_panel.rowCount())}
        assert values['数据来源'] == 'vtm_trace'
        assert values['QP'] != '不可用'
    finally:
        window.runner.cancel_current()
        window.runner.wait(3000)
