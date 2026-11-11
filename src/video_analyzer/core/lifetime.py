"""Session resource ownership independent of Qt and native decoder locks."""
from contextlib import contextmanager, nullcontext
from functools import wraps
from inspect import isgeneratorfunction
from threading import Condition, Lock, local


class SessionClosedError(RuntimeError):
    pass


class Reservation:
    """Reserved before queueing; released by the worker, independent of GUI signals."""
    def __init__(self, owner):
        self.owner = owner
        self._released = False
        self._active = 0
        self._dropped = False
        self._lock = Lock()

    @contextmanager
    def activate(self):
        with self._lock:
            if self._released:raise SessionClosedError('会话资源引用已经释放')
            self._active += 1
        depth = getattr(self.owner._local, 'depth', 0)
        self.owner._local.depth = depth + 1
        try:
            yield
        finally:
            self.owner._local.depth = depth
            with self._lock:self._active -= 1
            self._drop_if_ready()

    def release(self):
        with self._lock:
            self._released = True
        self._drop_if_ready()

    def _drop_if_ready(self):
        with self._lock:
            if not self._released or self._active or self._dropped:return
            self._dropped = True
        with self.owner._condition:
            self.owner._users -= 1
            self.owner._condition.notify_all()

    def __del__(self):
        self.release()  # also covers an abandoned worker before it is submitted


class SessionLifetime:
    def __init__(self):
        self._condition = Condition()
        self._close_lock = Lock()
        self._local = local()
        self._users = 0
        self.closing = False
        self.closed = False

    def reserve(self):
        with self._condition:
            if self.closed or self.closing and not getattr(self._local, 'depth', 0):
                raise SessionClosedError('分析会话正在关闭或已关闭，不能开始新的操作')
            self._users += 1
        return Reservation(self)

    @contextmanager
    def lease(self):
        if getattr(self._local, 'depth', 0):
            yield
            return
        token = self.reserve()
        try:
            with token.activate():yield
        finally:token.release()

    def close(self, cleanup):
        if getattr(self._local, 'depth', 0):
            raise RuntimeError('不能在持有会话资源的操作内部关闭会话')
        with self._close_lock:
            with self._condition:
                if self.closed:return
                self.closing = True
                while self._users:self._condition.wait()
            # A failed cleanup stays retired and can be retried by close().
            cleanup()
            with self._condition:self.closed = True


def session_operation(fn):
    """Keep resources for the complete operation, including generator consumption."""
    def context(session):
        lease = getattr(session, 'lease', None)
        return lease() if lease is not None else nullcontext()  # structural test doubles
    if isgeneratorfunction(fn):
        @wraps(fn)
        def generate(session, *args, **kwargs):
            with context(session):yield from fn(session, *args, **kwargs)
        return generate
    @wraps(fn)
    def call(session, *args, **kwargs):
        with context(session):return fn(session, *args, **kwargs)
    return call
