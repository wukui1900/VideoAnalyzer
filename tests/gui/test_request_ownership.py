"""Deterministic completion order, no sleeps or timing luck (I02/I04/I09)."""
from pathlib import Path
from unittest.mock import Mock
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')
from video_analyzer.core.session import AnalysisSession
from video_analyzer.gui.main_window import MainWindow


class ManualRunner:
    def __init__(self):
        self.tasks = []

    def submit(self, worker, **kwargs):
        self.tasks.append(worker)

    def cancel_current(self):
        for task in self.tasks:
            task.cancel()

    def wait(self, *args):
        return True

    def clear(self):
        from video_analyzer.gui.workers import CleanupWorker
        # Retire cancelled queued consumers before executing the final close,
        # just as the real runner's independent cleanup pool does.
        for task in list(self.tasks):
            if not isinstance(task, CleanupWorker):
                task.cancel()
                task.run()
        for task in self.tasks:
            if isinstance(task, CleanupWorker):task.run()
        self.tasks.clear()


@pytest.fixture
def window(qtbot):
    w = MainWindow()
    qtbot.addWidget(w)
    w.runner = ManualRunner()
    return w


def test_open_is_deferred_and_failed_candidate_preserves_session(window, monkeypatch):
    previous = SimpleNamespace(close=Mock())
    window.session = previous
    opener = Mock(side_effect=RuntimeError('broken input'))
    monkeypatch.setattr(AnalysisSession, 'open', opener)
    window.open_file(Path('broken.mp4'))
    opener.assert_not_called()
    window.runner.tasks[-1].run()
    assert window.session is previous
    assert 'broken input' in window.lbl_mode.text()
    previous.close.assert_not_called()


@pytest.fixture
def indexed(window, fixture_path):
    s = AnalysisSession.open(fixture_path('basic.mp4'))
    s.build_index()
    window.session = s
    window._displayed_frame = 0
    yield window
    s.close()


def test_old_frame_completion_cannot_replace_latest_frame(indexed, monkeypatch):
    shown = []
    monkeypatch.setattr(indexed.picture, 'set_frame', lambda frame, **kw: shown.append(frame.decode_order))
    indexed.goto_frame(0)
    old = indexed.runner.tasks[-1]
    indexed.goto_frame(1)
    new = indexed.runner.tasks[-1]
    new.run()
    old.run()
    assert shown == [1]


def test_click_defers_expensive_blocks_and_uses_selected_component(indexed, monkeypatch):
    blocks = indexed.session.blocks(0)
    getter = Mock(return_value=blocks)
    monkeypatch.setattr(indexed.session, 'chroma_blocks', getter)
    indexed.state.show_chroma_tree = True
    indexed.picture.block_clicked.emit(10, 10)
    getter.assert_not_called()
    indexed.runner.tasks[-1].run()
    getter.assert_called_once()
    assert indexed.blocks_panel.rowCount() > 5


def test_changing_component_invalidates_inflight_detail(indexed, monkeypatch):
    indexed.picture.block_clicked.emit(10, 10)
    old = indexed.runner.tasks[-1]
    indexed._on_chroma_tree_toggled(True)
    old.run()
    assert indexed.blocks_panel.rowCount() == 0


def test_cancelling_light_upgrade_restores_pixels_without_retry_loop(indexed):
    from video_analyzer.core.index_builder import build_index
    from video_analyzer.models.enums import OverlayKind
    indexed.session.index = build_index(indexed.session.es, light=True)
    indexed.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
    task = indexed.runner.tasks[-1]
    task.cancel()
    task.run()
    assert not indexed._upgrading
    assert indexed._analysis_cancelled
    decoded = indexed.runner.tasks[-1]
    assert decoded is not task
    count = len(indexed.runner.tasks)
    decoded.run()
    assert len(indexed.runner.tasks) == count
    assert indexed._displayed_frame == indexed.state.current_frame


def test_playback_waits_for_matching_overlay_before_advancing(indexed, monkeypatch):
    from video_analyzer.models.enums import OverlayKind
    shown = Mock()
    monkeypatch.setattr(indexed.playback, 'report_frame_shown', shown)
    indexed.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
    extraction = indexed.runner.tasks[-1]
    indexed.goto_frame(0)
    indexed.runner.tasks[-1].run()
    shown.assert_not_called()
    extraction.run()
    shown.assert_not_called()  # extraction hands its snapshot to the renderer
    indexed.runner.tasks[-1].run()
    shown.assert_called_once()


def test_click_after_cancelled_pixel_request_restarts_decode_and_shows_details(indexed):
    indexed._displayed_frame = None
    indexed.picture.block_clicked.emit(100, 100)
    assert len(indexed.runner.tasks) == 1
    indexed.runner.tasks[-1].run()
    assert indexed._displayed_frame == indexed.state.current_frame
    indexed.runner.tasks[-1].run()
    assert indexed.blocks_panel.rowCount() > 5
