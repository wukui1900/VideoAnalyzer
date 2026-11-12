#!/usr/bin/env python3
"""Measure the real Widgets entry in fresh processes, on the native Qt platform.

Use --fresh-layout to exclude saved preferences, --no-probe to isolate optional
tool checks. Normal launches do not install these event counters/timers.
"""
from __future__ import annotations
import argparse
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from functools import wraps
from inspect import signature


def sample(args):
    started_ns=time.perf_counter_ns();started=started_ns/1e9
    cpu_started=time.process_time();milestones={}
    from video_analyzer.core.timing import TimingRecorder
    timing=TimingRecorder(started_ns=started_ns,capture_imports=True)
    def mark(name):milestones.setdefault(name,(time.perf_counter()-started)*1000)
    with timing.span('imports.qt'):
        from PySide6 import QtWidgets
        from PySide6 import __version__ as qt_binding
        from PySide6.QtCore import QEvent,QObject,QTimer,Qt,qVersion
        from PySide6.QtWidgets import QApplication,QWidget
    mark('qt_imported')
    with timing.span('imports.workbench'):
        from video_analyzer.gui import app as entry,main_window,startup
    mark('workbench_imported')
    original=main_window.MainWindow
    result={};windows=[]

    class MeasuredApplication(QApplication):
        def __init__(self,*a,**kw):
            with timing.span('application.construct'):super().__init__(*a,**kw)

    QtWidgets.QApplication=MeasuredApplication

    class Monitor(QObject):
        def __init__(self,window):
            super().__init__(QApplication.instance())
            self.window=window;self.events={};self.gaps=[];self.finished=False
            self.last=time.perf_counter();self.sample_start=self.last;self.cpu_start=time.process_time()
            self.panel_exercises=[];self.panel_paints={};self.panels_at_start={}
            self.timer=QTimer(self);self.timer.setInterval(50);self.timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.timer.timeout.connect(self.tick)
            self.deadline=QTimer(self);self.deadline.setSingleShot(True)
            self.deadline.setTimerType(Qt.TimerType.PreciseTimer)
            self.deadline.timeout.connect(self.finish)
            QApplication.instance().installEventFilter(self)
            QApplication.instance().aboutToQuit.connect(self.finish)

        def eventFilter(self,watched,event):
            kind=event.type()
            if (kind in (QEvent.Type.Paint,QEvent.Type.Resize,QEvent.Type.LayoutRequest,QEvent.Type.UpdateRequest)
                and isinstance(watched,QWidget) and (watched is self.window or self.window.isAncestorOf(watched))):
                self.events[kind.name]=self.events.get(kind.name,0)+1
                if watched is self.window and kind==QEvent.Type.Paint:mark('first_window_paint')
            if kind == QEvent.Type.Paint and watched in self.panel_paints:
                record, requested = self.panel_paints.pop(watched)
                record['first_paint_after_request_ms'] = (time.perf_counter()-requested)*1000
            return False

        def exercise_panel(self, index=0):
            targets = (('syntax', 'syntax_dock'), ('flow_panel', 'flow_dock'))
            if self.finished or index >= len(targets)*2:
                return
            name, dock_name = targets[index//2]
            dock = getattr(self.window, dock_name)
            if index % 2:
                dock.hide()
            requested = time.perf_counter()
            dock.show();dock.raise_()
            widget = getattr(self.window, name)
            record = dict(panel=name, attempt='repeat' if index % 2 else 'first',
                open_ms=(time.perf_counter()-requested)*1000,
                first_paint_after_request_ms=None)
            self.panel_exercises.append(record)
            self.panel_paints[widget] = (record, requested)
            QTimer.singleShot(100, lambda: self.exercise_panel(index+1))

        def tick(self):
            now=time.perf_counter();self.gaps.append((now-self.last)*1000);self.last=now

        def start(self):
            self.sample_start=self.last=time.perf_counter();self.cpu_start=time.process_time()
            self.panels_at_start = {name: getattr(self.window, name).created_widget is not None
                for name in ('_syntax_host', '_flow_host') if hasattr(self.window, name)}
            self.timer.start();self.deadline.start(round(args.seconds*1000))
            if args.exercise_panels:QTimer.singleShot(150, self.exercise_panel)

        def finish(self):
            if self.finished:return
            self.finished=True;self.timer.stop();self.deadline.stop()
            now=time.perf_counter();cpu=time.process_time()
            gaps=sorted(self.gaps+[(now-self.last)*1000])
            probe=getattr(self.window,'_capability_probe',None)
            result.update(milestones_ms=milestones,total_wall_ms=(now-started)*1000,
                total_process_cpu_ms=(cpu-cpu_started)*1000,
                sample_wall_ms=(now-self.sample_start)*1000,sample_process_cpu_ms=(cpu-self.cpu_start)*1000,
                heartbeat_samples=len(self.gaps),heartbeat_interval_ms=50,
                max_heartbeat_gap_ms=max(gaps),p95_heartbeat_gap_ms=gaps[max(0,math.ceil(len(gaps)*.95)-1)],
                panel_exercises=self.panel_exercises,deferred_panels_at_sample_start=self.panels_at_start,
                events=self.events,qt_platform=QApplication.platformName(),qt_version=qVersion(),pyside_version=qt_binding,
                python=platform.python_version(),system=platform.system(),release=platform.release(),machine=platform.machine(),
                window_size=[self.window.width(),self.window.height()],device_pixel_ratio=self.window.devicePixelRatioF(),
                stats_plots_created=getattr(self.window.stats,'_plots_ready',True),pyqtgraph_loaded='pyqtgraph' in sys.modules,
                pyav_loaded='av' in sys.modules,
                libde265_loaded='video_analyzer.adapters.libde265.bindings' in sys.modules,
                capability_probe_module=probe._probe.__module__ if probe else None,
                capability_probe_pending=self.window._registry_pending,analysis_busy=self.window.runner.busy)
            QApplication.instance().removeEventFilter(self)
            self.window.close()

    class MeasuredWindow(original):
        def __init__(self):
            mark('application_created')
            options={'startup_timing':timing} if 'startup_timing' in signature(original).parameters else {}
            with timing.span('window.construct'):super().__init__(**options)
            mark('window_built')
            windows.append(self)
            self.monitor=Monitor(self)

        def restore_preferences(self):
            with timing.span('window.preferences'):
                if not args.fresh_layout:super().restore_preferences()
            mark('preferences_restored')

        def show(self):
            with timing.span('window.show'):super().show()
            mark('show_requested');self.monitor.start()

    main_window.MainWindow=MeasuredWindow
    if args.no_probe:startup.start_capability_probe=lambda window:None
    else:
        start_probe=startup.start_capability_probe
        def schedule_probe(window):
            with timing.span('probe.schedule'):
                controller=start_probe(window)
                probe=controller._probe
                @wraps(probe)
                def measured_probe(*a,**kw):
                    with timing.span('probe.run'):return probe(*a,**kw)
                controller._probe=measured_probe
                return controller
        startup.start_capability_probe=schedule_probe
    code=entry.main([args.source] if args.source else [])
    result['startup_timing']=timing.snapshot()
    result.update(executable=sys.executable,prefix=sys.prefix,base_prefix=sys.base_prefix,
        module_paths={name:getattr(sys.modules.get(name),'__file__',None) for name in
            ('video_analyzer','video_analyzer.gui.main_window','video_analyzer.models.syntax',
             'video_analyzer.gui.views.syntax_tree','video_analyzer.gui.views.decode_flow','video_analyzer.core.stages')},
        import_hooks=[type(hook).__module__+'.'+type(hook).__qualname__ for hook in sys.meta_path],
        python_flags={name:getattr(sys.flags,name,None) for name in ('isolated','no_site','ignore_environment','safe_path','lazy_imports')})
    root=Path(__file__).resolve().parents[1]
    result['checkout_dirty']=None
    try:
        revision=subprocess.run(['git','-C',str(root),'rev-parse','HEAD'],capture_output=True,text=True,
            timeout=3,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        result['checkout_commit']=revision.stdout.strip() if revision.returncode==0 else None
        changes=subprocess.run(['git','-C',str(root),'status','--porcelain'],capture_output=True,text=True,
            timeout=3,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        result['checkout_dirty']=bool(changes.stdout.strip()) if changes.returncode==0 else None
    except (OSError,subprocess.SubprocessError):result['checkout_commit']=None
    result['checkout_root']=str(root)
    package=Path(result['module_paths']['video_analyzer']).resolve()
    result['package_from_checkout']=package.is_relative_to(root/'src')
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return code


def performance_checks(rows, args):
    checks=[]
    def check(name, actual, limit):
        checks.append(dict(name=name, actual_ms=actual, limit_ms=limit,
            passed=actual is not None and math.isfinite(actual) and (limit is None or actual<=limit)))
    for i,row in enumerate(rows):
        check(f'run:{i+1}:first_window_paint', row['milestones_ms'].get('first_window_paint'), None)
        if args.max_show_ms is not None:
            check(f'run:{i+1}:show',row['milestones_ms']['show_requested'],args.max_show_ms)
        if args.max_heartbeat_gap_ms is not None:
            check(f'run:{i+1}:heartbeat',row['max_heartbeat_gap_ms'],args.max_heartbeat_gap_ms)
        if args.exercise_panels:
            records=row['panel_exercises']
            # Missing exercises/paints must not silently pass a performance gate.
            for panel in ('syntax','flow_panel'):
                for attempt in ('first','repeat'):
                    record=next((r for r in records if r['panel']==panel and r['attempt']==attempt),{})
                    name=f'run:{i+1}:{panel}:{attempt}'
                    check(name+':open',record.get('open_ms'),args.max_panel_open_ms)
                    check(name+':paint',record.get('first_paint_after_request_ms'),args.max_panel_open_ms)
    return checks


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('artifacts/gui-startup.json'))
    parser.add_argument('--runs',type=int,default=3)
    parser.add_argument('--seconds',type=float,default=5)
    parser.add_argument('--source')
    parser.add_argument('--fresh-layout',action='store_true')
    parser.add_argument('--no-probe',action='store_true')
    parser.add_argument('--exercise-panels',action='store_true',help='打开语法与阶段面板各两次，同时采样首次绘制和心跳')
    parser.add_argument('--max-show-ms',type=float,help='每轮 show 请求预算；超限保存报告并返回 2')
    parser.add_argument('--max-heartbeat-gap-ms',type=float,help='每轮最大心跳间隔预算')
    parser.add_argument('--max-panel-open-ms',type=float,help='每次面板同步打开及首次 Paint 预算，需 --exercise-panels')
    parser.add_argument('--child',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args(argv)
    if not 1<=args.runs<=20 or not .2<=args.seconds<=60:parser.error('runs 必须为 1–20，seconds 必须为 0.2–60')
    for name in ('max_show_ms', 'max_heartbeat_gap_ms', 'max_panel_open_ms'):
        value=getattr(args,name)
        if value is not None and (not math.isfinite(value) or value <= 0):parser.error('性能预算必须是有限正数')
    if args.exercise_panels and args.seconds < 1:parser.error('--exercise-panels 需要 --seconds >= 1')
    if args.max_panel_open_ms and not args.exercise_panels:parser.error('--max-panel-open-ms 需要 --exercise-panels')
    if args.output.suffix.lower()!='.json':parser.error('output 必须为 .json')
    if args.source and args.output.resolve()==Path(args.source).resolve():parser.error('报告不能覆盖输入')
    if args.child:return sample(args)
    rows=[]
    with tempfile.TemporaryDirectory(prefix='va-startup-benchmark-') as directory:
        for number in range(args.runs):
            output=Path(directory)/f'{number}.json'
            command=[sys.executable,str(Path(__file__).resolve()),'--child','--output',str(output),'--seconds',str(args.seconds)]
            if args.fresh_layout:command.append('--fresh-layout')
            if args.no_probe:command.append('--no-probe')
            if args.exercise_panels:command.append('--exercise-panels')
            if args.source:command.extend(['--source',args.source])
            subprocess.run(command,check=True,timeout=args.seconds+90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            rows.append(json.loads(output.read_text(encoding='utf-8')))
    report=dict(schema_version='1.2',report_type='widgets_startup_benchmark',runs=rows,
        exercise_panels=args.exercise_panels,fresh_layout=args.fresh_layout,probe_enabled=not args.no_probe,source_provided=bool(args.source),
        median_show_ms=statistics.median(row['milestones_ms']['show_requested'] for row in rows),
        note='Fresh Python processes; OS disk/font/DLL caches are not cleared. Diagnostic counters add overhead. CPU is for the GUI process, not probe/tool children. Offscreen results do not validate Windows GPU/DPI.')
    report['checks']=performance_checks(rows, args)
    report['passed']=all(check['passed'] for check in report['checks'])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    descriptor,temporary=tempfile.mkstemp(dir=args.output.parent,prefix='.va-gui-startup-')
    try:
        with os.fdopen(descriptor,'w',encoding='utf-8') as stream:json.dump(report,stream,ensure_ascii=False,indent=2)
        os.replace(temporary,args.output)
    finally:Path(temporary).unlink(missing_ok=True)
    print(f'{args.output}: median show {report["median_show_ms"]:.1f} ms, {len(rows)} run(s)')
    for check in report['checks']:
        if not check['passed']:
            print(f'FAIL {check["name"]}: {check["actual_ms"]} ms; limit {check["limit_ms"]} ms')
    return 0 if report['passed'] else 2


if __name__=='__main__':raise SystemExit(main())
