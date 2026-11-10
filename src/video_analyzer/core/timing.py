"""Opt-in, nested wall-time spans. No Qt/native imports and no global hooks."""
from contextlib import contextmanager
import sys
from threading import Lock,local,get_ident
from time import perf_counter_ns
from uuid import uuid4


class TimingRecorder:
    def __init__(self,*,started_ns=None,clock=perf_counter_ns,capture_imports=False):
        self._clock=clock
        self.started_ns=clock() if started_ns is None else started_ns
        self.run_id=str(uuid4());self.gui_thread_id=get_ident()
        self.capture_imports=capture_imports
        self._local=local();self._lock=Lock();self._entries=[]

    @contextmanager
    def span(self,label):
        stack=getattr(self._local,'stack',None)
        if stack is None:stack=self._local.stack=[]
        before=set(sys.modules) if self.capture_imports else None
        with self._lock:
            entry=dict(span_id=len(self._entries)+1,parent_id=stack[-1] if stack else None,
                thread_id=get_ident(),label=label,start_ns=self._clock(),end_ns=None,
                state='running',error_type=None,new_imports=())
            self._entries.append(entry)
        stack.append(entry['span_id'])
        state='completed';error_type=None
        try:
            yield
        except BaseException as exc:
            state='failed';error_type=type(exc).__name__
            raise
        finally:
            imports=tuple(sorted(set(sys.modules)-before)) if before is not None else ()
            with self._lock:
                entry.update(end_ns=self._clock(),state=state,error_type=error_type,new_imports=imports)
            stack.pop()

    def snapshot(self):
        with self._lock:
            now=self._clock();entries=[dict(row) for row in self._entries]
        durations={row['span_id']:max(0,(row['end_ns'] if row['end_ns'] is not None else now)-row['start_ns']) for row in entries}
        children={}
        for row in entries:
            if row['parent_id'] is not None:
                children[row['parent_id']]=children.get(row['parent_id'],0)+durations[row['span_id']]
        rows=[]
        for row in entries:
            span_id=row['span_id'];start=row.pop('start_ns');end=row.pop('end_ns')
            row.update(start_ms=(start-self.started_ns)/1e6,
                end_ms=(end-self.started_ns)/1e6 if end is not None else None,
                inclusive_ms=durations[span_id]/1e6,
                exclusive_ms=max(0,durations[span_id]-children.get(span_id,0))/1e6,
                new_imports=list(row['new_imports']))
            rows.append(row)
        return dict(schema_version='1.0',run_id=self.run_id,gui_thread_id=self.gui_thread_id,
            captured_ms=(now-self.started_ns)/1e6,spans=rows,
            note='Wall time includes observer overhead; parent inclusive times contain child times. Independent thread roots can overlap. Import deltas are clues, not CPU attribution.')
