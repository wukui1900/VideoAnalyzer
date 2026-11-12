import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock
import pytest
from video_analyzer.core.index_builder import StreamIndex
from video_analyzer.core.statistics import compute_statistics
from video_analyzer.gui.views.stats_view import StatsView
from video_analyzer.models.enums import FrameType
from video_analyzer.models.frame import FrameIndexEntry


def entries(qp):
    return [FrameIndexEntry(decode_order=i,display_order=i,frame_type=FrameType.P,
        byte_offset=i*100,size_bytes=100,slice_qp=qp) for i in range(3)]


def test_hidden_statistics_coalesce_updates_and_restore_current_marker(qtbot,monkeypatch):
    view=StatsView();qtbot.addWidget(view)
    draw=Mock(wraps=view._plot_sizes);monkeypatch.setattr(view,'_plot_sizes',draw)
    for qp in (10,30):
        rows=entries(qp)
        view.set_data(rows,compute_statistics(StreamIndex(entries=tuple(rows))),codec='av1')
    view.set_current(2)
    assert not view._plots_ready
    draw.assert_not_called()
    view.show();qtbot.waitUntil(lambda:view._plots_ready and not view._plots_dirty)
    draw.assert_called_once_with(rows)
    assert view._marker_size.value()==2 and view._marker_qp.value()==2
    assert 'QIndex' in view.qp_plot.plotItem.titleLabel.text
    view.hide();view.clear()
    assert view._plots_dirty
    view.show();qtbot.waitUntil(lambda:not view._plots_dirty)
    assert not view.size_plot.listDataItems()


def test_empty_visible_statistics_do_not_construct_charts(qtbot):
    view=StatsView();qtbot.addWidget(view);view.show()
    qtbot.wait(20)
    assert not view._plots_ready


def test_repeated_same_size_adaptation_does_not_relayout_docks(qtbot,monkeypatch):
    from video_analyzer.gui.main_window import MainWindow
    window=MainWindow();qtbot.addWidget(window);window.show()
    window.resize(1400,1000);qtbot.wait(50)
    window._set_frame_drawer('compact',automatic=True)
    window._adapt_task_geometry()
    resize=Mock(wraps=window.resizeDocks);raise_dock=Mock(wraps=window.frames_dock.raise_)
    monkeypatch.setattr(window,'resizeDocks',resize);monkeypatch.setattr(window.frames_dock,'raise_',raise_dock)
    for _ in range(5):window._adapt_task_geometry()
    resize.assert_not_called();raise_dock.assert_not_called()
    assert not window.isAnimated()


@pytest.mark.parametrize('probe',[False,True])
def test_fresh_gui_entry_report_does_not_load_native_libraries_or_plots(tmp_path,probe):
    root=Path(__file__).resolve().parents[2]
    output=tmp_path/'startup.json'
    command=[sys.executable,str(root/'scripts/benchmark_gui_startup.py'),'--runs','1','--seconds','.4',
        '--fresh-layout','--output',str(output)]
    if not probe:command.append('--no-probe')
    completed=subprocess.run(command,capture_output=True,text=True,timeout=30,cwd=root)
    assert completed.returncode==0,completed.stderr
    report=json.loads(output.read_text(encoding='utf-8'));row=report['runs'][0]
    assert row['heartbeat_samples']>0 and row['milestones_ms']['first_window_paint']>0
    assert not row['pyqtgraph_loaded'] and not row['stats_plots_created']
    assert not row['pyav_loaded'] and not row['libde265_loaded']
    assert row['capability_probe_module']==('video_analyzer.adapters.probe_process' if probe else None)
    assert row['executable']==sys.executable and row['package_from_checkout']
    assert row['module_paths']['video_analyzer.gui.views.decode_flow'] is None
    assert row['deferred_panels_at_sample_start']=={'_syntax_host':False,'_flow_host':False}
    spans=row['startup_timing']['spans']
    assert len([span for span in spans if span['label'].startswith('tabify:')])==11
    assert {'application.construct','_build_docks'}<={span['label'] for span in spans}
    assert not {'panel:SyntaxTreePanel','panel:DecodeFlowPanel'} & {span['label'] for span in spans}
    assert type(row['checkout_dirty']) is bool
    for span in spans:
        if span['state']=='completed':assert 0<=span['exclusive_ms']<=span['inclusive_ms']
    if probe:
        span=next(span for span in spans if span['label']=='probe.run')
        assert span['parent_id'] is None and span['thread_id']!=row['startup_timing']['gui_thread_id']


@pytest.mark.parametrize('budget,exit_code',[(None,0),('0.001',2)])
def test_benchmark_exercises_first_and_repeated_panel_open(tmp_path,budget,exit_code):
    root=Path(__file__).resolve().parents[2]
    output=tmp_path/'panels.json'
    command=[sys.executable,str(root/'scripts/benchmark_gui_startup.py'),
        '--runs','1','--seconds','1','--fresh-layout','--no-probe','--exercise-panels',
        '--output',str(output)]
    if budget:command.extend(['--max-panel-open-ms',budget])
    completed=subprocess.run(command,capture_output=True,text=True,timeout=30,cwd=root)
    assert completed.returncode==exit_code,completed.stderr
    report=json.loads(output.read_text(encoding='utf-8'))
    assert report['passed']==(exit_code==0)
    row=report['runs'][0]
    assert len(row['panel_exercises'])==4
    assert all(r['first_paint_after_request_ms']>0 for r in row['panel_exercises'])
    for label in ('panel:SyntaxTreePanel','panel:DecodeFlowPanel'):
        spans=[s for s in row['startup_timing']['spans'] if s['label']==label]
        assert len(spans)==1
        assert spans[0]['thread_id']==row['startup_timing']['gui_thread_id']
