"""One request-driven VTM process, paused at verified picture boundaries.

Only one frame trace is retained on disk. The child truncates it after the next
request, so the parent must finish parsing/persisting before sending that request.
The provider serializes access; this class never starts speculative decoding.
"""
from collections import deque
from pathlib import Path
from queue import Empty, Full, Queue
import os
import re
import subprocess
import tempfile
from threading import Thread
from time import monotonic

from video_analyzer.adapters.vtm.completed_trace import read_completed_frame
from video_analyzer.adapters.vtm.vtmbms import VtmbmsError

_STOP = re.compile(r'^VA_STOP frame=(\d+) poc=(-?\d+) completed=(\d+)\s*$')
_READY = re.compile(r'^VA_BLOCK_READY version=1 frame=(\d+) poc=(-?\d+) completed=(\d+)\s*$')
_ACCESS = re.compile(r'^VA_ACCESS version=1 skipped=(\d+) nal_type=8\s*$')


class BlockSession:
    def __init__(self, decoder, source, channel, number, *, timeout=300, start_frame=0):
        self.timeout = timeout
        self.number = None
        self.initial_number = number
        self.start_frame = start_frame
        self.closed = False
        self._messages = Queue(maxsize=2)
        self._tail = deque(maxlen=64)
        self._protocol_error = False
        self._temporary = tempfile.TemporaryDirectory(prefix='va_vtm_session_')
        self.trace = Path(self._temporary.name) / 'stats.txt'
        argv = [str(decoder), '-b', str(source), '-o', os.devnull,
                f'--TraceFile={self.trace}',
                f'--TraceRule={channel},D_VA_COMPLETE:va_capture==1',
                f'--VAStopAfterFrame={number}', '--VABlockSession=1']
        if start_frame:
            argv.append(f'--VAIdrSkipFrame={start_frame}')
        try:
            self.process = subprocess.Popen(argv, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except BaseException:
            self._temporary.cleanup()
            raise
        self._reader = Thread(target=self._read_output, daemon=True, name='vtm-block-output')
        self._reader.start()

    def _read_output(self):
        stop = None
        access_confirmed = not self.start_frame
        try:
            for raw in iter(lambda: self.process.stdout.readline(16384), b''):
                line = raw.decode('utf-8', 'replace')
                self._tail.append(line)
                access = _ACCESS.fullmatch(line)
                if access:
                    if access_confirmed or int(access[1]) != self.start_frame:
                        self._protocol_error = True
                        return
                    access_confirmed = True
                match = _STOP.fullmatch(line)
                if match:
                    stop = tuple(map(int, match.groups()))
                ready = _READY.fullmatch(line)
                if ready:
                    identity = tuple(map(int, ready.groups()))
                    if stop != identity or not access_confirmed:
                        self._protocol_error = True
                        self._messages.put_nowait(None)
                        return
                    self._messages.put_nowait(identity)
                    stop = None
        except (Full, OSError, ValueError):
            self._protocol_error = True
        finally:
            try:
                self._messages.put_nowait(None)
            except Full:
                pass

    def get(self, number, *, cancel=None, capture_cache=False):
        if self.closed:
            raise VtmbmsError('VTM 块会话已关闭')
        if self.number is not None and number <= self.number:
            raise VtmbmsError('VTM 增量会话不能倒退，需重启或读取缓存')
        try:
            if cancel is not None:
                cancel.raise_if_cancelled()
            if self.number is not None:
                self.process.stdin.write(f'{number}\n'.encode('ascii'))
                self.process.stdin.flush()
            elif number != self.initial_number:
                raise VtmbmsError('VTM 首个请求身份不一致')
            deadline = monotonic() + self.timeout
            while True:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                if self._protocol_error:
                    raise VtmbmsError('VTM 增量块协议无效')
                if monotonic() >= deadline:
                    raise VtmbmsError(f'VTM 块提取超时（{self.timeout:g}s）')
                try:
                    identity = self._messages.get(timeout=.05)
                    break
                except Empty:
                    continue
            if identity is None:
                raise VtmbmsError('VTM 块提取未完成：' + ''.join(self._tail)[-2000:])
            actual, poc, completed = identity
            if actual != number or completed != number + 1:
                raise VtmbmsError('VTM 增量完成终点与请求帧不一致')
            # READY is emitted only after the same finishPicture/conformance
            # boundary as stop mode, with the trace flushed and decoding paused.
            output = f'VA_STOP frame={actual} poc={poc} completed={completed}\n'
            data = read_completed_frame(self.trace, number, clean=True, output=output,
                                        cancel=cancel, capture_cache=capture_cache)
            self.number = number
            return data
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=5)
        finally:
            self._reader.join(timeout=5)
            self.process.stdin.close()
            self.process.stdout.close()
            self._temporary.cleanup()
