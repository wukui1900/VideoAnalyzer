"""Opt-in, bounded request timelines; never retain images, sessions or Qt objects."""
from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from threading import Lock, get_ident
from time import perf_counter_ns


class FrameTimeline:
    def __init__(self, *, max_requests=128, clock=perf_counter_ns):
        if max_requests < 1:
            raise ValueError('max_requests must be positive')
        self.clock = clock
        self._rows = deque(maxlen=max_requests)
        self._next_id = 0

    def begin(self, frame, **context):
        if self._rows:
            self._rows[-1].supersede()
        self._next_id += 1
        row = FrameTrace(self._next_id, frame, context, self.clock)
        self._rows.append(row)
        return row

    def snapshot(self):
        return [row.snapshot() for row in self._rows]


class FrameTrace:
    def __init__(self, request_id, frame, context, clock):
        self.clock = clock
        self.started = clock()
        self._lock = Lock()
        self._row = dict(request_id=request_id, frame=frame, context=deepcopy(context),
            status='pending', events={}, spans=[], tasks=[], details={}, dropped=0)

    def _ms(self):
        return (self.clock()-self.started)/1e6

    def supersede(self):
        with self._lock:
            if self._row['status'] == 'pending':
                self._row['status'] = 'superseded'

    def mark(self, name):
        with self._lock:
            if name in self._row['events'] or len(self._row['events']) < 32:
                self._row['events'].setdefault(name, self._ms())
            else:
                self._row['dropped'] += 1

    def detail(self, name, value):
        with self._lock:
            if name in self._row['details'] or len(self._row['details']) < 16:
                self._row['details'][name] = deepcopy(value)

    def finish(self, status):
        with self._lock:
            self._row['status'] = status
            self._row['events'].setdefault('finished', self._ms())

    @contextmanager
    def span(self, name):
        span = dict(name=name, start_ms=self._ms(), end_ms=None, thread_id=get_ident(), status='running')
        with self._lock:
            if len(self._row['spans']) < 64:
                self._row['spans'].append(span)
            else:
                self._row['dropped'] += 1
        state = 'completed'
        try:
            yield
        except BaseException:
            state = 'failed'
            raise
        finally:
            with self._lock:
                span.update(end_ms=self._ms(), status=state)

    def task(self, channel):
        row = dict(channel=channel, queued_ms=self._ms(), started_ms=None,
            ended_ms=None, delivered_ms=None, applied_ms=None,
            outcome=None, accepted=None, worker_thread_id=None)
        with self._lock:
            if len(self._row['tasks']) < 64:
                self._row['tasks'].append(row)
            else:
                self._row['dropped'] += 1
        return TaskTrace(self, row)

    def snapshot(self):
        with self._lock:
            result = deepcopy(self._row)
        for row in result['spans']:
            row['duration_ms'] = None if row['end_ms'] is None else row['end_ms']-row['start_ms']
        for task in result['tasks']:
            for name, start, end in (('queue_ms','queued_ms','started_ms'),
                    ('work_ms','started_ms','ended_ms'), ('delivery_ms','ended_ms','delivered_ms'),
                    ('apply_ms','delivered_ms','applied_ms')):
                task[name] = None if task[start] is None or task[end] is None else task[end]-task[start]
        return result


class TaskTrace:
    def __init__(self, trace, row):
        self.trace, self.row = trace, row

    def started(self):
        with self.trace._lock:
            self.row.update(started_ms=self.trace._ms(), worker_thread_id=get_ident())

    def ended(self, outcome):
        with self.trace._lock:
            self.row.update(ended_ms=self.trace._ms(), outcome=outcome)

    def delivered(self, accepted):
        with self.trace._lock:
            self.row.update(delivered_ms=self.trace._ms(), accepted=accepted)

    def applied(self):
        with self.trace._lock:
            self.row.update(applied_ms=self.trace._ms())
