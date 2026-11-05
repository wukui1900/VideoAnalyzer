"""Real DecoderApp endpoints, persistence and final-pixel revalidation."""
import os
from pathlib import Path

import numpy as np
import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.adapters.vtm import stages as native
from video_analyzer.adapters.vtm.blockdata import available
from video_analyzer.core.session import AnalysisSession


@pytest.fixture
def sample():
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', Path(__file__).resolve().parents[2]/'vendor/vvc-samples'))
    path = root/'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not path.is_file() or not available():
        pytest.skip('官方 VVC 素材 / VTM 未准备')
    return path


def open_session(path):
    session = AnalysisSession.open(path)
    session.build_index()
    return session


def test_disk_roundtrip_after_memory_eviction_and_reopening_does_not_launch_native(sample, monkeypatch):
    calls = []
    original = native.decode_stages
    def counted(*a, **kw):
        calls.append(a[1])
        return original(*a, **kw)
    monkeypatch.setattr(native, 'decode_stages', counted)
    first = open_session(sample)
    try:
        prediction = first.stage_frame(0,'prediction')
        assert prediction.ok, prediction.error_zh
        assert first._stage_last['endpoint'] == dict(frame=0,poc=0,completed_frames=1)
        assert first.stage_frame(1,'prediction').ok
        assert first._stage_last['endpoint'] == dict(frame=1,poc=4,completed_frames=2)
        first._stage_cache.clear()  # Force the disk path, not the small-frame memory LRU.
        reloaded = first.stage_frame(0,'residual')
        assert reloaded.ok
        assert first._stage_last['origin'] == 'disk'
        assert first._stage_last['final_rechecked']
        assert '重新核对' in first.stage_cache_status_zh(0)
        reopened = open_session(sample)
        try:
            new = reopened.stage_frame(0,'prediction')
            assert new.ok, new.error_zh
            assert all(np.array_equal(a,b) for a,b in zip(new.planes,prediction.planes))
            assert reopened._stage_metrics['disk_hits'] == 1
            assert reopened._stage_metrics['captures'] == 0
            assert all(not p.flags.writeable for p in new.planes)
        finally:
            reopened.clear_caches()
        assert calls == [0,1]
    finally:
        first.clear_caches()


def test_repeated_poc_uses_native_decode_identity_and_stops_at_the_right_picture(sample, tmp_path):
    path = tmp_path/'poc-reset.bit'
    path.write_bytes(sample.read_bytes()*2)
    for number, poc in ((0,0),(5,0),(9,3)):
        info = {}
        frames = native.decode_stages(path,number,poc,signals=True,diagnostics=info)
        assert frames['alf'].ok
        assert frames['residual'].decode_order == number
        assert info['endpoint'] == dict(frame=number,poc=poc,completed_frames=number+1)


def test_cached_final_mismatch_is_discarded_and_recaptured(sample):
    from video_analyzer.adapters.vtm.stage_store import StageStore
    from video_analyzer.adapters.vtm.blockdata import find_decoder
    s = open_session(sample)
    try:
        assert s.stage_frame(0,'prediction').ok
        entry = s.index.entry(0)
        final = s.frame(0)
        store = StageStore.for_frame(s.es.data_path,find_decoder(),0,entry.poc,final,signals=True)
        data = store.load()
        # Structurally valid, internally consistent archive, wrong final output.
        bad = {name:f.model_copy(update={'planes':tuple(p^1 for p in f.planes)}) for name,f in data.items() if name not in ('prediction','residual')}
        bad['prediction'] = bad['reconstruction'].model_copy(update={'sample_domain':'prediction',
            'planes':tuple(p.astype(np.int16) for p in bad['reconstruction'].planes)})
        bad['residual'] = data['residual'].model_copy(update={'planes':tuple(np.zeros_like(p) for p in data['residual'].planes)})
        assert store.save(bad)
        s._stage_cache.clear()
        result = s.stage_frame(0,'prediction')
        assert result.ok, result.error_zh
        assert s._stage_metrics['captures'] == 2 and s._stage_metrics['disk_hits'] == 0
        assert all(np.array_equal(a,b) for a,b in zip(store.load()['alf'].planes,final.planes))
    finally:
        s.clear_caches()


def test_cancelled_complete_capture_is_not_saved_or_retained(sample, monkeypatch):
    from video_analyzer.adapters.vtm.stage_store import stage_cache_root
    s = open_session(sample)
    token = CancelToken()
    original = native.decode_stages
    def cancel_after_capture(*a, **kw):
        data = original(*a, **kw)
        token.cancel()
        return data
    monkeypatch.setattr(native,'decode_stages',cancel_after_capture)
    try:
        with pytest.raises(Cancelled):
            s.stage_frame(0,'prediction',cancel=token)
        assert not list(stage_cache_root().glob('*.vastage'))
        assert len(s._stage_cache) == 0
    finally:
        s.clear_caches()


def test_legacy_backend_and_unwritable_cache_keep_analysis_available(sample, monkeypatch):
    from video_analyzer.adapters.vtm import readiness
    from video_analyzer.adapters.vtm.stage_store import StageStore, stage_cache_root
    s = open_session(sample)
    try:
        monkeypatch.setattr(readiness,'supports_stage_stop',lambda *a, **kw:False)
        assert s.stage_frame(0,'prediction').ok
        assert s._stage_last['bounded'] is False
        assert not list(stage_cache_root().glob('*.vastage'))
        s._stage_cache.clear()
        monkeypatch.setattr(readiness,'supports_stage_stop',lambda *a, **kw:True)
        monkeypatch.setattr(StageStore,'save',lambda *a, **kw:False)
        assert s.stage_frame(0,'residual').ok
        assert s._stage_last['bounded'] is True
        assert s._stage_metrics['writes'] == 0
    finally:
        s.clear_caches()


def test_mutated_input_cannot_reuse_the_memory_snapshot_or_stale_index(sample, tmp_path):
    path = tmp_path/'input.bit'
    path.write_bytes(sample.read_bytes())
    s = open_session(path)
    try:
        assert s.stage_frame(0,'prediction').ok
        with s.es.data_path.open('ab') as stream:
            stream.write(b'changed input')
        result = s.stage_frame(0,'prediction')
        assert not result.ok and '输入已变化' in result.error_zh
        assert s._stage_metrics['captures'] == 1
    finally:
        s.clear_caches()


def test_replaced_backend_invalidates_memory_and_persistent_snapshot(sample, tmp_path, monkeypatch):
    import shutil
    from video_analyzer.adapters.vtm.blockdata import find_decoder
    s = open_session(sample)
    try:
        expected = s.stage_frame(0,'prediction')
        assert expected.ok
        replacement = tmp_path/('DecoderApp.exe' if os.name == 'nt' else 'DecoderApp')
        shutil.copyfile(find_decoder(),replacement)
        with replacement.open('ab') as stream:
            stream.write(b'va-test-backend-revision')
        replacement.chmod(0o700)
        monkeypatch.setenv('VIDEO_ANALYZER_VTM_DECODER',str(replacement))
        actual = s.stage_frame(0,'prediction')
        assert actual.ok, actual.error_zh
        assert all(np.array_equal(a,b) for a,b in zip(actual.planes,expected.planes))
        assert s._stage_metrics['captures'] == 2 and s._stage_metrics['disk_hits'] == 0
    finally:
        s.clear_caches()
