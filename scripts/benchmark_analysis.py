#!/usr/bin/env python3
"""Reproducible phase timings and sampled process-tree memory/owned temp-disk peaks.

A fresh session is used, OS caches are not flushed. Linux /proc measurements are
sampled rather than hard memory limits; unsupported hosts report null, never zero.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import tempfile
import threading
import time

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.core.session import AnalysisSession


def process_tree_rss():
    if not Path('/proc/self/status').exists():
        return None
    pending, seen, parent, children = [os.getpid()], set(), None, 0
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        try:
            text = Path(f'/proc/{pid}/status').read_text()
            rss = next(int(line.split()[1])*1024 for line in text.splitlines() if line.startswith('VmRSS:'))
            if pid == os.getpid():
                parent = rss
            else:
                children += rss
            pending.extend(map(int, Path(f'/proc/{pid}/task/{pid}/children').read_text().split()))
        except (OSError, StopIteration, ValueError):
            continue
    return (parent, children, parent + children) if parent is not None else None


class Sampler:
    def __init__(self, root):
        self.root = Path(root)
        self.stop_event = threading.Event()
        self.peak = dict(parent_rss_bytes=None, children_rss_bytes=None, tree_rss_bytes=None,
                         owned_temp_disk_bytes=0)

    def sample(self):
        rss = process_tree_rss()
        if rss is not None:
            for key, value in zip(('parent_rss_bytes', 'children_rss_bytes', 'tree_rss_bytes'), rss):
                self.peak[key] = max(self.peak[key] or 0, value)
        total = 0
        for path in self.root.rglob('*'):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                pass
        self.peak['owned_temp_disk_bytes'] = max(self.peak['owned_temp_disk_bytes'], total)

    def run(self):
        while not self.stop_event.wait(.02):
            self.sample()

    def start(self):
        self.sample()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def finish(self):
        self.stop_event.set()
        self.thread.join()
        self.sample()
        return self.peak


@contextmanager
def count_native_launches():
    from video_analyzer.adapters.ffmpeg import runner
    original = runner.subprocess.Popen
    launches = []
    def popen(argv, *args, **kwargs):
        process = original(argv, *args, **kwargs)
        if (Path(str(argv[0])).stem == 'DecoderApp' and
            any(str(arg).startswith('--TraceFile=') and 'stages.txt' in str(arg) for arg in argv)):
            launches.append(process.pid)
        return process
    runner.subprocess.Popen = popen
    try:
        yield launches
    finally:
        runner.subprocess.Popen = original


def benchmark(source, *, stage='reconstruction', cancel_after=.05):
    phases = []
    report = dict(source=str(Path(source).resolve()), source_bytes=Path(source).stat().st_size,
        platform=platform.platform(), python=platform.python_version(), cpu=platform.processor(),
        logical_cpus=os.cpu_count(), session='fresh', os_cache='not_flushed', stage=stage,
        memory_method='Linux /proc, sampled 20ms; other platforms null',
        persistent_block_cache='isolated_empty_before_session',
        persistent_stage_cache='isolated_empty_before_session',
        disk_method='Only temporary files owned by this benchmark; sampled 20ms', phases=phases)
    with tempfile.TemporaryDirectory(prefix='va-benchmark-') as owned:
        previous = tempfile.tempdir
        tempfile.tempdir = owned
        previous_cache = os.environ.get('VIDEO_ANALYZER_TRACE_CACHE_DIR')
        os.environ['VIDEO_ANALYZER_TRACE_CACHE_DIR'] = str(Path(owned)/'block-cache')
        previous_stage_cache = os.environ.get('VIDEO_ANALYZER_STAGE_CACHE_DIR')
        stage_root = Path(owned)/'stage-cache'
        os.environ['VIDEO_ANALYZER_STAGE_CACHE_DIR'] = str(stage_root)
        session = None
        reopened = None
        try:
            with count_native_launches() as launches:
                def measure(name, operation):
                    sampler = Sampler(owned)
                    before = len(launches)
                    sampler.start()
                    start = time.perf_counter()
                    try:
                        result = operation()
                    finally:
                        elapsed = time.perf_counter()-start
                        peak = sampler.finish()
                    row = dict(phase=name, elapsed_seconds=round(elapsed, 6),
                               native_stage_launches=len(launches)-before, sampled_peak=peak)
                    if hasattr(result, 'availability'):
                        row.update(availability=result.availability.value,
                                   reason=getattr(result, 'error_zh', '') or getattr(result, 'unavailable_reason_zh', ''))
                    if hasattr(result, 'availability') and result.ok and 'stage' in name and session is not None:
                        row['stage_execution'] = dict(session._stage_last)
                    phases.append(row)
                    return result
                session = measure('open_and_extract', lambda: AnalysisSession.open(Path(source)))
                measure('initial_index', session.build_index)
                report.update(codec=session.track.codec, frame_count=session.frame_count,
                              initial_index_light=session.index.is_light)
                first = measure('first_pixels', lambda: session.frame(0))
                report.update(width=first.width, height=first.height, bit_depth=first.bit_depth,
                              pixel_format=first.pixel_format)
                measure('next_pixels', lambda: session.frame(min(1, session.frame_count-1)))
                measure('back_pixels', lambda: session.frame(0))
                measure('far_pixels', lambda: session.frame(session.frame_count-1))
                measure('back_pixels_after_far', lambda: session.frame(0))
                if session.index.is_light:
                    measure('full_index_for_analysis', session.ensure_full_index)
                measure('first_blocks', lambda: session.blocks(0))
                measure('warm_blocks', lambda: session.blocks(0))
                if session.track.codec == 'vvc':
                    measure('first_stage', lambda: session.stage_frame(0, stage))
                    measure('warm_stage', lambda: session.stage_frame(0, stage))
                    if session.frame_count > 1:
                        measure('next_stage', lambda: session.stage_frame(1, stage))
                        session._stage_cache.clear()
                        measure('back_stage_after_eviction', lambda: session.stage_frame(0, stage))
                        reopened = measure('reopen_for_persistent_cache', lambda: AnalysisSession.open(Path(source)))
                        measure('reopened_index', reopened.build_index)
                        if reopened.index.is_light:
                            measure('reopened_full_index', reopened.ensure_full_index)
                        measure('reopened_pixels_for_validation', lambda: reopened.frame(0))
                        measure('reopened_stage', lambda: reopened.stage_frame(0, stage))
                        phases[-1]['stage_execution'] = dict(reopened._stage_last)
                        reopened.clear_caches()
                        reopened = None
                        # Warm only final pixels; remove our own stage archives so
                        # the cancellation measurement really starts native work.
                        target = session.frame_count-1
                        measure('prepare_cancellation_pixels', lambda: session.frame(target))
                        session._stage_cache.clear()
                        for path in stage_root.glob('*.vastage'):
                            path.unlink()
                        def cancel_stage():
                            token = CancelToken()
                            outcome = {}
                            entered = threading.Event()
                            def work():
                                entered.set()
                                try:
                                    frame = session.stage_frame(target, stage, cancel=token)
                                    outcome['result'] = frame.availability.value
                                except Cancelled:
                                    outcome['result'] = 'cancelled'
                                except Exception as exc:
                                    outcome['result'] = 'error'
                                    outcome['error'] = str(exc)
                            thread = threading.Thread(target=work)
                            thread.start()
                            entered.wait(1)
                            time.sleep(cancel_after)
                            start = time.perf_counter()
                            token.cancel()
                            thread.join(10)
                            outcome.update(request_to_worker_exit_seconds=round(time.perf_counter()-start, 6),
                                           worker_exited=not thread.is_alive(), requested_after_seconds=cancel_after)
                            if thread.is_alive():
                                raise RuntimeError('Cancelled stage worker failed to terminate within 10 seconds')
                            report['cancellation'] = outcome
                        measure('cancel_uncached_stage', cancel_stage)
                else:
                    report['stage_limitation'] = 'Intermediate stages are currently VVC-only'
                report['cache_summary'] = session.cache_summary_zh()
                report['stage_cache_metrics'] = dict(session._stage_metrics)
        finally:
            if session is not None:
                session.clear_caches()
            if reopened is not None:
                reopened.clear_caches()
            tempfile.tempdir = previous
            if previous_cache is None:
                os.environ.pop('VIDEO_ANALYZER_TRACE_CACHE_DIR', None)
            else:
                os.environ['VIDEO_ANALYZER_TRACE_CACHE_DIR'] = previous_cache
            if previous_stage_cache is None:
                os.environ.pop('VIDEO_ANALYZER_STAGE_CACHE_DIR', None)
            else:
                os.environ['VIDEO_ANALYZER_STAGE_CACHE_DIR'] = previous_stage_cache
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stage', default='reconstruction', choices=('prediction', 'residual', 'reconstruction', 'pre_loop', 'deblocking', 'sao', 'alf'))
    args = parser.parse_args()
    result = benchmark(args.source, stage=args.stage)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(dict(report=str(args.out), frames=result['frame_count'], phases=len(result['phases'])), ensure_ascii=False))


if __name__ == '__main__':
    main()
