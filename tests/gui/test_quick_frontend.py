"""Quick engine and actual analysis round-trip; software backend in headless CI.

This validates functionality, not Windows GPU frame time.
"""
import pytest
pytest.importorskip('PySide6')
from video_analyzer.gui.quick.app import create_engine


@pytest.fixture
def quick(qapp):
    engine, bridge = create_engine()
    assert engine.rootObjects(), 'QML root did not load'
    yield engine, bridge
    bridge.shutdown()
    for root in engine.rootObjects():
        root.close()
    engine.deleteLater()
    qapp.processEvents()


@pytest.mark.parametrize('name', ['basic.mp4', 'vvc_ibc_off.266'])
def test_quick_opens_pixels_composes_layers_and_selects_block(quick, qtbot, fixture_path, name):
    engine, bridge = quick
    bridge.open_path(fixture_path(name))
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert bridge._shown == 0, bridge.status
    assert bridge.videoWidth > 0
    assert not bridge.images.images['base'].isNull()
    bridge.setLayer('mb_partition', True)
    bridge.setLayer('qp_heatmap', True)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert not bridge.images.images['overlay'].isNull(), bridge.status
    bridge.selectBlock(10, 10)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert len(bridge.selected) == 4
    assert '来源' in bridge.detail
    base_version = bridge._base_version
    bridge.setOpacity(0.3)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert bridge._base_version == base_version, 'Changing layers must not re-decode pixels'


def test_quick_actual_clicks_show_preview_and_zoom_selection(quick, qtbot, fixture_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest
    from video_analyzer.gui.quick.annotations import AnnotationCanvas
    engine, bridge = quick
    root = engine.rootObjects()[0]
    bridge.open_path(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    def find_item(name):
        # Repeater delegates belong to the visual tree, not necessarily the
        # QObject parent tree traversed by findChild.
        pending = [root.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        raise AssertionError(f'Missing Quick control: {name}')
    def click(item):
        point = item.mapToScene(QPointF(item.width()/2, item.height()/2)).toPoint()
        QTest.mouseClick(root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    for name in ('mb_partition', 'qp_heatmap'):
        control = find_item('layer_'+name)
        click(control)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert bridge.annotations.paths and bridge.annotations.qp is not None
    canvas = root.findChild(QQuickItem, 'videoCanvas')
    point = canvas.mapToScene(QPointF(100, 100)).toPoint()
    QTest.mouseClick(root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert bridge.detailSource
    annotations = root.findChild(AnnotationCanvas, 'blockAnnotations')
    assert annotations.width() >= root.width()*.5
    assert root.findChild(QQuickItem, 'blockPreview').isVisible()
    base_version = bridge._base_version
    click(root.findChild(QQuickItem, 'zoomSelectedBlock'))
    assert root.property('zoom') > 1
    assert bridge._base_version == base_version
    selected = bridge.selected
    point = canvas.mapToScene(QPointF(selected[0]+selected[2]/2, selected[1]+selected[3]/2)*root.property('zoom'))
    visible = annotations.mapFromScene(point)
    assert 0 <= visible.x() < annotations.width()
    assert 0 <= visible.y() < annotations.height()


def test_quick_color_dialog_lock_and_reset_follow_accepted_configuration(quick, qtbot, fixture_path):
    from PySide6.QtCore import QObject, QMetaObject, QPointF, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest
    engine, bridge = quick
    root = engine.rootObjects()[0]
    bridge.open_path(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    bridge.setLayer('qp_heatmap', True)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    edit = root.findChild(QQuickItem, 'editQuantizer')
    point = edit.mapToScene(QPointF(edit.width()/2, edit.height()/2)).toPoint()
    QTest.mouseClick(root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    qtbot.waitUntil(lambda: root.findChild(QObject, 'quantizerSettings').property('visible'))
    dialog = root.findChild(QObject, 'qpColorDialog')
    low = root.findChild(QQuickItem, 'qpLowColor')
    point = low.mapToScene(QPointF(low.width()/2, low.height()/2)).toPoint()
    QTest.mouseClick(root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    qtbot.waitUntil(lambda: dialog.property('visible'))
    assert dialog.property('endpoint') == 'low'
    dialog.setProperty('selectedColor', QColor('#22aacc'))
    assert QMetaObject.invokeMethod(dialog, 'accepted', Qt.ConnectionType.DirectConnection)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    QMetaObject.invokeMethod(dialog, 'close', Qt.ConnectionType.DirectConnection)
    assert bridge.quantizerConfig['lowColor'] == '#22aacc'
    assert root.findChild(QObject, 'qpPreset').property('currentIndex') == 2
    assert '自定义' in bridge.quantizerSummary
    lock = root.findChild(QObject, 'qpLock')
    lock.setProperty('checked', True)
    assert QMetaObject.invokeMethod(lock, 'toggled', Qt.ConnectionType.DirectConnection)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert bridge.quantizerConfig['locked']
    assert root.findChild(QObject, 'qpMinimum').property('value') == bridge.quantizerConfig['minimum']
    assert root.findChild(QObject, 'qpMaximum').property('value') == bridge.quantizerConfig['maximum']
    reset = root.findChild(QObject, 'resetQuantizer')
    assert QMetaObject.invokeMethod(reset, 'clicked', Qt.ConnectionType.DirectConnection)
    qtbot.waitUntil(lambda: not bridge.runner.busy, timeout=30000)
    assert bridge.quantizerConfig['preset'] == 'sequential'
    assert not lock.property('checked')
    assert root.findChild(QObject, 'qpPreset').property('currentIndex') == 0


@pytest.mark.parametrize('codec,maximum', [('vvc', 63), ('av1', 255)])
def test_quick_fixed_range_starts_from_codec_range(quick, qapp, codec, maximum):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject, QMetaObject, Qt
    engine, bridge = quick
    try:
        bridge.session = SimpleNamespace(track=SimpleNamespace(codec=codec))
        bridge._clear_annotations()
        qapp.processEvents()
        root = engine.rootObjects()[0]
        assert root.findChild(QObject, 'qpMaximum').property('value') == maximum
        lock = root.findChild(QObject, 'qpLock')
        lock.setProperty('checked', True)
        QMetaObject.invokeMethod(lock, 'toggled', Qt.ConnectionType.DirectConnection)
        assert bridge._quantizer_style.locked
        assert bridge._quantizer_style.maximum == maximum
    finally:
        bridge.session = None


def test_quick_statistics_resume_after_mapping_and_export_snapshot(quick,qtbot,fixture_path,tmp_path):
    import json
    from PySide6.QtCore import QUrl
    engine,bridge=quick
    bridge.open_path(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda:not bridge.runner.busy,timeout=30000)
    from video_analyzer.core.index_builder import build_index
    bridge.session.index=build_index(bridge.session.es,light=True)
    bridge.requestBlockStatistics()
    qtbot.waitUntil(lambda:bool(bridge.blockStatistics) and not bridge.runner.busy,timeout=30000)
    assert not bridge.session.index.is_light
    report=bridge.blockStatistics
    assert report['frame']==0
    path=tmp_path/'stats.csv'
    bridge.exportBlockStatistics(QUrl.fromLocalFile(str(path)))
    qtbot.waitUntil(lambda:not bridge.runner.busy,timeout=30000)
    assert 'metadata_json' in path.read_text()
    bridge.seek(1)
    assert not bridge.blockStatistics


def test_quick_statistics_button_opens_bounded_summary(quick,qtbot,fixture_path):
    from PySide6.QtCore import QPointF,Qt
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest
    engine,bridge=quick
    root=engine.rootObjects()[0]
    bridge.open_path(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda:not bridge.runner.busy,timeout=30000)
    button=root.findChild(QQuickItem,'requestBlockStatistics')
    point=button.mapToScene(QPointF(button.width()/2,button.height()/2)).toPoint()
    QTest.mouseClick(root,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,point)
    qtbot.waitUntil(lambda:bool(bridge.blockStatistics) and not bridge.runner.busy,timeout=30000)
    group=root.findChild(QQuickItem,'blockStatisticsGroup')
    assert group.isVisible() and group.height()>0
    assert bridge.blockStatistics['scope']=='current_frame_luma_records'


@pytest.mark.parametrize('cancelled',[False,True])
def test_quick_mapping_failure_does_not_restart_statistics(quick,qtbot,fixture_path,monkeypatch,cancelled):
    from unittest.mock import Mock
    from video_analyzer.core.index_builder import build_index
    from video_analyzer.adapters.ffmpeg.runner import Cancelled
    _,bridge=quick
    bridge.open_path(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda:not bridge.runner.busy,timeout=30000)
    bridge.session.index=build_index(bridge.session.es,light=True)
    prepare=Mock(side_effect=Cancelled() if cancelled else RuntimeError('mapping failed'))
    monkeypatch.setattr('video_analyzer.core.preparation.prepare_full_analysis',prepare)
    bridge.requestBlockStatistics()
    qtbot.waitUntil(lambda:not bridge.runner.busy,timeout=30000)
    assert prepare.call_count==1
    assert bridge._pending_statistics is None
    assert not bridge.blockStatistics
    assert ('已取消' if cancelled else 'mapping failed') in bridge.statisticsSummary
