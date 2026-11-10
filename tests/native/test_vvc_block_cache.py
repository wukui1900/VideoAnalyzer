"""Official streams exercise bounded native-ordinal statistics and both channels."""
import os
from pathlib import Path
import re

import pytest

from video_analyzer.adapters.vtm import blockdata as bd
from video_analyzer.adapters.vtm.readiness import supports_stage_stop
from video_analyzer.models.cache import LruCache

ROOT = Path(__file__).resolve().parents[2]


def test_1080p_partition_and_click_share_real_blocks(qtbot):
    from video_analyzer.gui.main_window import MainWindow
    from video_analyzer.models.enums import OverlayKind
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', ROOT / 'vendor/vvc-samples'))
    source = root / 'APSLMCS_D_Dolby_1/APSLMCS_D_Dolby_1.bit'
    if not source.is_file() or not bd.available():
        pytest.skip('Official 1080p VVC sample and tracing VTM required')
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    try:
        window.open_file(source)
        qtbot.waitUntil(lambda: window._displayed_frame == 0, timeout=30000)
        window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
        window._on_block_clicked(100, 100)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        assert window.session.cached_blocks(0).ok
        assert not window.picture._overlay_item.pixmap().isNull()
        assert window.blocks_panel.rowCount() > 5
    finally:
        window.close()


@pytest.mark.parametrize('name,pocs', [
    ('STILL_B_ERICSSON_1', (0, 4)),
    ('APSLMCS_D_Dolby_1', (0, 16)),
])
def test_requested_native_frame_stops_and_disk_cache_reuses(name, pocs, monkeypatch):
    # This test deliberately exercises the retained stop-per-request fallback.
    monkeypatch.setattr('video_analyzer.adapters.vtm.readiness.supports_block_session', lambda *a, **kw:False)
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', ROOT / 'vendor/vvc-samples'))
    source = root / name / (name + '.bit')
    if not source.is_file() or not bd.available() or not supports_stage_stop(bd.find_decoder()):
        pytest.skip('Official VVC samples and updated tracing VTM required')
    runs = []
    real = bd._run_decoder
    def counted(*args, **kwargs):
        result = real(*args, **kwargs)
        runs.append((kwargs.get('native_frame'), re.findall(
            r'^VA_STOP frame=(\d+) poc=(-?\d+) completed=(\d+)', result.output, re.MULTILINE)))
        return result
    monkeypatch.setattr(bd, '_run_decoder', counted)
    provider = bd.VtmBlockDataProvider(source)
    provider._cache = LruCache(max_items=1)
    first = provider.get_blocks(None, 0)
    second = provider.get_blocks(None, 1)
    assert first.ok and second.ok
    assert (first.poc, second.poc) == pocs
    assert runs == [(0, [('0', str(pocs[0]), '1')]), (1, [('1', str(pocs[1]), '2')])]
    assert provider.get_blocks(None, 0).blocks == first.blocks
    reopened = bd.VtmBlockDataProvider(source)
    assert reopened.get_blocks(None, 1).blocks == second.blocks
    assert len(runs) == 2
    # ALL is mutually exclusive with CODED, with a separate target-frame cache.
    geometry = reopened.get_geometry(None, 1)
    assert geometry.ok and geometry.poc == pocs[1]
    assert runs[-1] == (1, [('1', str(pocs[1]), '2')])
    assert len(runs) == 3
    assert bd.VtmBlockDataProvider(source).get_geometry(None, 1).blocks == geometry.blocks
    assert len(runs) == 3
