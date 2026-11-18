"""HEVC analysis in the default GUI must show real CB/QP data on mouse click."""
import pytest
pytest.importorskip('PySide6')
from PySide6.QtCore import QPointF, Qt
from video_analyzer.adapters.libde265 import bindings
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.models.enums import OverlayKind


@pytest.mark.skipif(not bindings.available(), reason='libde265 internal backend required')
def test_hevc_overlay_and_details_on_actual_click(qtbot, fixture_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('hevc_basic.mp4'))
    try:
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        window.goto_frame(1)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        for kind in (OverlayKind.MB_PARTITION, OverlayKind.QP_HEATMAP, OverlayKind.MOTION_VECTOR):
            window.overlay_actions[kind].setChecked(True)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert not window.picture._overlay_item.pixmap().isNull(), window.lbl_mode.text()
        point = window.picture.mapFromScene(QPointF(100, 100))
        qtbot.mouseClick(window.picture.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        rows = {window.blocks_panel.item(i, 0).text(): window.blocks_panel.item(i, 1).text()
                for i in range(window.blocks_panel.rowCount())}
        assert 'libde265' in rows['数据来源']
        assert rows['QP'] != '不可用'
        assert window.blocks_dock.isVisible()
    finally:
        window.runner.cancel_current()
        window.runner.wait(3000)


def test_missing_hevc_backend_shows_specific_install_reason(qtbot, fixture_path, monkeypatch):
    def missing(*args, **kwargs):
        raise bindings.Libde265Error('缺少 libde265 internal；请运行 python scripts/build_libde265.py')
    monkeypatch.setattr(bindings, 'load', missing)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('hevc_basic.mp4'))
    try:
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert 'libde265' in window.lbl_mode.text()
        point = window.picture.mapFromScene(QPointF(100, 100))
        qtbot.mouseClick(window.picture.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert 'build_libde265.py' in window.blocks_panel.item(0, 1).text()
    finally:
        window.runner.cancel_current()
        window.runner.wait(3000)


@pytest.mark.skipif(not bindings.available(), reason='libde265 internal backend required')
def test_native_dpb_and_transform_units_for_reordered_frame(qtbot, fixture_path):
    lib = bindings.load()
    if not getattr(lib, 'has_dpb_export', False):
        pytest.skip('libde265 is built without the optional DPB export')
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('hevc_basic.mp4'))
    try:
        qtbot.waitUntil(lambda: window._displayed_frame == 0 and not window.runner.busy, timeout=30000)
        window.goto_frame(1)
        qtbot.waitUntil(lambda: window._displayed_frame == 1 and not window.runner.busy, timeout=30000)
        window._on_block_clicked(100, 100)
        qtbot.waitUntil(lambda: window.blocks_panel.block is not None and not window.runner.busy, timeout=30000)
        blocks = window._visible_blocks
        current = [row for row in blocks.dpb if row.current]
        assert len(current) == 1 and current[0].decoded and current[0].intact
        assert current[0].poc == window.session.index.entry(1).poc
        assert any(row.reference == 'short-term' and not row.current for row in blocks.dpb)
        assert any(window.blocks_panel.item(i, 0).text().startswith('TU[')
                   for i in range(window.blocks_panel.rowCount()))
        window._show_reference_inventory()
        from PySide6.QtWidgets import QTableWidget
        table = window._dpb_dialog.findChild(QTableWidget)
        qtbot.waitUntil(lambda: table.rowCount() == len(blocks.dpb), timeout=5000)
        window._dpb_dialog.close()
    finally:
        window.close()
