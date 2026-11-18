"""Real previews stay bounded and preserve frame identity across ordering and navigation."""
import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from video_analyzer.gui.filmstrip import thumbnail_image
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.gui.views.thumbnail_bar import ThumbnailBar
from video_analyzer.gui.views.analysis_legend import HeatScale
from video_analyzer.models.enums import AvailabilityState, FrameType, OverlayKind
from video_analyzer.models.frame import DecodedFrame, FrameIndexEntry


def test_preview_downsamples_before_conversion_and_keeps_high_depth_planes(monkeypatch, qapp):
    import video_analyzer.gui.filmstrip as module
    plane = np.full((2160, 3840), 1023, dtype=np.uint16)
    frame = DecodedFrame(decode_order=2, availability=AvailabilityState.AVAILABLE,
        width=3840, height=2160, bit_depth=10, planes=(plane,), pixel_format='gray10le')
    sizes = []
    original = module.frame_to_rgb
    def convert(frame):
        sizes.append(frame.planes[0].shape)
        return original(frame)
    monkeypatch.setattr(module, 'frame_to_rgb', convert)
    result = thumbnail_image(frame)
    assert result.width() <= 184 and result.height() <= 104
    assert sizes[0][0] <= 104 and sizes[0][1] <= 184
    assert result.pixelColor(0, 0).red() == 255
    assert int(plane[0, 0]) == 1023 and plane.shape == (2160, 3840)


def test_visible_previews_follow_display_order_and_never_request_whole_stream(qtbot):
    strip = ThumbnailBar()
    qtbot.addWidget(strip)
    entries = [FrameIndexEntry(decode_order=i, display_order=9999-i, size_bytes=10, byte_offset=i,
                              frame_type=FrameType.P) for i in range(10000)]
    strip.set_entries(entries)
    strip.set_preview_mode(True)
    width = strip.cell_width
    assert strip.missing_previews(5000*width, 2*width) == [5000, 5001]
    strip.set_display_order(True)
    assert strip.missing_previews(0, 2*width) == [9999, 9998]
    assert strip._entry_at(width).decode_order == 9998
    strip.put_thumbnail(9999, None, '真实解码失败')
    assert strip.missing_previews(0, 2*width) == [9998]
    for number in range(120):
        strip.put_thumbnail(number, None, '不可用')
    assert len(strip._images) <= 96
    assert len(strip.missing_previews(0, 10000*width, limit=1000)) <= 64


@pytest.fixture
def window(qtbot, fixture_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: window._displayed_frame == 0 and not window.runner.busy, timeout=20000)
    yield window
    window.close()


def test_real_idle_previews_and_navigation_preserve_current_picture(window, qtbot):
    window.act_filmstrip.setChecked(True)
    window.apply_layout_preset('browse')
    qtbot.waitUntil(lambda: window.thumbnails._images.peek(2) is not None, timeout=20000)
    image, reason = window.thumbnails._images.peek(2)
    assert image is not None and not image.isNull() and not reason
    assert window.state.current_frame == 0 and window.samples_panel.frame.decode_order == 0
    assert window.hex_panel._context.offset == window.session.index.entry(0).byte_offset
    assert "H264" in window.stream_summary.text()
    window.goto_frame(7)
    qtbot.waitUntil(lambda: window._displayed_frame == 7, timeout=10000)
    assert window.samples_panel.frame.decode_order == 7
    window.act_filmstrip.setChecked(False)
    assert not window._preview_active
    assert window.thumbnails.cell_width == 14


def test_analysis_legends_match_current_mode_and_reset_when_leaving(window, qtbot):
    window.analysis_control.setCurrentIndex(window.analysis_control.findData(OverlayKind.QP_HEATMAP.value))
    qtbot.waitUntil(lambda: not window.runner.busy, timeout=20000)
    texts = ' '.join(label.text() for label in window.legend_panel.findChildren(QLabel))
    assert 'QP' in texts and '实测' in texts and '解码帧 0' in texts
    window.goto_frame(2)
    qtbot.waitUntil(lambda: window._displayed_frame == 2 and not window.runner.busy, timeout=20000)
    # Deleted labels disappear on the next event-loop cycle.
    qtbot.wait(20)
    texts = ' '.join(label.text() for label in window.legend_panel.findChildren(QLabel))
    assert '解码帧 2' in texts
    window.analysis_control.setCurrentIndex(window.analysis_control.findData('picture'))
    qtbot.wait(20)
    assert not window.legend_panel.findChildren(HeatScale)


@pytest.mark.parametrize('key', ['browse', 'blocks', 'stages'])
def test_task_layout_preserves_session_and_exposes_expected_panels(window, key):
    session = window.session
    window.apply_layout_preset(key)
    assert window.session is session and window.state.current_frame == 0
    assert window.dockWidgetArea(window.thumb_dock) == Qt.DockWidgetArea.TopDockWidgetArea
    expected = {'browse': window.syntax_dock, 'blocks': window.legend_dock, 'stages': window.samples_dock}[key]
    assert not expected.isHidden()
    assert window.workbench_toolbar.isVisible()
    assert window.dockWidgetArea(window.stream_dock) == Qt.DockWidgetArea.LeftDockWidgetArea
    for dock in (window.syntax_dock, window.hex_dock):
        assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.BottomDockWidgetArea
        assert dock.isVisible()


@pytest.mark.parametrize('mode,width', [('structure', 14), ('preview', 104), ('size', 14)])
def test_filmstrip_layout_and_mode_restore_from_workspace(window, qtbot, tmp_path, mode, width):
    from video_analyzer.gui.workspace import write_workspace
    window.filmstrip_mode.setCurrentIndex(window.filmstrip_mode.findData(mode))
    window.apply_layout_preset('browse')
    path = tmp_path / 'filmstrip.vawork'
    write_workspace(path, window.workspace_snapshot())
    window._set_filmstrip_view('structure' if mode == 'size' else 'size')
    window.load_workspace(path)
    qtbot.waitUntil(lambda: window._displayed_frame == 0 and not window.runner.busy, timeout=20000)
    assert window.act_filmstrip.isChecked() == (mode == 'preview')
    assert window.thumbnails.mode == mode
    assert window.thumbnails.cell_width == width
    assert window.dockWidgetArea(window.thumb_dock) == Qt.DockWidgetArea.TopDockWidgetArea
