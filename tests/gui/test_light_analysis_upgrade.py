import pytest
pytest.importorskip('PySide6')
from PySide6.QtCore import QPointF, Qt
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.gui.quick.app import create_engine
from video_analyzer.models.enums import OverlayKind


def test_widget_click_upgrades_light_index_and_shows_details(qtbot, fixture_path, monkeypatch):
    from video_analyzer.core import index_builder
    monkeypatch.setattr(index_builder, 'LIGHT_MODE_FRAME_THRESHOLD', 1)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('basic.mp4'))
    try:
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert window.session.index.is_light
        point = window.picture.mapFromScene(QPointF(100, 100))
        qtbot.mouseClick(window.picture.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert not window.session.index.is_light
        assert window._displayed_frame == window.state.current_frame
        assert window.blocks_panel.rowCount() > 5
    finally:
        window.runner.cancel_current()
        window.runner.wait(3000)


def test_quick_layer_intent_upgrades_light_index(qapp, qtbot, fixture_path, monkeypatch):
    from video_analyzer.core import index_builder
    monkeypatch.setattr(index_builder, 'LIGHT_MODE_FRAME_THRESHOLD', 1)
    engine, bridge = create_engine()
    try:
        bridge.open_path(fixture_path('basic.mp4'))
        qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
        assert bridge.session.index.is_light
        bridge.setLayer('mb_partition', True)
        qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
        assert not bridge.session.index.is_light
        assert not bridge.images.images['overlay'].isNull()
        bridge.selectBlock(100, 100)
        qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
        assert '来源' in bridge.detail
    finally:
        bridge.shutdown()
        for root in engine.rootObjects():
            root.close()
        engine.deleteLater()
        qapp.processEvents()
