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
