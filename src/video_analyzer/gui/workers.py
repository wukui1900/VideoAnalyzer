"""后台任务（T072、FR-042、章程 V.2）。

UI 线程不做重活：索引、解码、逐块提取都走 QThreadPool。
每个任务带 CancelToken，用户点取消能立即响应（SC-010 的 200ms 预算）。
"""

from __future__ import annotations

from threading import Lock
from typing import Any, Callable, Iterator

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot, SIGNAL

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled


class WorkerSignals(QObject):
    """QRunnable 不能直接发信号，故用独立的 QObject 承载。"""

    progress = Signal(object)
    """任意进度对象（如 IndexProgress）。"""
    finished = Signal(object)
    """任务结果。"""
    failed = Signal(str)
    """中文错误信息。"""
    cancelled = Signal()


class Worker(QRunnable):
    """执行一个函数，结果经信号回传。

    :param fn: 接受 ``cancel`` 关键字参数的可调用对象
    """

    def __init__(self, fn: Callable[..., Any], *args, **kwargs) -> None:
        super().__init__()
        self.signals = WorkerSignals()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self.cancel_token = CancelToken()

    @Slot()
    def run(self) -> None:
        try:
            self.cancel_token.raise_if_cancelled()
            result = self._fn(*self._args, cancel=self.cancel_token, **self._kwargs)
        except Cancelled:
            _emit(self.signals.cancelled)
        except Exception as exc:  # noqa: BLE001 — worker 异常必须变成信号
            _emit(self.signals.failed, _message_of(exc))
        else:
            if self.cancel_token.cancelled:
                _emit(self.signals.cancelled)
            else:
                _emit(self.signals.finished, result)

    def cancel(self) -> None:
        self.cancel_token.cancel()


class CleanupWorker(Worker):
    """Resource retirement must run even if a later user action is cancelled."""
    def __init__(self, cleanup):
        super().__init__(lambda cancel=None: cleanup())

    def cancel(self):
        pass


class IterWorker(QRunnable):
    """执行一个生成器，逐项发 progress，结束后发 finished。

    用于索引这类需要进度回报的任务（FR-041）。
    """

    def __init__(
        self,
        fn: Callable[..., Iterator[Any]],
        *args,
        result_getter: Callable[[], Any] | None = None,
        **kwargs,
    ) -> None:
        super().__init__()
        self.signals = WorkerSignals()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._result_getter = result_getter
        self.cancel_token = CancelToken()

    @Slot()
    def run(self) -> None:
        try:
            self.cancel_token.raise_if_cancelled()
            for item in self._fn(*self._args, cancel=self.cancel_token, **self._kwargs):
                _emit(self.signals.progress, item)
        except Cancelled:
            _emit(self.signals.cancelled)
        except Exception as exc:  # noqa: BLE001
            _emit(self.signals.failed, _message_of(exc))
        else:
            if self.cancel_token.cancelled:
                _emit(self.signals.cancelled)
            else:
                result = self._result_getter() if self._result_getter else None
                _emit(self.signals.finished, result)

    def cancel(self) -> None:
        self.cancel_token.cancel()


def _emit(signal, *args) -> None:
    """发信号，若接收方已析构则静默放弃。

    worker 在后台线程跑完时窗口可能已关闭，此时 signals 的 QObject
    已被 Qt 回收，emit 会抛 RuntimeError("Signal source has been deleted")。
    这不是错误 —— 结果没人要了而已。
    """
    try:
        signal.emit(*args)
    except RuntimeError:
        pass


def _message_of(exc: Exception) -> str:
    """取异常的中文信息（本仓库异常都有 message_zh）。"""
    msg = getattr(exc, "message_zh", None)
    if msg:
        return str(msg)
    return f"{type(exc).__name__}: {exc}"


class TaskRunner:
    """任务调度器。跟踪所有未完成任务以便取消与忙闲判定。

    **为何不用 QThreadPool.activeThreadCount()**：它只数「当前正在跑」的
    线程，已排队未启动的任务不计入。而本仓库存在链式提交
    （解码完成 → 预取逐块），于是有个时间窗：前一个任务已结束、
    后一个还在队列里，`activeThreadCount()` 为 0 但活儿没干完。

    调用方（尤其测试的 `waitUntil(not busy)`）会把那一瞬当作全部完成，
    或反过来永远等不到一个「真空档」。故改为自己记账：
    submit 时登记，任务终结（finished/failed/cancelled）时销账。
    """

    def __init__(self, max_threads: int = 2) -> None:
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(max_threads)
        self._background_pool = QThreadPool()
        self._background_pool.setMaxThreadCount(1)
        # Native extraction and rasterization have different resources. A slow
        # obsolete raster must not hold up the next frame's block request.
        self._render_pool = QThreadPool()
        self._render_pool.setMaxThreadCount(1)
        self._pending: set[Worker | IterWorker] = set()
        self._lock = Lock()
        self._channels: dict[str, Worker | IterWorker] = {}

    def submit(self, worker: Worker | IterWorker, *, key: str | None = None) -> None:
        with self._lock:
            if key is not None:
                previous = self._channels.get(key)
                if previous is not None:
                    previous.cancel()
                self._channels[key] = worker
            self._pending.add(worker)

        # 销账必须晚于主线程处理完 finished/failed/cancelled ——
        # 否则又出现一个假空档：worker 线程已算完并销账，但主线程尚未
        # 跑槽函数，链式提交的下一个任务还没登记，busy 短暂为假。
        # 这些信号是跨线程的 AutoConnection，槽在主线程执行，
        # 连接顺序即执行顺序，故此处连的销账槽跑在业务槽之后。
        for sig in (
            worker.signals.finished,
            worker.signals.failed,
            worker.signals.cancelled,
        ):
            sig.connect(lambda *_, w=worker: self._retire(w))

        pool = (self._render_pool if key == 'overlay' else
                self._background_pool if key in ('detail','blocks') else self._pool)
        pool.start(worker)

    def _retire(self, worker: Worker | IterWorker) -> None:
        with self._lock:
            self._pending.discard(worker)
            for key in list(self._channels):
                if self._channels[key] is worker:
                    del self._channels[key]
        # Terminal callbacks capture both this runner and the worker. Leaving
        # them connected retains workers and whole windows until cyclic GC,
        # which may then collect Qt objects during an unrelated decode/index.
        # Business slots were connected first and have already consumed results.
        signals = worker.signals
        try:
            for name, signature in (('finished', 'finished(PyObject)'),
                                    ('failed', 'failed(QString)'),
                                    ('cancelled', 'cancelled()'),
                                    ('progress', 'progress(PyObject)')):
                if signals.receivers(SIGNAL(signature)):
                    getattr(signals, name).disconnect()
        except RuntimeError:
            pass  # The closing window may have already destroyed the sender.
        # Progress closures may also capture their own worker. Inputs are no
        # longer used after a terminal emission, even if run() is just returning.
        worker._fn = None
        worker._args = ()
        worker._kwargs = {}
        if isinstance(worker, IterWorker):
            worker._result_getter = None

    def clear(self) -> None:
        """丢弃全部记账。

        窗口关闭时调用：那之后 signals 的 QObject 被 Qt 回收，
        销账槽不会再执行，记账会永久留有残余。窗口析构有明确时机，
        由调用方在那里清账，比在 runner 内猜信号是否还会到达可靠。
        """
        with self._lock:
            self._pending.clear()
            self._channels.clear()

    def cancel_current(self) -> None:
        """取消所有未完成任务。

        原先只记最后一个 worker，池有 2 个线程时取消不到前一个。
        """
        with self._lock:
            pending = list(self._pending)
        for worker in pending:
            worker.cancel()

    def cancel_key(self, key: str) -> None:
        with self._lock:
            worker = self._channels.get(key)
        if worker is not None:
            worker.cancel()

    @property
    def busy(self) -> bool:
        with self._lock:
            return bool(self._pending)

    def wait(self, timeout_ms: int = 5000) -> bool:
        from time import monotonic
        start = monotonic()
        completed=True
        for pool in (self._pool,self._background_pool,self._render_pool):
            remaining=max(0,timeout_ms-int((monotonic()-start)*1000))
            done=pool.waitForDone(remaining)
            completed=done and completed
        return completed
