"""Startup tool checks must never hold up the window or interactive work."""
from __future__ import annotations

from threading import Event, Timer

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication, QWidget

from video_analyzer.gui.startup import start_capability_probe
from video_analyzer.gui.workers import TaskRunner, Worker

pytestmark = pytest.mark.needs_gui


class ProbeWindow(QWidget):
    def __init__(self, events):
        super().__init__()
        self.events = events

    def capability_probe_started(self):
        assert QThread.currentThread() is self.thread()
        self.events.append(("started", self.isVisible()))

    def capability_probe_finished(self, registry):
        assert QThread.currentThread() is self.thread()
        self.events.append(("finished", registry))

    def capability_probe_failed(self, message):
        assert QThread.currentThread() is self.thread()
        self.events.append(("failed", message))


def test_entry_point_shows_window_before_probe_and_queues_initial_file(qtbot, monkeypatch):
    from video_analyzer.adapters import probe_process
    from video_analyzer.gui import app, main_window

    events = []
    release = Event()
    entered = Event()
    windows = []
    result = object()

    class EntryWindow(ProbeWindow):
        def __init__(self):
            super().__init__(events)
            windows.append(self)
            qtbot.addWidget(self)

        def restore_preferences(self):
            events.append(("restore", None))

        def open_file(self, path):
            events.append(("open", str(path)))

    def slow_probe(*, cancel):
        entered.set()
        assert release.wait(3)
        return result

    def event_loop(_app):
        assert windows[0].isVisible()
        assert not entered.is_set()
        qtbot.waitUntil(entered.is_set)
        qtbot.waitUntil(lambda: ("open", "/unavailable/network/stream.vvc") in events)
        assert ("started", True) in events
        assert not any(event[0] == "finished" for event in events)
        release.set()
        qtbot.waitUntil(lambda: ("finished", result) in events)
        return 0

    monkeypatch.setattr(main_window, "MainWindow", EntryWindow)
    monkeypatch.setattr(probe_process, "probe_in_subprocess", slow_probe)
    monkeypatch.setattr(QApplication, "exec", event_loop)
    try:
        assert app.main(["/unavailable/network/stream.vvc"]) == 0
    finally:
        release.set()
        for window in windows:
            window.close()


def test_probe_has_an_independent_pool_and_cancellation_scope(qtbot):
    events = []
    window = ProbeWindow(events)
    qtbot.addWidget(window)
    window.show()
    release = Event()
    entered = Event()
    runner = TaskRunner(max_threads=1)
    result = object()

    def slow_probe(*, cancel):
        entered.set()
        assert release.wait(3)
        cancel.raise_if_cancelled()
        return result

    controller = start_capability_probe(window, probe_fn=slow_probe)
    try:
        qtbot.waitUntil(entered.is_set)
        controller.start()  # The startup timer and explicit calls cannot duplicate it.
        work = Worker(lambda cancel: "frame ready")
        completed = []
        work.signals.finished.connect(completed.append)
        runner.submit(work)
        qtbot.waitUntil(lambda: completed == ["frame ready"])
        runner.cancel_current()
        assert not controller._worker.cancel_token.cancelled
        assert events == [("started", True)]
        release.set()
        qtbot.waitUntil(lambda: ("finished", result) in events)
        assert [event[0] for event in events] == ["started", "finished"]
    finally:
        release.set()
        runner.wait()
        window.close()


def test_close_does_not_wait_or_deliver_a_late_probe_result(qtbot):
    events = []
    window = ProbeWindow(events)
    qtbot.addWidget(window)
    window.show()
    release = Event()
    entered = Event()
    returned = Event()

    def native_probe(*, cancel):
        # Model a native library import which cannot check its token mid-call.
        entered.set()
        assert release.wait(3)
        returned.set()
        return object()

    controller = start_capability_probe(window, probe_fn=native_probe)
    rescue = Timer(2, release.set)
    try:
        qtbot.waitUntil(entered.is_set)
        rescue.start()
        window.close()
        assert not returned.is_set(), "close waited for the optional tool probe"
        assert controller._worker.cancel_token.cancelled
        release.set()
        qtbot.waitUntil(returned.is_set)
        qtbot.waitUntil(lambda: controller._worker is None)
        assert events == [("started", True)]
    finally:
        release.set()
        rescue.cancel()


def test_probe_failure_is_reported_on_the_gui_thread(qtbot):
    events = []
    window = ProbeWindow(events)
    qtbot.addWidget(window)
    window.show()

    def broken_probe(*, cancel):
        raise RuntimeError("tool check failed")

    start_capability_probe(window, probe_fn=broken_probe)
    qtbot.waitUntil(lambda: any(event[0] == "failed" for event in events))
    assert events == [("started", True), ("failed", "RuntimeError: tool check failed")]
    window.close()


def test_replacing_a_probe_discards_the_old_failure(qtbot):
    events = []
    window = ProbeWindow(events)
    qtbot.addWidget(window)
    window.show()
    entered = Event()
    release = Event()
    result = object()

    def obsolete_probe(*, cancel):
        entered.set()
        assert release.wait(3)
        raise RuntimeError("outdated tool check")

    old = start_capability_probe(window, probe_fn=obsolete_probe)
    try:
        qtbot.waitUntil(entered.is_set)
        start_capability_probe(window, probe_fn=lambda cancel: result)
        qtbot.waitUntil(lambda: ("finished", result) in events)
        assert old._worker.cancel_token.cancelled
        release.set()
        qtbot.waitUntil(lambda: old._worker is None)
        assert [event[0] for event in events] == ["started", "started", "finished"]
    finally:
        release.set()
        window.close()


def test_closed_probe_keeps_pool_alive_until_native_worker_returns(qtbot, monkeypatch):
    events = []
    window = ProbeWindow(events)
    qtbot.addWidget(window)
    window.show()
    entered, release, signal_sent = Event(), Event(), Event()
    original_run = Worker.run

    def run_with_delayed_return(worker):
        original_run(worker)
        signal_sent.set()
        assert release.wait(3)

    monkeypatch.setattr(Worker, 'run', run_with_delayed_return)
    controller = start_capability_probe(window, probe_fn=lambda cancel: entered.set())
    try:
        qtbot.waitUntil(signal_sent.is_set)
        window.close()
        qtbot.wait(10)  # Deliver terminal signal while run() still owns the pool.
        assert controller._worker is not None
        release.set()
        qtbot.waitUntil(lambda: controller._worker is None)
    finally:
        release.set()
        window.close()
