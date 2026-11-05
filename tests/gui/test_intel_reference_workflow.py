from pathlib import Path
import json

import numpy as np
import pytest
from PySide6.QtGui import QImage

from video_analyzer.gui.main_window import MainWindow
from video_analyzer.gui.views.sample_view import SamplePanel
from video_analyzer.cli.main import main


@pytest.fixture
def loaded(qtbot, fixture_path):
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    w.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: w._displayed_frame == 0 and not w.runner.busy, timeout=20000)
    yield w
    w.runner.cancel_current()
    w.runner.wait(3000)


def write_reference(window, path, count=2, changed_frame=None):
    with path.open('wb') as out:
        for number in range(count):
            frame = window.session.frame(number)
            for i, plane in enumerate(frame.planes):
                values = plane.copy()
                if number == changed_frame and i == 0:
                    values[0, 0] ^= 1
                out.write(values.tobytes())


def test_component_switch_changes_pixels_without_changing_raw_samples(loaded, qtbot):
    original = loaded.samples_panel.frame.planes[0].copy()
    loaded.component_control.setCurrentText('U')
    qtbot.waitUntil(lambda: loaded._displayed_frame == 0 and not loaded.runner.busy, timeout=10000)
    image = loaded.picture._base_item.pixmap().toImage()
    color = image.pixelColor(20, 20)
    assert color.red() == color.green() == color.blue()
    assert np.array_equal(loaded.samples_panel.frame.planes[0], original)
    assert loaded.state.component == 'U'
    assert any(key[-3:] == ('U', 'bt601', False) for key in loaded._image_cache.keys())


def test_sample_grid_preserves_high_bit_depth_and_hex(qtbot):
    from video_analyzer.models.frame import DecodedFrame
    from video_analyzer.models.enums import AvailabilityState
    panel = SamplePanel()
    qtbot.addWidget(panel)
    f = DecodedFrame(decode_order=0, width=2, height=2, bit_depth=12, pixel_format='gray12le',
                     availability=AvailabilityState.AVAILABLE,
                     planes=(np.array([[0, 4095], [1234, 16]], dtype=np.uint16),))
    panel.set_frame(f)
    panel.set_position(1, 0)
    assert panel.model.data(panel.model.index(0, 1)) == '4095'
    panel.radix.setCurrentIndex(1)
    assert panel.model.data(panel.model.index(0, 1)) == 'FFF'
    panel.component.setCurrentIndex(1)
    assert panel.model.rowCount() == 0
    assert '不可用' in panel.summary.text()


def test_reference_preview_metrics_difference_and_zoom(loaded, qtbot, tmp_path):
    path = tmp_path / 'reference.yuv'
    write_reference(loaded, path, changed_frame=0)
    loaded.reference_panel.order.setCurrentIndex(1)  # Explicit decode order.
    loaded.picture.set_scale(2)
    loaded.configure_reference(path)
    qtbot.waitUntil(lambda: loaded._reference_samples is not None, timeout=10000)
    assert 'Y: 1 /' in loaded.reference_panel.summary.text()
    assert loaded.picture.scale_factor == pytest.approx(2)
    assert loaded.reference_picture.scale_factor == pytest.approx(2)
    loaded.reference_panel.mode.setCurrentIndex(1)
    qtbot.waitUntil(lambda: loaded._reference_samples is not None and not loaded.runner.busy, timeout=10000)
    image = loaded.reference_picture._base_item.pixmap().toImage()
    assert image.pixelColor(20, 20).red() == 128
    loaded.close_reference()
    assert loaded.reference_picture.isHidden()
    assert loaded._reference_samples is None


def test_first_difference_scan_finds_actual_changed_frame(loaded, qtbot, tmp_path):
    path = tmp_path / 'reference.yuv'
    write_reference(loaded, path, count=3, changed_frame=1)
    loaded.reference_panel.order.setCurrentIndex(1)
    loaded.configure_reference(path)
    qtbot.waitUntil(lambda: loaded._reference_samples is not None and not loaded.runner.busy, timeout=10000)
    loaded.find_reference_difference()
    qtbot.waitUntil(lambda: not loaded._reference_scanning and loaded.state.current_frame == 1, timeout=10000)
    qtbot.waitUntil(lambda: loaded._reference_samples is not None and not loaded.runner.busy, timeout=10000)
    assert loaded._reference_samples[0].decode_order == 1
    assert 'Y: 1 /' in loaded.reference_panel.summary.text()


def test_missing_reference_clears_preview_and_reports_error(loaded, qtbot, tmp_path):
    loaded.configure_reference(tmp_path / 'missing.yuv')
    qtbot.waitUntil(lambda: '不可用' in loaded.reference_panel.summary.text(), timeout=10000)
    assert loaded.reference_picture._base_item.pixmap().isNull()
    assert loaded._reference_samples is None


def test_cancel_scan_does_not_report_all_frames_exact(loaded, qtbot, tmp_path, monkeypatch):
    from threading import Event
    path = tmp_path / 'reference.yuv'
    write_reference(loaded, path)
    loaded.reference_panel.order.setCurrentIndex(1)
    loaded.configure_reference(path)
    qtbot.waitUntil(lambda: loaded._reference_samples is not None and not loaded.runner.busy, timeout=10000)
    started = Event()
    blocked = Event()
    original = loaded.session.frame

    def gated(number, *, cancel=None):
        started.set()
        while not cancel.cancelled:
            blocked.wait(.01)
            cancel.raise_if_cancelled()
        cancel.raise_if_cancelled()
        return original(number, cancel=cancel)

    monkeypatch.setattr(loaded.session, 'frame', gated)
    loaded.find_reference_difference()
    qtbot.waitUntil(started.is_set, timeout=5000)
    loaded.runner.cancel_current()
    qtbot.waitUntil(lambda: not loaded.runner.busy, timeout=5000)
    assert not loaded._reference_scanning
    assert '已取消' in loaded.reference_panel.summary.text()
    assert '完全一致' not in loaded.reference_panel.summary.text()


def test_png_export_captures_component_options(loaded, qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    loaded.component_control.setCurrentText('Y')
    qtbot.waitUntil(lambda: loaded._displayed_frame == 0 and not loaded.runner.busy, timeout=10000)
    expected = loaded.picture._base_item.pixmap().toImage()
    path = tmp_path / 'luma.png'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **kw: (str(path), ''))
    loaded._export_png()
    loaded.component_control.setCurrentText('V')
    qtbot.waitUntil(lambda: path.exists() and not loaded.runner.busy, timeout=10000)
    actual = QImage(str(path))
    assert actual.pixelColor(10, 10) == expected.pixelColor(10, 10)


def test_compare_cli_and_picture_are_headless(loaded, tmp_path, capsys):
    path = tmp_path / 'reference.yuv'
    write_reference(loaded, path, count=3, changed_frame=1)
    source = str(loaded.session.source.path)
    code = main(['compare', source, '--reference', str(path), '--order', 'decode', '--first-difference', '--json'])
    report = json.loads(capsys.readouterr().out)
    assert code == 4
    assert report['first_different_frame'] == 1
    assert report['checked_frames'] == 2
    out = tmp_path / 'cli-y.png'
    assert main(['picture', source, '--component', 'Y', '--out', str(out), '--json']) == 0
    assert out.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
