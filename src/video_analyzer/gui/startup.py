"""Show the workbench before checking optional tools, without using analysis workers."""
import weakref

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThreadPool, QTimer, Slot

from video_analyzer.gui.workers import Worker


class BackgroundCapabilityProbe(QObject):
    """One cancellable startup probe, owned independently from the closing window.

    The pool is kept alive until the worker retires. Closing a window signals
    cancellation rather than waiting for a native executable's version command.
    """

    def __init__(self, window, *, probe_fn=None):
        super().__init__(QCoreApplication.instance())
        if probe_fn is None:
            from video_analyzer.adapters.probe_process import probe_in_subprocess
            probe_fn = probe_in_subprocess
        self._window = weakref.ref(window)
        self._probe = probe_fn
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._worker = None
        self._started = False
        self._closed = False
        window.installEventFilter(self)
        window.destroyed.connect(self.cancel)

    def start(self):
        if self._started or self._closed:
            return
        self._started = True
        window = self._window()
        if window is None:
            self.cancel()
            return
        window.capability_probe_started()
        self._worker = Worker(self._probe)
        self._worker.signals.finished.connect(self._finished)
        self._worker.signals.failed.connect(self._failed)
        self._worker.signals.cancelled.connect(self._retire)
        self._pool.start(self._worker)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Close:
            self.cancel()
        return super().eventFilter(watched, event)

    @Slot()
    def cancel(self):
        self._closed = True
        self._window = lambda: None
        if self._worker is not None:
            self._worker.cancel()
        else:
            self.deleteLater()

    @Slot(object)
    def _finished(self, registry):
        window = self._window()
        if not self._closed and window is not None:
            window.capability_probe_finished(registry)
        self._retire()

    @Slot(str)
    def _failed(self, message):
        window = self._window()
        if not self._closed and window is not None:
            window.capability_probe_failed(message)
        self._retire()

    @Slot()
    def _retire(self):
        # A queued terminal signal can arrive before QRunnable.run has returned.
        # Deleting its parent pool at that point races native thread teardown.
        if self._pool.activeThreadCount():
            QTimer.singleShot(1, self._retire)
            return
        self._worker = None
        if self._closed:
            self.deleteLater()


def start_capability_probe(window, *, probe_fn=None):
    previous = getattr(window, "_capability_probe", None)
    if previous is not None and not previous._closed:
        previous.cancel()
    controller = BackgroundCapabilityProbe(window, probe_fn=probe_fn)
    window._capability_probe = controller
    QTimer.singleShot(0, controller.start)
    return controller
