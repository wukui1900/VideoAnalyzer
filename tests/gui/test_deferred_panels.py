from unittest.mock import Mock

from PySide6.QtWidgets import QLabel

from video_analyzer.gui.deferred_panel import DeferredPanel
from video_analyzer.gui.main_window import MainWindow


def test_pending_updates_coalesce_in_last_update_order(qtbot):
    factory=Mock(side_effect=QLabel)
    host=DeferredPanel(factory);qtbot.addWidget(host)
    for i in range(100):
        host.call_latest('status','setText',str(i))
    host.call_latest('context','setText','context')
    host.call_latest('status','setText','current frame')
    factory.assert_not_called()
    widget=host.ensure_created()
    assert widget.text()=='current frame'
    assert host.ensure_created() is widget
    factory.assert_called_once()
    assert not host._pending
    host.call_latest('status','setText','next frame')
    assert widget.text()=='next frame'


def test_close_cancels_scheduled_materialization(qtbot):
    factory=Mock(side_effect=QLabel)
    host=DeferredPanel(factory,build_on_show=True);qtbot.addWidget(host)
    host.show();host.shutdown()
    qtbot.wait(20)
    factory.assert_not_called()
    assert not host._pending


def test_empty_window_close_keeps_unused_panels_unbuilt(qtbot,monkeypatch):
    window=MainWindow();qtbot.addWidget(window)
    monkeypatch.setattr(window,'_save_preferences',lambda:None)
    window.show();qtbot.wait(40)
    assert window._syntax_host.created_widget is None
    assert window._flow_host.created_widget is None
    window.close()
    assert window._syntax_host.created_widget is None
    assert window._flow_host.created_widget is None


def test_restored_stage_dock_builds_once_with_current_context(qtbot,monkeypatch):
    original=MainWindow();qtbot.addWidget(original)
    monkeypatch.setattr(original,'_save_preferences',lambda:None)
    original.show();original.apply_layout_preset('stages')
    qtbot.waitUntil(lambda:original._flow_host.created_widget is not None)
    state=original.saveState();original.close()
    restored=MainWindow();qtbot.addWidget(restored)
    monkeypatch.setattr(restored,'_save_preferences',lambda:None)
    assert restored.restoreState(state)
    restored._flow_update('status','set_status','latest frame status')
    restored.show()
    qtbot.waitUntil(lambda:restored._flow_host.created_widget is not None)
    panel=restored.flow_panel
    assert panel.status.text()=='latest frame status'
    assert panel.prepare_mapping.isHidden()
    assert restored.flow_dock.objectName()=='dock_解码流程'
    panel.set_context('vvc','final')
    with qtbot.waitSignal(panel.stage_requested) as signal:
        panel.buttons['final'].click()
    assert signal.args==['final']
    restored.flow_dock.hide();restored.flow_dock.show();restored.flow_dock.raise_()
    qtbot.wait(20)
    assert restored.flow_panel is panel
