#!/usr/bin/env python3
"""Measure real Widgets QP navigation in fresh processes and isolated caches.

Qt Paint events are measured, not GPU presentation. No OS cache flushing.
"""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile
import time


def write_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.va-frame-benchmark-')
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def run_child(command, timeout, *, env=None):
    """A wedged GUI must not leave its native decoder descendants running."""
    def stop_tree(proc):
        if os.name == 'nt':
            subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],
                capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            try:os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:pass
        if proc.poll() is None:proc.kill()

    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            start_new_session=os.name != 'nt', creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
        expired = False
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            expired = True
            stop_tree(proc)
            stdout, stderr = proc.communicate(timeout=15)
        except BaseException:
            stop_tree(proc)
            raise
        return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr), expired


def sample(args):
    import video_analyzer
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import QEvent, QObject, QTimer, Qt, qVersion
    from PySide6.QtWidgets import QApplication
    from video_analyzer.adapters.vtm.blockdata import find_decoder
    from video_analyzer.adapters.vtm import readiness
    from video_analyzer.adapters.vtm.trace_store import fingerprint
    from video_analyzer.core.frame_timing import FrameTimeline
    from video_analyzer.gui.main_window import MainWindow
    from video_analyzer.models.enums import OverlayKind

    decoder = find_decoder()
    incremental = readiness.supports_block_session(decoder)
    if args.require_incremental and not incremental:
        raise ValueError('VTM incremental block session required; rebuild DecoderApp')
    if args.mode == 'legacy-stop':
        readiness.supports_block_session = lambda *a, **kw: False
    package_path = Path(video_analyzer.__file__).resolve()
    report = dict(system=platform.system(), release=platform.release(), python=platform.python_version(),
        executable=sys.executable, prefix=sys.prefix, qt_version=qVersion(), pyside_version=pyside_version,
        package_path=str(package_path),
        package_from_checkout=package_path.is_relative_to(Path(__file__).resolve().parents[1]/'src'),
        decoder=str(decoder.resolve()), decoder_sha256=fingerprint(decoder),
        source=str(args.source.resolve()), source_sha256=fingerprint(args.source),
        incremental_backend=incremental, mode=args.mode, cold_start=args.cold_start, error=None)
    app = QApplication([])
    timeline = FrameTimeline(max_requests=len(args.frames)+8)
    window = MainWindow(frame_timing=timeline)
    # This scenario isolates explicit QP requests; speculative thumbnail work
    # and persisted personal layouts are separate scenarios.
    window._schedule_previews = lambda: None
    window._save_preferences = lambda: None

    class Monitor(QObject):
        def __init__(self):
            super().__init__(app)
            self.finished = False
            self.opening = True
            self.next_frame = 0
            self.started = self.last = time.perf_counter()
            self.gaps = []
            self.heartbeat = QTimer(self)
            self.heartbeat.setInterval(50)
            self.heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
            self.heartbeat.timeout.connect(self.tick)
            self.poller = QTimer(self)
            self.poller.setInterval(20)
            self.poller.timeout.connect(self.poll)
            self.deadline = QTimer(self)
            self.deadline.setSingleShot(True)
            self.deadline.timeout.connect(lambda: self.finish('step_timeout'))
            window.picture.viewport().installEventFilter(self)

        def tick(self):
            now = time.perf_counter()
            self.gaps.append((now-self.last)*1000)
            self.last = now

        def eventFilter(self, watched, event):
            trace = window._active_frame_trace
            if self.finished or trace is None or event.type() != QEvent.Type.Paint:
                return False
            row = trace.snapshot()
            if row['status'] != 'pending' or not {'pixels.published','overlay.published'} <= row['events'].keys():
                return False
            blocks = window._visible_blocks
            frame = row['frame']
            if (window._displayed_frame != frame or window.state.current_frame != frame or
                    window.picture._base_item.pixmap().isNull() or
                    window.picture._overlay_item.pixmap().isNull() or blocks is None or not blocks.ok):
                return False
            expected = window.session.index.entry(frame).poc
            if blocks.frame_decode_order != frame or blocks.poc != expected:
                self.finish('displayed_block_identity_mismatch')
                return False
            trace.detail('displayed_identity', dict(frame=frame, expected_poc=expected, block_poc=blocks.poc))
            trace.mark('viewport.paint_event')
            trace.finish('painted')
            if self.opening:
                report.setdefault('open_to_first_paint_ms', (time.perf_counter()-self.started)*1000)
            return False

        def start(self):
            window.show()
            self.started = self.last = time.perf_counter()
            self.heartbeat.start()
            self.poller.start()
            self.deadline.start(round(args.timeout*1000))
            window.overlay_actions[OverlayKind.QP_HEATMAP].setChecked(True)
            window.open_file(args.source)

        def poll(self):
            if self.finished or window.runner.busy:
                return
            trace = window._active_frame_trace
            if trace is None:
                self.finish('open_failed: '+window.lbl_mode.text())
                return
            row = trace.snapshot()
            if row['status'] != 'painted':
                if any(t['accepted'] and t['outcome'] != 'finished' for t in row['tasks']):
                    self.finish('request_failed: '+window.lbl_mode.text())
                elif not window.samples_panel.frame or not window.samples_panel.frame.ok or row['details'].get('overlay_available') is False:
                    self.finish('pixels_or_overlay_unavailable: '+window.lbl_mode.text())
                return
            if self.opening:
                self.opening = False
                if window.session.track.codec != 'vvc':
                    self.finish('This scenario requires VVC input')
                    return
                if any(not 0 <= n < window.session.frame_count for n in args.frames):
                    self.finish('Requested frame out of range')
                    return
                report.update(frame_count=window.session.frame_count,
                    width=window.samples_panel.frame.width, height=window.samples_panel.frame.height,
                    bit_depth=window.samples_panel.frame.bit_depth)
            if self.next_frame >= len(args.frames):
                self.finish()
                return
            number = args.frames[self.next_frame]
            reset_ms = None
            if args.cold_start and self.next_frame == 0:
                # Preconditions for an actual cold decode after opening/indexing:
                # close DPB/pixel contexts, drop all runtime snapshots and use
                # a fresh private disk namespace. No personal caches are touched.
                started = time.perf_counter()
                try:
                    window.session.clear_caches()
                    window._image_cache.clear();window._overlay_cache.clear()
                    window._reset_block_requests()
                    os.environ['VIDEO_ANALYZER_TRACE_CACHE_DIR'] = str(Path(owned)/'cold-blocks')
                    os.environ['VIDEO_ANALYZER_STAGE_CACHE_DIR'] = str(Path(owned)/'cold-stages')
                except Exception as exc:
                    self.finish('cold_start_preparation_failed: '+str(exc))
                    return
                reset_ms = (time.perf_counter()-started)*1000
            self.next_frame += 1
            self.deadline.start(round(args.timeout*1000))
            window.goto_frame(number)
            if reset_ms is not None:
                window._active_frame_trace.detail('cold_start_precondition',dict(
                    runtime_cleared=True,persistent_namespace_changed=True,reset_ms=reset_ms))

        def finish(self, error=None):
            if self.finished:
                return
            self.finished = True
            for timer in (self.heartbeat, self.poller, self.deadline):timer.stop()
            self.gaps.append((time.perf_counter()-self.last)*1000)
            trace = window._active_frame_trace
            if error and trace is not None:trace.finish('failed')
            provider = getattr(window.session, '_blocks_provider', None)
            native = getattr(provider, '_block_session', None)
            process = native.process if native is not None else None
            if window.session is not None:
                fields=('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')
                try:
                    path=window.session.es.data_path
                    with path.open('rb') as source:
                        fd_stat=os.fstat(source.fileno());path_stat=path.stat()
                    report['stat_api_evidence']=dict(fields=fields,
                        fd=[getattr(fd_stat,k) for k in fields],path=[getattr(path_stat,k) for k in fields],
                        indexed_path_stamp=window.session.index.source_stamp if window.session.index else None)
                except OSError as exc:
                    report['stat_api_evidence']=dict(error=str(exc))
            report.update(error=error, requests=timeline.snapshot(),
                diagnostic=dict(displayed_frame=window._displayed_frame,
                    pending_channels=list(window.runner._channels), status=window.lbl_mode.text()),
                max_heartbeat_gap_ms=max(self.gaps), heartbeat_samples=len(self.gaps)-1,
                qt_platform=app.platformName(), device_pixel_ratio=window.devicePixelRatioF(),
                native_launches=getattr(provider, 'native_launches', None))
            window.close()
            report['native_child_exited'] = process is None or process.poll() is not None
            app.quit()

    monitor = Monitor()
    with tempfile.TemporaryDirectory(prefix='va-gui-frames-') as owned:
        os.environ['VIDEO_ANALYZER_TRACE_CACHE_DIR'] = str(Path(owned)/'blocks')
        os.environ['VIDEO_ANALYZER_STAGE_CACHE_DIR'] = str(Path(owned)/'stages')
        QTimer.singleShot(0, monitor.start)
        app.exec()
    report['requested_frames'] = args.frames
    for command, key in ((['rev-parse','HEAD'],'checkout_commit'), (['status','--porcelain'],'checkout_changes')):
        result = subprocess.run(['git','-C',str(Path(__file__).resolve().parents[1]),*command],
            capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        report[key] = result.stdout.strip() if result.returncode == 0 else None
    write_report(args.out, report)
    return 0


def checks_for(rows, args):
    checks = []
    def check(name, passed, actual=None, limit=None):
        checks.append(dict(name=name, passed=bool(passed), actual_ms=actual, limit_ms=limit))
    for i, row in enumerate(rows):
        prefix = f'run:{i+1}'
        check(prefix+':completed', not row.get('error'))
        check(prefix+':checkout_package', row.get('package_from_checkout'))
        check(prefix+':child_exited', row.get('native_child_exited'))
        requests = row.get('requests', [])
        check(prefix+':request_sequence', [r['frame'] for r in requests] == [0, *args.frames])
        if args.cold_start:
            first=requests[1] if len(requests)>1 else {}
            native=first.get('details',{}).get('native_blocks',{}).get('native',{})
            condition=first.get('details',{}).get('cold_start_precondition',{})
            anchor = native.get('start_frame', 0)
            verified_access = (isinstance(anchor, int) and 0 <= anchor <= args.frames[0] and
                (anchor == 0 or native.get('access_contract') == 'vvc-idr-n-lp-full-source-v1') and
                native.get('completed_native_frame', args.frames[0]) == args.frames[0]-anchor)
            check(prefix+':cold_start',verified_access and condition.get('runtime_cleared') and condition.get('persistent_namespace_changed')
                and native.get('native_launches')==1 and native.get('decoded_frames')==args.frames[0]-anchor+1)
        for r in requests:
            name = prefix+f':request:{r["request_id"]}'
            elapsed = r['events'].get('viewport.paint_event')
            check(name+':paint', r['status']=='painted' and elapsed is not None, elapsed)
            check(name+':identity', r['details'].get('displayed_identity') is not None)
            check(name+':complete_timeline', not r['dropped'] and all(t['ended_ms'] is not None and t['delivered_ms'] is not None for t in r['tasks']))
            if args.max_frame_ms is not None:
                check(name+':budget', elapsed is not None and elapsed <= args.max_frame_ms, elapsed, args.max_frame_ms)
        for field, limit in (('open_to_first_paint_ms',args.max_open_ms), ('max_heartbeat_gap_ms',args.max_heartbeat_gap_ms)):
            if limit is not None:
                value = row.get(field)
                check(prefix+':'+field, value is not None and value <= limit, value, limit)
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--frames', default='0,1,2,3,1,4')
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--timeout', type=float, default=60)
    parser.add_argument('--mode', choices=('incremental','legacy-stop'), default='incremental')
    parser.add_argument('--require-incremental', action='store_true')
    parser.add_argument('--compare-legacy', action='store_true', help='每轮交替运行增量/旧 stop 路径，runs 表示对数')
    parser.add_argument('--cold-start', action='store_true', help='首个导航前清运行时缓存/解码上下文，使用新私有磁盘缓存；随后保持正常请求行为')
    parser.add_argument('--max-frame-ms', type=float)
    parser.add_argument('--max-open-ms', type=float)
    parser.add_argument('--max-heartbeat-gap-ms', type=float)
    parser.add_argument('--out', type=Path, default=Path('artifacts/gui-frames.json'))
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        args.frames = [int(n) for n in args.frames.split(',')]
    except ValueError:parser.error('frames 必须为逗号分隔的解码序号')
    if not 1 <= len(args.frames) <= 64 or min(args.frames) < 0:parser.error('frames 数量须为 1–64，序号非负')
    if not 1 <= args.runs <= 10 or not 1 <= args.timeout <= 120:parser.error('runs 须为 1–10，timeout 须为 1–120')
    for name in ('max_frame_ms','max_open_ms','max_heartbeat_gap_ms'):
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or value <= 0):parser.error('预算必须为有限正数')
    if args.out.suffix.lower() != '.json' or args.out.resolve() == args.source.resolve():parser.error('out 须为 JSON，且不能覆盖输入')
    if args.compare_legacy and args.mode != 'incremental':parser.error('--compare-legacy 需要 --mode incremental')
    if args.child:return sample(args)
    rows = []
    with tempfile.TemporaryDirectory(prefix='va-frame-runs-') as directory:
        for number in range(args.runs):
            modes = ['incremental','legacy-stop'] if args.compare_legacy else [args.mode]
            if args.compare_legacy and number % 2:modes.reverse()
            for mode in modes:
                output = Path(directory)/f'{number}-{mode}.json'
                scratch = Path(directory)/f'{number}-{mode}-temp'
                scratch.mkdir()
                # The parent owns all child temp files even if a hung GUI must
                # be killed before its Python context managers can clean up.
                child_env = dict(os.environ, TMP=str(scratch), TEMP=str(scratch), TMPDIR=str(scratch))
                command = [sys.executable,str(Path(__file__).resolve()),str(args.source.resolve()),
                    '--child','--out',str(output),'--frames',','.join(map(str,args.frames)),
                    '--timeout',str(args.timeout),'--mode',mode]
                if args.require_incremental:command.append('--require-incremental')
                if args.cold_start:command.append('--cold-start')
                result, expired = run_child(command, timeout=args.timeout*(len(args.frames)+2)+60, env=child_env)
                row = json.loads(output.read_text(encoding='utf-8')) if output.exists() else dict(error='child_failed',stderr=result.stderr[-4000:])
                if expired:row['error'] = 'child_timeout'
                elif result.returncode:row['error'] = f'child_exit:{result.returncode}: '+str(row.get('error',''))
                rows.append(row)
    checks = checks_for(rows, args)
    report = dict(schema_version='1.1', report_type='widgets_vvc_frame_benchmark',
        cold_start=args.cold_start,paired_legacy=args.compare_legacy,runs=rows, checks=checks, passed=all(c['passed'] for c in checks),
        note='Fresh processes; isolated block/stage caches; no thumbnail prefetch, saved layout or startup capability probe. VTM readiness preflight occurs before measurement. Cold-start reset excludes indexing and OS caches; its reset_ms is recorded separately, outside request-to-Paint, inside heartbeat sampling. Paint events are not GPU presentation. Overlapping spans/tasks must not be summed.')
    write_report(args.out, report)
    print(f'{args.out}: {"PASS" if report["passed"] else "FAIL"}, {len(rows)} run(s)')
    for c in checks:
        if not c['passed']:print('FAIL',c['name'],c['actual_ms'],c['limit_ms'])
    return 0 if report['passed'] else 2


if __name__ == '__main__':raise SystemExit(main())
