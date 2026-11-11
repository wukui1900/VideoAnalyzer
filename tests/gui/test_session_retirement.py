from threading import Event, Timer

import pytest

from video_analyzer.core.session import AnalysisSession
from video_analyzer.gui.workers import CleanupWorker, IterWorker, TaskRunner, Worker


def make_view(frontend, qtbot):
    if frontend == 'widgets':
        from video_analyzer.gui.main_window import MainWindow
        view = MainWindow()
        qtbot.addWidget(view)
        return view, view.open_file, view.close
    from video_analyzer.gui.quick.app import QuickBridge, FrameImages
    view = QuickBridge(FrameImages())
    return view, view.open_path, view.shutdown


@pytest.mark.parametrize('frontend', ['widgets', 'quick'])
def test_reopening_retires_owned_snapshots_and_failed_open_preserves_active(frontend, qtbot, fixture_path, tmp_path):
    view, open_file, close = make_view(frontend, qtbot)
    previous = None
    try:
        for _ in range(3):
            open_file(fixture_path('basic.mp4'))
            qtbot.waitUntil(lambda:view.session is not previous and not view.runner.busy, timeout=20000)
            if previous is not None:
                assert previous.closed and not previous.es.data_path.exists()
            previous = view.session
        open_file(tmp_path/'missing.mp4')
        qtbot.waitUntil(lambda:not view.runner.busy, timeout=10000)
        assert view.session is previous and not previous.closed and previous.es.data_path.exists()
    finally:close()
    assert previous.closed and not previous.es.data_path.exists()


@pytest.mark.parametrize('frontend', ['widgets', 'quick'])
@pytest.mark.parametrize('action', ['cancel', 'stale', 'close'])
def test_unclaimed_candidate_is_disposed_without_gui_signal_dependency(frontend, action, qtbot, fixture_path, monkeypatch):
    view, open_file, close = make_view(frontend, qtbot)
    entered, release = Event(), Event()
    candidates = []
    original = IterWorker._record_result
    def hold(worker, value):
        if getattr(value, 'session', None) is not None:
            candidates.append(value.session)
            entered.set()
            assert release.wait(10)
        return original(worker, value)
    monkeypatch.setattr(IterWorker, '_record_result', hold)
    try:
        open_file(fixture_path('basic.mp4'))
        qtbot.waitUntil(entered.is_set, timeout=20000)
        if action == 'cancel':view.runner.cancel_current()
        elif action == 'stale':view.requests.issue('open')
        else:
            timer = Timer(.1, release.set)
            timer.start()
            close()
            timer.join()
        release.set()
        qtbot.waitUntil(lambda:candidates[0].closed, timeout=10000)
        assert not candidates[0].es.data_path.exists() and view.session is None
    finally:
        release.set()
        close()


@pytest.mark.parametrize('cancel_export', [False, True])
def test_cleanup_does_not_starve_a_queued_consumer(qtbot, fixture_path, cancel_export):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    runner = TaskRunner(max_threads=1)
    entered, release, read = Event(), Event(), Event()
    def block(cancel=None):entered.set();assert release.wait(10)
    def export(cancel=None):
        with session.lease():
            assert session.es.read_bytes()
            read.set()
    runner.submit(Worker(block))
    try:
        qtbot.waitUntil(entered.is_set)
        runner.submit(Worker(export).bind_session(session), key='export')
        if cancel_export:runner.cancel_current()
        runner.submit(CleanupWorker(session.close))
        qtbot.waitUntil(lambda:session._lifetime.closing)
        assert session.es.data_path.exists() and not session.closed
        release.set()
        qtbot.waitUntil(lambda:not runner.busy, timeout=10000)
        assert read.is_set() != cancel_export
        assert session.closed and not session.es.data_path.exists()
    finally:
        release.set()
        runner.wait(5000)
        session.close()


def test_clear_tracking_cannot_release_an_active_reader_early(qtbot, fixture_path):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    runner = TaskRunner()
    entered, release = Event(), Event()
    def read(cancel=None):
        entered.set()
        assert release.wait(10)
        assert session.es.read_bytes()
    runner.submit(Worker(read).bind_session(session))
    qtbot.waitUntil(entered.is_set)
    runner.submit(CleanupWorker(session.close))
    qtbot.waitUntil(lambda:session._lifetime.closing)
    runner.cancel_current()
    runner.clear()
    assert session.es.data_path.exists() and not session.closed
    release.set()
    assert runner.wait(5000)
    assert session.closed and not session.es.data_path.exists()


def test_export_dialog_cannot_silently_switch_to_a_replacement_session(qtbot, fixture_path, tmp_path, monkeypatch):
    from video_analyzer.gui.main_window import MainWindow
    from PySide6.QtWidgets import QFileDialog
    view = MainWindow()
    qtbot.addWidget(view)
    first = AnalysisSession.open(fixture_path('basic.mp4'))
    second = AnalysisSession.open(fixture_path('basic.mp4'))
    view.session = first
    target = tmp_path/'report.json'
    def switch(*args, **kwargs):
        view.session = second
        first.close()
        return str(target), ''
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', switch)
    view._export_json()
    assert not target.exists() and not view.runner.busy and not second.closed
    assert '源会话已关闭' in view.statusBar().currentMessage()
    view.close()
    assert second.closed
