"""Real VTM: state reuse must preserve exact requested-frame block data."""
import os
from pathlib import Path
from threading import Timer
import json
import subprocess
import sys

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.adapters.vtm import blockdata as bd, readiness
from video_analyzer.adapters.vtm.block_session import BlockSession

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def native_source():
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', ROOT/'vendor/vvc-samples'))
    source = root/'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not source.is_file() or not bd.available() or not readiness.supports_block_session(bd.find_decoder()):
        pytest.skip('Official sample and incremental VTM backend required')
    return source


def test_forward_requests_decode_once_and_equal_independent_stop_runs(native_source, monkeypatch, tmp_path):
    provider = bd.VtmBlockDataProvider(native_source)
    expected_pocs = (0, 4, 2, 3)
    try:
        for number, poc in zip((0, 1, 2, 4), expected_pocs):
            actual = provider.get_blocks(None, number)
            assert actual.ok and actual.poc == poc
            assert provider.native_launches == 1
            assert provider.last_execution['decoded_frames'] == (2 if number == 4 else 1)
            previous_pid = provider._block_session.process.pid
            # Separate namespace avoids accidentally comparing to the fast
            # result's persistent cache instead of running the old path.
            with monkeypatch.context() as context:
                context.setenv('VIDEO_ANALYZER_TRACE_CACHE_DIR', str(tmp_path/f'baseline-{number}'))
                context.setattr(readiness, 'supports_block_session', lambda *a, **kw:False)
                baseline = bd.VtmBlockDataProvider(native_source)
                try:
                    reference = baseline.get_blocks(None, number)
                    assert reference.ok and reference.poc == actual.poc
                    assert reference.blocks == actual.blocks
                    assert baseline.native_launches == 1
                finally:baseline.close()
            assert provider._block_session.process.pid == previous_pid
        assert provider.get_blocks(None, 0).ok
        assert provider.last_execution['mode'] == 'memory_cache'
    finally:provider.close()


def test_channel_switch_retires_old_context_and_keeps_channels_separate(native_source):
    provider = bd.VtmBlockDataProvider(native_source)
    try:
        coded = provider.get_blocks(None, 0)
        process = provider._block_session.process
        geometry = provider.get_geometry(None, 0)
        assert coded.ok and geometry.ok and coded.poc == geometry.poc
        assert process.poll() is not None and provider.native_launches == 2
        assert provider._block_session.process.poll() is None
    finally:provider.clear_caches()
    assert provider._block_session is None


def test_backward_uncached_request_restarts_instead_of_misidentifying(native_source):
    provider = bd.VtmBlockDataProvider(native_source)
    try:
        first = provider.get_blocks(None, 0)
        assert provider.get_blocks(None, 2).ok
        process = provider._block_session.process
        provider._cache.clear()
        provider._trace_store(bd.find_decoder(), bd.CHANNEL).for_frame(0).discard()
        repeated = provider.get_blocks(None, 0)
        assert repeated.ok and repeated.blocks == first.blocks
        assert process.poll() is not None and provider.native_launches == 2
        assert provider.last_execution['decoded_frames'] == 1
    finally:provider.close()


def test_cancel_native_request_retires_child_and_trace(native_source):
    stream = BlockSession(bd.find_decoder(), native_source, bd.CHANNEL, 4)
    token = CancelToken()
    timer = Timer(.01, token.cancel)
    timer.start()
    try:
        with pytest.raises(Cancelled):stream.get(4, cancel=token)
    finally:
        timer.join()
        stream.close()
    assert stream.process.poll() is not None and not stream.trace.parent.exists()


def test_verified_blocks_remain_usable_when_single_pass_persistence_fails(native_source,monkeypatch):
    from video_analyzer.adapters.vtm.trace_store import TraceStore,TraceCacheError
    def full(*args,**kwargs):raise TraceCacheError('database or disk is full')
    monkeypatch.setattr(TraceStore,'build_completed_frame',full)
    provider=bd.VtmBlockDataProvider(native_source)
    try:
        assert provider.get_blocks(None,0).ok
        assert provider.get_blocks(None,1).ok
        assert provider.native_launches==1 and provider._block_session.process.poll() is None
    finally:provider.close()


def test_gui_cold_jump_and_uncached_backward_restarts_have_real_work(native_source,tmp_path):
    output=tmp_path/'cold.json'
    completed=subprocess.run([sys.executable,str(ROOT/'scripts/benchmark_gui_frames.py'),str(native_source),
        '--runs','1','--frames','4,2,1,3','--cold-start','--require-incremental',
        '--out',str(output)],capture_output=True,text=True,timeout=90)
    assert completed.returncode==0,completed.stdout+completed.stderr
    report=json.loads(output.read_text(encoding='utf-8'))
    assert report['passed'] and report['cold_start']
    row=report['runs'][0]
    assert row['native_launches']==4 and row['native_child_exited']
    native=[r['details']['native_blocks']['native'] for r in row['requests']]
    assert [n['native_launches'] for n in native]==[1,1,1,1,0]
    assert [n['decoded_frames'] for n in native]==[1,5,3,2,2]
    assert row['requests'][1]['details']['cold_start_precondition']['reset_ms']>=0


@pytest.mark.parametrize('compare',[False,True])
def test_gui_frame_benchmark_measures_real_pipeline_and_saves_budget_failure(native_source,tmp_path,compare):
    output=tmp_path/'frames.json'
    command=[sys.executable,str(ROOT/'scripts/benchmark_gui_frames.py'),str(native_source),
        '--runs','1','--frames','0,1,2,1,4','--require-incremental',
        '--max-frame-ms','0.001','--out',str(output)]
    if compare:command.append('--compare-legacy')
    completed=subprocess.run(command,capture_output=True,text=True,timeout=90)
    assert completed.returncode==2,completed.stderr
    report=json.loads(output.read_text(encoding='utf-8'))
    assert not report['passed']
    assert len(report['runs'])==(2 if compare else 1)
    assert all(c['passed'] for c in report['checks'] if not c['name'].endswith(':budget')), json.dumps({
        'failed_checks':[c for c in report['checks'] if not c['passed'] and not c['name'].endswith(':budget')],
        'errors':[{'error':r.get('error'),'stderr':r.get('stderr'),'diagnostic':r.get('diagnostic')} for r in report['runs']]},ensure_ascii=False)
    for row in report['runs']:
        assert not row['error'] and row['native_child_exited']
        assert row['native_launches']==(1 if row['mode']=='incremental' else 4)
        assert [r['frame'] for r in row['requests']]==[0,0,1,2,1,4]
        assert all(r['status']=='painted' and r['details']['displayed_identity']['frame']==r['frame'] for r in row['requests'])
        tasks=[t for r in row['requests'] for t in r['tasks']]
        assert {t['channel'] for t in tasks}=={'frame','blocks','overlay'}
        assert all(t['accepted'] and t['outcome']=='finished' and t['work_ms']>=0 and t['delivery_ms']>=0 for t in tasks)


@pytest.mark.parametrize('frontend', ['widgets', 'quick'])
def test_qp_overlay_forward_navigation_keeps_one_native_context(native_source, qtbot, frontend):
    if frontend == 'widgets':
        from video_analyzer.gui.main_window import MainWindow
        from video_analyzer.models.enums import OverlayKind
        view = MainWindow()
        qtbot.addWidget(view)
        view.show()
        view.open_file(native_source)
        shown = lambda:view._displayed_frame
        navigate = view.goto_frame
    else:
        from video_analyzer.gui.quick.app import QuickBridge, FrameImages
        view = QuickBridge(FrameImages())
        view.open_path(native_source)
        shown = lambda:view._shown
        navigate = view.seek
    try:
        try:
            qtbot.waitUntil(lambda:shown() == 0 and not view.runner.busy, timeout=30000)
        except Exception:
            pytest.fail(f'First frame: shown={shown()}, busy={view.runner.busy}, '
                f'channels={list(view.runner._channels)}, status={view.lbl_mode.text() if frontend=="widgets" else view.status}')
        if frontend == 'widgets':view.overlay_actions[OverlayKind.QP_HEATMAP].setChecked(True)
        else:view.setLayer('qp_heatmap', True)
        qtbot.waitUntil(lambda:not view.runner.busy, timeout=30000)
        provider = view.session._blocks_provider
        assert provider.native_launches == 1
        process = provider._block_session.process
        for number in (1, 2, 3):
            navigate(number)
            qtbot.waitUntil(lambda:shown() == number and not view.runner.busy, timeout=30000)
            assert view.session.cached_blocks(number).ok
            assert provider.native_launches == 1 and provider._block_session.process is process
            if frontend == 'widgets':assert not view.picture._overlay_item.pixmap().isNull()
            else:assert not view.images.get('overlay').isNull()
    finally:
        if frontend == 'widgets':view.close()
        else:view.shutdown()
    assert process.poll() is not None
