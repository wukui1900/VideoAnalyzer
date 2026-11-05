"""工作台操作必须与真实帧、排序后的索引以及缓存生命周期一致。"""
import pytest
from PySide6.QtCore import Qt

from video_analyzer.gui.main_window import MainWindow
from video_analyzer.gui.views.frame_table import FrameTablePanel
from video_analyzer.gui.views.thumbnail_bar import ThumbnailBar
from video_analyzer.models.enums import FrameType
from video_analyzer.models.frame import FrameIndexEntry


def entries():
    return [FrameIndexEntry(decode_order=i, display_order=d, poc=d,
                           frame_type=kind, is_idr=(i == 0), byte_offset=i * 100,
                           size_bytes=size)
            for i, d, kind, size in [(0, 0, FrameType.I, 400),
                                      (1, 2, FrameType.P, 30),
                                      (2, 1, FrameType.B, 100)]]


def test_sorted_filtered_table_activates_source_frame(qtbot):
    panel = FrameTablePanel()
    qtbot.addWidget(panel)
    panel.set_entries(entries())
    panel.table.sortByColumn(4, Qt.SortOrder.AscendingOrder)
    with qtbot.waitSignal(panel.frame_selected) as signal:
        panel._activate(panel.proxy.index(0, 0))
    assert signal.args == [1]
    panel.kind.setCurrentText("B")
    assert panel.proxy.rowCount() == 1
    with qtbot.waitSignal(panel.frame_selected) as signal:
        panel._activate(panel.proxy.index(0, 0))
    assert signal.args == [2]
    panel.search.setText("missing")
    assert panel.proxy.rowCount() == 0


def test_frame_table_missing_values_are_distinct_from_zero(qtbot):
    panel = FrameTablePanel()
    qtbot.addWidget(panel)
    panel.set_entries(entries())
    assert panel.model.data(panel.model.index(0, 5)) == "—"
    assert panel.model.data(panel.model.index(0, 0)) == 0


def test_strip_order_is_precomputed_and_retains_decode_mapping(qtbot):
    strip = ThumbnailBar()
    qtbot.addWidget(strip)
    strip.set_entries(entries())
    strip.set_display_order(True)
    ordered = strip._ordered()
    assert strip._ordered() is ordered
    assert [e.decode_order for e in ordered] == [0, 2, 1]
    assert strip.cell_for_decode(1) == 2
    assert strip._entry_at(14).decode_order == 2
    strip.set_entries([])
    assert strip.cell_for_decode(1) is None


@pytest.fixture
def loaded(qtbot, fixture_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_file(fixture_path("basic.mp4"))
    qtbot.waitUntil(lambda: window._displayed_frame == 0, timeout=20000)
    yield window
    window.runner.cancel_current()
    window.runner.wait(3000)


def test_precise_navigation_and_bookmarks(loaded, qtbot):
    loaded.frame_number.setValue(12)
    qtbot.waitUntil(lambda: loaded._displayed_frame == 12, timeout=10000)
    assert loaded.state.current_frame == 12
    loaded.act_bookmark.trigger()
    assert 12 in loaded._bookmarks
    loaded._jump_to(0)
    assert not loaded.act_bookmark.isChecked()
    loaded.bookmark_menu.actions()[0].trigger()
    assert loaded.state.current_frame == 12
    assert loaded.act_bookmark.isChecked()


def test_revisiting_frame_reuses_converted_image(loaded, qtbot, monkeypatch):
    import video_analyzer.gui.main_window as module
    calls = []
    original = module.yuv420_to_rgb

    def convert(frame):
        calls.append(frame.decode_order)
        return original(frame)

    monkeypatch.setattr(module, 'yuv420_to_rgb', convert)
    loaded.goto_frame(1)
    qtbot.waitUntil(lambda: loaded._displayed_frame == 1, timeout=10000)
    loaded.goto_frame(0)
    qtbot.waitUntil(lambda: loaded._displayed_frame == 0, timeout=10000)
    assert calls == [1]
    assert loaded._image_cache.current_bytes <= 64 * 1024**2


def test_replacing_index_cannot_reuse_old_pixel_mapping(loaded, qtbot, monkeypatch):
    from dataclasses import replace
    import video_analyzer.gui.main_window as module
    original = module.yuv420_to_rgb
    calls = []

    def convert(frame):
        calls.append(frame.decode_order)
        return original(frame)

    monkeypatch.setattr(module, 'yuv420_to_rgb', convert)
    loaded.session.index = replace(loaded.session.index)
    loaded.goto_frame(0)
    qtbot.waitUntil(lambda: loaded._displayed_frame == 0, timeout=10000)
    assert calls == [0]


def test_keyframe_navigation_uses_identified_random_access_frames(loaded):
    loaded._jump_to(1)
    loaded._step_keyframe(1)
    expected = next(n for n in loaded._keyframes if n > 1)
    assert loaded.state.current_frame == expected
    loaded._step_keyframe(-1)
    assert loaded.state.current_frame == 0


def test_syntax_selection_loads_exact_file_context(loaded, qtbot):
    from types import SimpleNamespace
    row = SimpleNamespace(nal_index=0, bit_offset=8, bit_length=8, descriptor='u(8)')
    loaded._on_syntax_selected(row)
    qtbot.waitUntil(lambda: '真实文件字节' in loaded.hex_panel.summary.text(), timeout=5000)
    raw = loaded.session.es.data_path.read_bytes()
    assert raw[:16].hex(' ').upper() in loaded.hex_panel.text.toPlainText()
    selections = loaded.hex_panel.text.extraSelections()
    assert selections[0].cursor.selectedText() == f'{raw[1]:02X}'
    loaded._on_syntax_selected(SimpleNamespace(nal_index=0, bit_offset=8, descriptor='derived'))
    assert loaded.hex_panel.text.toPlainText() == ''


def test_opening_another_file_clears_bookmarks_and_image_cache(loaded, qtbot, fixture_path):
    loaded.act_bookmark.trigger()
    old_session = loaded.session
    loaded.open_file(fixture_path('basic.h264'))
    qtbot.waitUntil(lambda: loaded.session is not old_session and loaded._displayed_frame == 0, timeout=20000)
    assert not loaded._bookmarks
    assert all(key[0] == id(loaded.session) for key in loaded._image_cache.keys())


def test_png_export_decodes_off_main_thread_and_uses_captured_frame(loaded, qtbot, tmp_path, monkeypatch):
    import threading
    from PySide6.QtWidgets import QFileDialog

    out = tmp_path / 'snapshot.png'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **kw: (str(out), ''))
    owner = threading.get_ident()
    session = loaded.session
    original = session.frame
    calls = []

    def frame(number, **kwargs):
        calls.append((number, threading.get_ident()))
        return original(number, **kwargs)

    monkeypatch.setattr(session, 'frame', frame)
    loaded._export_png()
    # Changing the view while an export is queued must not change the export target.
    loaded.state.current_frame = 3
    qtbot.waitUntil(lambda: out.exists(), timeout=10000)
    assert out.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
    assert calls and calls[0][0] == 0
    assert all(thread_id != owner for _, thread_id in calls)
