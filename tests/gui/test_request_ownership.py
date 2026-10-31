"""Deterministic completion order, no sleeps or timing luck (I02/I04/I09)."""
from pathlib import Path
from unittest.mock import Mock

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
        self.tasks.clear()


@pytest.fixture
def window(qtbot):
    w = MainWindow()
    qtbot.addWidget(w)
    w.runner = ManualRunner()
    return w


def test_open_is_deferred_and_failed_candidate_preserves_session(window, monkeypatch):
    previous = object()
    window.session = previous
    opener = Mock(side_effect=RuntimeError('broken input'))
    monkeypatch.setattr(AnalysisSession, 'open', opener)
    window.open_file(Path('broken.mp4'))
    opener.assert_not_called()
    window.runner.tasks[-1].run()
    assert window.session is previous
    assert 'broken input' in window.lbl_mode.text()


@pytest.fixture
def indexed(window, fixture_path):
    s = AnalysisSession.open(fixture_path('basic.mp4'))
    s.build_index()
    window.session = s
    window._displayed_frame = 0
    yield window
    s.clear_caches()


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
