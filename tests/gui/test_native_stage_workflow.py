"""Native stages remain aligned through GUI navigation, exports and workspaces."""
import os
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtGui import QImage

from video_analyzer.core.color import frame_to_rgb
from video_analyzer.export.png_export import export_session_frame_png
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.gui.workspace import write_workspace


def test_actual_native_stage_navigation_export_and_workspace(qtbot, tmp_path, monkeypatch):
    from video_analyzer.adapters.vtm import stages
    from video_analyzer.adapters.vtm.blockdata import available
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', Path(__file__).resolve().parents[2] / 'vendor/vvc-samples'))
    path = root / 'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not path.is_file() or not available():
        pytest.skip('可选原生 VVC 样本 / VTM 未准备')
    calls = []
    original = stages.decode_stages
    def decode(*args, **kwargs):
        calls.append(args[1])
        return original(*args, **kwargs)
    monkeypatch.setattr(stages, 'decode_stages', decode)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    def wait():
        qtbot.waitUntil(lambda: window._displayed_frame == window.state.current_frame and not window.runner.busy, timeout=30000)
    try:
        window.open_file(path)
        wait()
        window._select_stage('residual')
        wait()
        frame = window.samples_panel.frame
        assert '完成后停止' in window.flow_panel.cache_note.text()
        assert frame.sample_domain == 'residual'
        assert frame.source.value == 'vtm_trace'
        assert min(int(plane.min()) for plane in frame.planes) < 0
        expected = frame_to_rgb(frame)
        out = tmp_path / 'residual.png'
        export_session_frame_png(window.session, 0, out, stage='residual')
        actual = QImage(str(out))
        assert actual.pixelColor(20, 20).getRgb()[:3] == tuple(expected[20, 20])
        assert not window.reference_panel.scan.isEnabled()
        window._select_stage('prediction')
        wait()
        assert window.samples_panel.frame.sample_domain == 'prediction'
        assert '内存缓存' in window.flow_panel.cache_note.text()
        assert calls == [0]
        window.session._stage_cache.clear()
        window._select_stage('residual')
        wait()
        assert '磁盘缓存' in window.flow_panel.cache_note.text()
        assert calls == [0]
        workspace = tmp_path / 'native.vawork'
        write_workspace(workspace, window.workspace_snapshot())
        window._select_stage('final')
        wait()
        window.load_workspace(workspace)
        wait()
        assert window.state.stage == 'residual'
        assert window.stage_control.currentData() == 'residual'
        assert window.samples_panel.frame.sample_domain == 'residual'
        # Cancel a native stage request with a newer final-pixel request.
        window.goto_frame(1)
        window._select_stage('final')
        wait()
        assert window.samples_panel.frame.decode_order == 1
        assert window.samples_panel.frame.sample_domain == 'reconstruction'
        assert window.reference_panel.scan.isEnabled()
    finally:
        window.close()
