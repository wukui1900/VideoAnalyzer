"""Block extraction survives changes that only affect presentation."""
from unittest.mock import Mock

import pytest

pytest.importorskip('PySide6')
from video_analyzer.core.session import AnalysisSession
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.models.enums import OverlayKind


class ManualRunner:
    def __init__(self):
        self.tasks = []

    def submit(self, worker, **kwargs):
        self.tasks.append(worker)

    def cancel_current(self):
        for worker in self.tasks:
            worker.cancel()

    def wait(self, *_):
        return True

    def clear(self):
        self.tasks.clear()


@pytest.fixture
def loaded(qtbot, fixture_path, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    window.runner = ManualRunner()
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    session.build_index()
    blocks = session.blocks(0)
    assert blocks.ok
    session._block_cache.clear()
    getter = Mock(return_value=blocks)
    monkeypatch.setattr(session, 'blocks', getter)
    window.session = session
    window._displayed_frame = 0
    yield window, getter, blocks
    session.clear_caches()


def test_repeated_clicks_extract_once_and_show_latest_selection(loaded):
    window, getter, blocks = loaded
    for x in range(20, 130, 10):
        window._on_block_clicked(x, 100)
    assert len(window.runner.tasks) == 1
    getter.assert_not_called()
    window.runner.tasks[0].run()
    getter.assert_called_once()
    selected = blocks.block_at(120, 100)
    assert f'({selected.x},{selected.y})' in window._selected_block_summary
    assert window.blocks_panel.rowCount() > 5


def test_layers_and_detail_share_extraction_and_render_latest_layers(loaded):
    window, getter, _ = loaded
    window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
    extraction = window.runner.tasks[0]
    window._on_block_clicked(100, 100)
    window.overlay_actions[OverlayKind.QP_HEATMAP].setChecked(True)
    assert len(window.runner.tasks) == 1
    extraction.run()
    assert len(window.runner.tasks) == 2
    window.runner.tasks[1].run()
    getter.assert_called_once()
    assert not window.picture._overlay_item.pixmap().isNull()
    assert window.blocks_panel.rowCount() > 5


def test_click_before_queued_completion_replaces_older_selection(loaded):
    window, _, blocks = loaded
    window._on_block_clicked(10, 10)
    # Extraction can fill the cache before Qt delivers its finished signal.
    window.session._block_cache.put(0, blocks)
    window._on_block_clicked(120, 100)
    window.runner.tasks[0].run()
    selected = blocks.block_at(120, 100)
    assert f'({selected.x},{selected.y})' in window._selected_block_summary


def test_disabling_layers_during_extraction_does_not_restore_them(loaded):
    window, getter, _ = loaded
    action = window.overlay_actions[OverlayKind.MB_PARTITION]
    action.setChecked(True)
    extraction = window.runner.tasks[0]
    action.setChecked(False)
    extraction.run()
    assert len(window.runner.tasks) == 1
    getter.assert_called_once()
    assert window.picture._overlay_item.pixmap().isNull()
    action.setChecked(True)
    assert len(window.runner.tasks) == 2
    window.runner.tasks[-1].run()
    getter.assert_called_once()
    assert not window.picture._overlay_item.pixmap().isNull()


def test_cancelled_extraction_can_be_retried(loaded):
    window, getter, _ = loaded
    window._on_block_clicked(100, 100)
    extraction = window.runner.tasks[0]
    extraction.cancel()
    extraction.run()
    window._on_block_clicked(110, 100)
    assert len(window.runner.tasks) == 2
    window.runner.tasks[-1].run()
    getter.assert_called_once()
    assert window.blocks_panel.rowCount() > 5


def test_changed_frame_rejects_old_block_completion(loaded):
    window, _, _ = loaded
    window._on_block_clicked(100, 100)
    extraction = window.runner.tasks[0]
    window.goto_frame(1)
    extraction.run()
    assert window._visible_blocks is None
    assert window.blocks_panel.rowCount() == 0


@pytest.mark.parametrize('raster_first',[False,True])
def test_returning_to_a_frame_reuses_rendered_overlay_and_matching_annotations(loaded, monkeypatch,raster_first):
    from video_analyzer.gui import main_window
    original = main_window.build_overlay_image
    builder = Mock(wraps=original)
    monkeypatch.setattr(main_window, 'build_overlay_image', builder)
    window, getter, _ = loaded
    window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
    window.runner.tasks[-1].run()  # extract blocks
    window.runner.tasks[-1].run()  # render
    first = window.picture._annotations.annotations
    assert first.paths
    before=len(window.runner.tasks)
    window.goto_frame(1)
    pixels,blocks=window.runner.tasks[before:]
    if not raster_first:pixels.run()
    blocks.run()
    window.runner.tasks[-1].run()  # render from the one shared block snapshot
    if raster_first:
        assert window.picture._overlay_item.pixmap().isNull()
        pixels.run()  # reuse the raster already cached for this request
    assert builder.call_count == 2
    window.goto_frame(0)
    task_count = len(window.runner.tasks)
    window.runner.tasks[-1].run()  # cached pixels and overlay; no more workers
    assert len(window.runner.tasks) == task_count
    assert builder.call_count == 2
    assert getter.call_count == 2
    assert window.picture._annotations.annotations is first


def test_cached_overlay_cannot_override_changed_opacity_or_layer_selection(loaded):
    window, _, _ = loaded
    window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(True)
    window.runner.tasks[-1].run()
    window.runner.tasks[-1].run()
    before = len(window.runner.tasks)
    window.state.overlay_opacity = .2
    window._refresh_overlays()
    assert len(window.runner.tasks) == before + 1
    window.runner.tasks[-1].run()
    assert all(style[1] == .2 for style, _ in window.picture._annotations.annotations.paths)
    window.overlay_actions[OverlayKind.MB_PARTITION].setChecked(False)
    assert not window.picture._annotations.annotations.paths
