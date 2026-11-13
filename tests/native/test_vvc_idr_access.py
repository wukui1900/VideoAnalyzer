"""Verified IDR skip must equal full-prefix reconstruction, including repeats."""
from dataclasses import replace
import os
from pathlib import Path
from threading import Timer

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.adapters.vtm import blockdata as bd, readiness
from video_analyzer.adapters.vtm.access import IdrAccessPlan
from video_analyzer.core.session import AnalysisSession

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def indexed_source(tmp_path):
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', ROOT/'vendor/vvc-samples'))
    original = root/'APSLMCS_D_Dolby_1/APSLMCS_D_Dolby_1.bit'
    if not original.is_file() or not bd.available() or not readiness.supports_idr_access(bd.find_decoder()):
        pytest.skip('Official LMCS sample and IDR-access VTM required')
    # Derived test input, not a new official conformance stream. Preserve every
    # original byte: repeated SPS/PPS/APS and repeated POCs exercise domain binding.
    path = tmp_path/'three-idr-domains.266'
    path.write_bytes(original.read_bytes()*3)
    session = AnalysisSession.open(path)
    try:
        session.build_index()
        plan = IdrAccessPlan.from_index(session.index)
        assert session.index.frame_count == 96 and plan.anchors == (0, 32, 64)
        yield session.es.data_path, plan
    finally:
        session.close()


@pytest.mark.parametrize('channel', [bd.CHANNEL, bd.CHANNEL_ALL])
def test_idr_forward_and_uncached_backward_equal_full_prefix(indexed_source, channel, monkeypatch, tmp_path):
    path, plan = indexed_source
    fast = bd.VtmBlockDataProvider(path, access_plan=plan)
    full = bd.VtmBlockDataProvider(path)
    counts = []
    try:
        for number, start, decoded in ((64,64,1), (65,64,1), (48,32,17), (49,32,1)):
            actual = fast._extract(number, channel=channel)
            with monkeypatch.context() as context:
                context.setenv('VIDEO_ANALYZER_TRACE_CACHE_DIR', str(tmp_path/'reference'))
                expected = full._extract(number, channel=channel)
            assert actual.ok and expected.ok
            assert actual.poc == expected.poc == plan.pocs[number]
            assert actual.frame_decode_order == expected.frame_decode_order == number
            assert actual.blocks == expected.blocks
            if channel == bd.CHANNEL:
                assert fast._chroma_cache.get(number) == full._chroma_cache.get(number)
            assert fast.last_execution['start_frame'] == start
            assert fast.last_execution['completed_native_frame'] == number-start
            assert fast.last_execution['decoded_frames'] == decoded
            counts.append(full.last_execution['decoded_frames'])
        assert fast.native_launches == full.native_launches == 2
        assert sum(counts) == 116  # full prefixes, not a cached reference
    finally:
        fast.close(); full.close()


def test_fast_cache_reopens_under_global_ordinal_without_access_plan(indexed_source):
    path, plan = indexed_source
    fast = bd.VtmBlockDataProvider(path, access_plan=plan)
    try:
        expected = fast.get_blocks(None,64)
        assert expected.ok and fast.last_execution['cache_persisted']
    finally:fast.close()
    reopened = bd.VtmBlockDataProvider(path)
    try:
        actual = reopened.get_blocks(None,64)
        assert actual == expected and reopened.native_launches == 0
        assert reopened.last_execution['mode'] == 'frame_disk_cache'
    finally:reopened.close()


def test_older_backend_keeps_full_prefix_fallback(indexed_source, monkeypatch):
    path, plan = indexed_source
    monkeypatch.setattr(readiness,'supports_idr_access',lambda *a,**kw:False)
    provider = bd.VtmBlockDataProvider(path, access_plan=plan)
    try:
        assert provider.get_blocks(None,32).ok
        assert provider.last_execution['decoded_frames'] == 33
        assert provider.last_execution['start_frame'] == 0
    finally:provider.close()


def test_poc_mismatch_retires_child_before_cache_publication(indexed_source):
    path, plan = indexed_source
    wrong = replace(plan,pocs=(*plan.pocs[:64],9999,*plan.pocs[65:]))
    provider = bd.VtmBlockDataProvider(path,access_plan=wrong)
    try:
        assert not provider.get_blocks(None,64).ok
        assert provider._block_session is None
        store = provider._trace_store(bd.find_decoder(),bd.CHANNEL).for_frame(64)
        assert store.load(0) is None
    finally:provider.close()


def test_cancel_idr_preroll_retires_context(indexed_source):
    path, plan = indexed_source
    provider = bd.VtmBlockDataProvider(path,access_plan=plan)
    token = CancelToken(); timer = Timer(.01,token.cancel)
    timer.start()
    try:
        with pytest.raises(Cancelled):provider.get_blocks(None,95,cancel=token)
        assert provider._block_session is None or provider._block_session.closed
        assert provider._trace_store(bd.find_decoder(),bd.CHANNEL).for_frame(95).load(0) is None
    finally:
        timer.join(); provider.close()


def test_native_rejects_wrong_anchor_even_when_next_idr_has_the_same_poc(indexed_source):
    from video_analyzer.adapters.vtm.block_session import BlockSession
    from video_analyzer.adapters.vtm.vtmbms import VtmbmsError
    path, _ = indexed_source
    # At 33 the source has a B picture; VTM can discard until IDR 64 (also
    # POC 0). The access handshake must reject this apparent POC match.
    stream=BlockSession(bd.find_decoder(),path,bd.CHANNEL,0,start_frame=33)
    try:
        with pytest.raises(VtmbmsError):stream.get(0)
        assert stream.closed and stream.process.poll() is not None
    finally:stream.close()


def test_gui_cold_idr_jump_reports_global_identity_and_local_work(indexed_source,tmp_path):
    import json
    import subprocess
    import sys
    path, _ = indexed_source
    output=tmp_path/'idr-gui.json'
    result=subprocess.run([sys.executable,str(ROOT/'scripts/benchmark_gui_frames.py'),str(path),
        '--runs','1','--cold-start','--frames','64,65,48,49','--require-incremental','--out',str(output)],
        capture_output=True,text=True,timeout=90)
    assert result.returncode==0,result.stdout+result.stderr
    report=json.loads(output.read_text())
    assert report['passed']
    rows=report['runs'][0]['requests']
    native=[row['details']['native_blocks']['native'] for row in rows]
    assert [row['frame'] for row in rows]==[0,64,65,48,49]
    assert [row['decoded_frames'] for row in native]==[1,1,1,17,1]
    assert [row['native_launches'] for row in native]==[1,1,0,1,0]
    assert [row.get('start_frame') for row in native]==[0,64,64,32,32]


def test_adjacent_idr_reuses_warm_context_but_far_idr_restarts(indexed_source):
    path,plan=indexed_source
    provider=bd.VtmBlockDataProvider(path,access_plan=plan)
    try:
        assert provider.get_blocks(None,31).ok
        previous=provider._block_session.process
        assert provider.get_blocks(None,32).ok
        assert provider._block_session.process.pid==previous.pid
        assert provider.last_execution['decoded_frames']==1
        assert provider.last_execution['start_frame']==0
        assert provider.get_blocks(None,64).ok
        assert previous.poll() is not None
        assert provider.last_execution['start_frame']==64
        assert provider.last_execution['decoded_frames']==1
    finally:provider.close()


def test_parameter_sets_before_anchor_remain_available(indexed_source,tmp_path,monkeypatch):
    from video_analyzer.syntax.nal_scanner import scan
    path,_=indexed_source
    data=path.read_bytes(); nals=scan(data,codec='vvc'); unit=len(data)//3
    # Remove only repeated SPS/PPS; keep the first definitions and all APS/SEI.
    # Starting a separate file at IDR 64 would now lack required parameter sets.
    output=tmp_path/'inherited-parameters.266'
    output.write_bytes(b''.join(data[n.start_code_offset:(nals[i+1].start_code_offset if i+1<len(nals) else len(data))]
        for i,n in enumerate(nals) if not (n.start_code_offset>=unit and n.nal_type in (15,16))))
    session=AnalysisSession.open(output)
    full=None
    try:
        session.build_index()
        assert IdrAccessPlan.from_index(session.index).anchors==(0,32,64)
        actual=session.blocks(64)
        assert actual.ok and session._blocks_provider.last_execution['decoded_frames']==1
        with monkeypatch.context() as context:
            context.setenv('VIDEO_ANALYZER_TRACE_CACHE_DIR',str(tmp_path/'inherited-reference'))
            full=bd.VtmBlockDataProvider(session.es.data_path)
            expected=full.get_blocks(None,64)
        assert expected.ok and actual.blocks==expected.blocks
        assert full.last_execution['decoded_frames']==65
    finally:
        if full:full.close()
        session.close()
