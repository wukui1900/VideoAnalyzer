import json
from pathlib import Path
import zipfile

import numpy as np
import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.adapters.vtm.stage_store import StageStore, stable_digest
from video_analyzer.adapters.vtm.stages import STAGES, parse_snapshots
from video_analyzer.models.enums import AvailabilityState, SourceKind
from video_analyzer.models.frame import DecodedFrame


@pytest.fixture
def snapshot(tmp_path):
    source, decoder = tmp_path/'es.bit', tmp_path/'DecoderApp'
    source.write_bytes(b'original elementary stream')
    decoder.write_bytes(b'patched decoder')
    y = np.full((4, 4), 20, dtype=np.uint16)
    c = np.full((2, 2), 20, dtype=np.uint16)
    final = DecodedFrame(decode_order=3, availability=AvailabilityState.AVAILABLE,
        width=4, height=4, bit_depth=10, pixel_format='yuv420p10le', planes=(y,c,c), source=SourceKind.VTM_TRACE)
    stages = {stage: final for stage in STAGES}
    stages['prediction'] = final.model_copy(update={'sample_domain':'prediction',
        'planes':tuple(np.full(p.shape, 25, np.int16) for p in final.planes)})
    stages['residual'] = final.model_copy(update={'sample_domain':'residual',
        'planes':tuple(np.full(p.shape, -5, np.int16) for p in final.planes)})
    store = StageStore.for_frame(source, decoder, 3, -1, final, signals=True)
    return store, stages, source, decoder, final


def test_archive_preserves_signed_planes_identity_and_immutable_samples(snapshot):
    store, stages, *_ = snapshot
    assert store.save(stages)
    loaded = store.load()
    assert set(loaded) == set(stages)
    assert loaded['residual'].planes[0][0,0] == -5
    assert loaded['residual'].sample_domain == 'residual'
    assert all(not p.flags.writeable for f in loaded.values() for p in f.planes)
    assert all(np.array_equal(a,b) for stage in stages for a,b in zip(stages[stage].planes, loaded[stage].planes))


def test_keys_include_backend_content_poc_decode_identity_and_signal_request(snapshot):
    store, _, source, decoder, final = snapshot
    other = StageStore.for_frame(source, decoder, 4, -1, final, signals=True)
    assert other.path != store.path  # Repeated POC is never a shared identity.
    assert StageStore.for_frame(source, decoder, 3, 0, final, signals=True).path != store.path
    assert StageStore.for_frame(source, decoder, 3, -1, final, signals=False).path != store.path
    before = stable_digest(decoder)
    decoder.write_bytes(b'changed decoder')
    assert stable_digest(decoder) != before
    assert StageStore.for_frame(source, decoder, 3, -1, final, signals=True).path != store.path
    source.write_bytes(b'changed elementary stream')
    assert StageStore.for_frame(source, decoder, 3, -1, final, signals=True).path != other.path


def test_changed_stage_schema_is_a_distinct_cache_namespace(snapshot, monkeypatch):
    from video_analyzer.adapters.vtm import stage_store
    store, _, source, decoder, final = snapshot
    monkeypatch.setattr(stage_store,'SCHEMA',stage_store.SCHEMA+1)
    assert StageStore.for_frame(source,decoder,3,-1,final,signals=True).path != store.path


@pytest.mark.parametrize('corruption', ['truncated', 'missing_component', 'checksum', 'incomplete', 'wrong_identity', 'relation', 'duplicate'])
def test_corruption_is_a_cache_miss_and_bad_entry_is_removed(snapshot, corruption):
    store, stages, *_ = snapshot
    assert store.save(stages)
    with zipfile.ZipFile(store.path) as z:
        data = {n:z.read(n) for n in z.namelist()}
    meta = json.loads(data['manifest.json'])
    if corruption == 'truncated':
        store.path.write_bytes(b'PK\x03\x04partial')
    else:
        if corruption == 'missing_component':
            del data['alf-1.raw']
        elif corruption == 'checksum':
            data['prediction-0.raw'] = bytes(len(data['prediction-0.raw']))
        elif corruption == 'incomplete':
            meta['complete'] = False
        elif corruption == 'wrong_identity':
            meta['identity']['poc'] = 99
        elif corruption == 'relation':
            stages['prediction'] = stages['prediction'].model_copy(update={
                'planes':tuple(p+1 for p in stages['prediction'].planes)})
            assert store.save(stages)
            assert store.load() is None
            assert not store.path.exists()
            return
        data['manifest.json'] = json.dumps(meta).encode()
        with zipfile.ZipFile(store.path, 'w') as z:
            for name, raw in data.items():
                z.writestr(name, raw)
            if corruption == 'duplicate':
                with pytest.warns(UserWarning):
                    z.writestr('alf-0.raw', data['alf-0.raw'])
    assert store.load() is None
    assert not store.path.exists()


def test_cancelled_save_is_never_published_and_temporary_is_removed(snapshot):
    store, stages, *_ = snapshot
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        store.save(stages, cancel=token)
    assert not store.path.exists()
    assert not list(store.root.glob('.stage-*.tmp'))


def test_budget_evicts_old_archives_and_zero_disables_persistence(snapshot):
    store, stages, *_ = snapshot
    assert store.save(stages)
    other = StageStore({**store.identity,'frame':4}, root=store.root,
                       max_bytes=store.path.stat().st_size+256)
    assert other.save(stages)
    assert other.load() is not None
    assert not store.path.exists()
    assert sum(p.stat().st_size for p in store.root.glob('*.vastage')) <= other.max_bytes
    disabled = StageStore(store.identity, root=store.root, max_bytes=0)
    assert not disabled.save(stages) and disabled.load() is None


def test_unwritable_storage_is_optional(snapshot, monkeypatch):
    store, stages, *_ = snapshot
    def denied(*a, **kw):
        raise PermissionError('read-only storage')
    monkeypatch.setattr(Path, 'mkdir', denied)
    assert not store.save(stages)


@pytest.mark.parametrize('marker', ['', 'VA_COMPLETE version=1 frame=2 poc=0\n'])
def test_native_completion_marker_is_required_and_identity_checked(tmp_path, marker):
    trace = ''.join(f'VA_STAGE stage={stage} frame=0 poc=0 comp=0 w=1 h=1 depth=8\n01\n' for stage in STAGES)
    path = tmp_path/'trace.txt'
    path.write_text(trace + marker)
    with pytest.raises(ValueError, match='完成标记'):
        parse_snapshots(path,0,0,require_complete=True)
    path.write_text(trace+'VA_COMPLETE version=1 frame=0 poc=0\n')
    assert len(parse_snapshots(path,0,0,require_complete=True)) == 5
