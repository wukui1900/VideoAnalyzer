from threading import Event
from video_analyzer.gui.workers import TaskRunner, Worker


def test_superseded_queued_work_never_enters_expensive_function(qtbot):
    runner = TaskRunner(max_threads=1)
    release, started = Event(), Event()
    def occupy(cancel=None):
        started.set()
        assert release.wait(5)
    runner.submit(Worker(occupy))
    assert started.wait(2)
    calls = []
    try:
        for number in range(20):
            runner.submit(Worker(lambda cancel=None, n=number: calls.append(n)), key='frame')
    finally:
        release.set()
    qtbot.waitUntil(lambda: not runner.busy, timeout=5000)
    assert calls == [19]


def test_resource_cleanup_survives_user_cancellation(qtbot):
    from video_analyzer.gui.workers import CleanupWorker
    runner = TaskRunner(max_threads=1)
    release, started = Event(), Event()
    calls = []
    def occupy(cancel=None):
        started.set()
        assert release.wait(5)
    runner.submit(Worker(occupy))
    assert started.wait(2)
    try:
        runner.submit(CleanupWorker(lambda: calls.append('closed')))
        runner.cancel_current()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not runner.busy, timeout=5000)
    assert calls == ['closed']
