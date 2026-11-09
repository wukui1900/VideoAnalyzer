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
