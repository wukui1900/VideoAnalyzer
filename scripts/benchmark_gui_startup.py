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
            return False

        def tick(self):
            now=time.perf_counter();self.gaps.append((now-self.last)*1000);self.last=now

        def start(self):
            self.sample_start=self.last=time.perf_counter();self.cpu_start=time.process_time()
            self.timer.start();self.deadline.start(round(args.seconds*1000))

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


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('artifacts/gui-startup.json'))
    parser.add_argument('--runs',type=int,default=3)
    parser.add_argument('--seconds',type=float,default=5)
    parser.add_argument('--source')
    parser.add_argument('--fresh-layout',action='store_true')
    parser.add_argument('--no-probe',action='store_true')
    parser.add_argument('--child',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args(argv)
    if not 1<=args.runs<=20 or not .2<=args.seconds<=60:parser.error('runs 必须为 1–20，seconds 必须为 0.2–60')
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
            if args.source:command.extend(['--source',args.source])
            subprocess.run(command,check=True,timeout=args.seconds+90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            rows.append(json.loads(output.read_text(encoding='utf-8')))
    report=dict(schema_version='1.1',report_type='widgets_startup_benchmark',runs=rows,
        fresh_layout=args.fresh_layout,probe_enabled=not args.no_probe,source_provided=bool(args.source),
        median_show_ms=statistics.median(row['milestones_ms']['show_requested'] for row in rows),
        note='Fresh Python processes; OS disk/font/DLL caches are not cleared. Diagnostic counters add overhead. CPU is for the GUI process, not probe/tool children. Offscreen results do not validate Windows GPU/DPI.')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    descriptor,temporary=tempfile.mkstemp(dir=args.output.parent,prefix='.va-gui-startup-')
    try:
        with os.fdopen(descriptor,'w',encoding='utf-8') as stream:json.dump(report,stream,ensure_ascii=False,indent=2)
        os.replace(temporary,args.output)
    finally:Path(temporary).unlink(missing_ok=True)
    print(f'{args.output}: median show {report["median_show_ms"]:.1f} ms, {len(rows)} run(s)')
    return 0


if __name__=='__main__':raise SystemExit(main())
