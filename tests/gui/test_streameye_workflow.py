"""End-to-end navigation and inspection in the default Widgets window."""
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QInputDialog

from video_analyzer.gui.main_window import MainWindow


@pytest.fixture
def window(qtbot, fixture_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: window._displayed_frame == 0 and not window.runner.busy, timeout=30000)
    yield window
    window.close()


def test_timeline_range_round_trip_ctu_and_binary_bits(window, qtbot, monkeypatch, tmp_path):
    selector = window.filmstrip_mode
    for mode in ('qp', 'bitrate'):
        selector.setCurrentIndex(selector.findData(mode))
        assert window.thumbnails.mode == mode
    strip = window.thumbnails
    width = strip.cell_width
    qtbot.mousePress(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, QPoint(width+1, 8))
    qtbot.mouseMove(strip, QPoint(width*3+1, 8))
    qtbot.mouseRelease(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, QPoint(width*3+1, 8))
    assert window._timeline_range == (1, 3, False)
    monkeypatch.setattr(QInputDialog, 'getText', lambda *_a, **_k: ('码率异常', True))
    window._edit_bookmark(True)
    assert window.workspace_snapshot()['bookmark_notes'] == [[1, 3, False, '码率异常']]
    assert '平均' in window.stream_summary.text()

    window._on_block_clicked(100, 100)
    qtbot.waitUntil(lambda: window.blocks_panel._context_mapping is not None and not window.runner.busy, timeout=30000)
    panel = window.blocks_panel
    _, target = panel._context_mapping
    point = QPoint(round(target.x()+2+(panel.preview.width()-panel.preview_image.width())/2),
                   round(target.y()+2+(panel.preview.height()-panel.preview_image.height())/2))
    qtbot.mouseClick(panel.preview, Qt.MouseButton.LeftButton, pos=point)
    qtbot.waitUntil(lambda: window._selected_pixel != (100, 100) and not window.runner.busy)
    assert window.syntax.parameter_sets.count() >= 3
    window.syntax._open_parameter_set(1)
    qtbot.waitUntil(lambda: not window.runner.busy)
    assert window.hex_panel._context is not None

    from video_analyzer.core.byte_context import ByteContext
    view = window.hex_panel
    view.show_context(ByteContext(0, b'\xa5\xff', 2, 8, 2))
    view.encoding.setCurrentText('BIN')
    assert ''.join(x.cursor.selectedText() for x in view.text.extraSelections()) == '10010111'
    view.copy_bits.click()
    assert QApplication.clipboard().text() == '10010111'
    view.show_context(ByteContext(0, b'\0\0\x03\x02', 0, 24, 4,
                                  bit_spans=((0, 16), (24, 8))))
    view.copy_bits.click()
    assert QApplication.clipboard().text() == '000000000000000000000010'

    from video_analyzer.gui.workspace import write_workspace
    workspace = tmp_path / 'range.vawork'
    write_workspace(workspace, window.workspace_snapshot())
    previous_session = window.session
    window.load_workspace(workspace)
    qtbot.waitUntil(lambda: window.session is not previous_session and not window.runner.busy, timeout=30000)
    assert window.workspace_snapshot()['bookmark_notes'] == [[1, 3, False, '码率异常']]
    assert window.thumbnails.mode == 'bitrate'
    window._jump_to_bookmark(1)
    qtbot.waitUntil(lambda: window._displayed_frame == 1 and not window.runner.busy, timeout=30000)
    assert window.thumbnails._range == (1, 3)



def test_two_streams_use_explicit_display_order_and_match_pixels(window, qtbot, fixture_path):
    window._open_second_stream(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: window._second_frame_key == (0, 0) and not window.runner.busy, timeout=30000)
    assert 'Y ∞' in window.second_caption.text()
    assert window.second_picture.isVisible()
    window._on_block_clicked(100, 100)
    qtbot.waitUntil(lambda: window.blocks_panel.secondary_summary.isVisible() and not window.runner.busy, timeout=30000)
    assert window.second_picture._selected_box.isVisible()
    assert "主路选块区域 PSNR · Y ∞" in window.blocks_panel.secondary_summary.text()
    window._second_offset = 1
    window._refresh_second_stream()
    qtbot.waitUntil(lambda: 'S1' in window.second_caption.text() and not window.runner.busy, timeout=30000)
    window._close_second_stream()
    assert not window.second_picture.isVisible()
