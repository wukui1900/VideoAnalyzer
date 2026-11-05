"""真实 ITU/JVET 裸流的 Widgets 验证，无网络依赖。"""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, Qt

from video_analyzer.gui.main_window import MainWindow
from video_analyzer.models.enums import OverlayKind


@pytest.mark.parametrize('name', ['CodingToolsSets_A_Tencent_2', 'STILL_B_ERICSSON_1', 'APSLMCS_D_Dolby_1', 'IBC_B_Tencent_2'])
def test_native_vvc_picture_overlay_and_detail(name, qtbot):
    from video_analyzer.adapters.vtm.blockdata import available
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', Path(__file__).resolve().parents[2] / 'vendor/vvc-samples'))
    path = root / name / (name + '.bit')
    if not path.is_file() or not available():
        pytest.skip('可选原生 VVC 素材/VTM 未准备')
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    try:
        assert name in window.native_sample_actions
        window.native_sample_actions[name].trigger()
        qtbot.waitUntil(lambda: window._displayed_frame == 0 and not window.runner.busy, timeout=30000)
        assert not window.picture._base_item.pixmap().isNull()
        assert window.samples_panel.frame.ok
        window.overlay_actions[OverlayKind.MB_TYPE].setChecked(True)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=30000)
        if name == 'IBC_B_Tencent_2':
            assert window.picture._overlay_item.pixmap().isNull()
            assert 'IBC' in window.lbl_mode.text()
            assert not window.picture._base_item.pixmap().isNull()
        else:
            assert not window.picture._overlay_item.pixmap().isNull()
            block = window.session.cached_blocks(0).blocks[0]
            point = window.picture.mapFromScene(QPointF(block.x + block.width / 2, block.y + block.height / 2))
            qtbot.mouseClick(window.picture.viewport(), Qt.MouseButton.LeftButton, pos=point)
            qtbot.waitUntil(lambda: not window.runner.busy, timeout=10000)
            assert 'vtm_trace' in ' '.join(window.blocks_panel.item(row, 1).text()
                                           for row in range(window.blocks_panel.rowCount()))
    finally:
        window.runner.cancel_current()
        window.runner.wait(3000)
