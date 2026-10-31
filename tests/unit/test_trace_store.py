import pytest
from video_analyzer.adapters.vtm.trace_store import TraceStore, TraceCacheError
from video_analyzer.adapters.vtm.vtmbms import MAGIC
from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled


def trace(tmp_path):
    path = tmp_path / 'trace.txt'
    path.write_text('\n'.join([MAGIC, '# Sequence size: [320x 240]',
        '# Block Statistic Type: Depth; Integer; [0, 7]', *[
        f'BlockStat: POC {poc} @(0,0) [8x8] Depth={value}'
        for poc, value in [(0, 1), (2, 2), (0, 3)]]]) + '\n')
    return path


def test_reopen_preserves_ordinals_when_poc_resets(tmp_path):
    store = TraceStore(tmp_path / 'cache', 'identity')
    store.build(trace(tmp_path), clean=True)
    reopened = TraceStore(tmp_path / 'cache', 'identity')
    assert [reopened.load(n)[1] for n in range(3)] == [0, 2, 0]
    assert reopened.load(0)[2][0].scalar == 1
    assert reopened.load(2)[2][0].scalar == 3
    assert reopened.load(3)[2] is None


def test_truncated_last_frame_cannot_be_used(tmp_path):
    store = TraceStore(tmp_path / 'cache', 'identity')
    store.build(trace(tmp_path), clean=False, reason='decoder failed')
    assert store.load(0)[2]
    metadata, poc, stats = store.load(2)
    assert poc == 0 and stats is None
    assert metadata['reason'] == 'decoder failed'


def test_cancel_does_not_replace_previous_ready_index(tmp_path):
    store = TraceStore(tmp_path / 'cache', 'identity')
    path = trace(tmp_path)
    store.build(path, clean=True)
    old = store.path.read_bytes()
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        store.build(path, clean=True, cancel=token)
    assert store.path.read_bytes() == old
    assert not list(store.root.glob('*.tmp'))


def test_quota_failure_never_publishes(tmp_path):
    store = TraceStore(tmp_path / 'cache', 'identity', max_bytes=1)
    with pytest.raises(TraceCacheError, match='quota'):
        store.build(trace(tmp_path), clean=True)
    assert not store.path.exists()
    assert not list(store.root.glob('*.tmp'))


def test_corrupt_cache_is_rejected(tmp_path):
    store = TraceStore(tmp_path, 'identity')
    store.path.write_bytes(b'broken sqlite')
    with pytest.raises(TraceCacheError):
        store.load(0)


def test_identity_changes_with_source_backend_or_channel(tmp_path, monkeypatch):
    monkeypatch.setenv('VIDEO_ANALYZER_TRACE_CACHE_DIR', str(tmp_path / 'cache'))
    source, backend = tmp_path / 'stream', tmp_path / 'decoder'
    source.write_bytes(b'first')
    backend.write_bytes(b'backend-v1')
    first = TraceStore.for_stream(source, backend, 'CODED').path
    assert TraceStore.for_stream(source, backend, 'ALL').path != first
    backend.write_bytes(b'backend-v2')
    assert TraceStore.for_stream(source, backend, 'CODED').path != first

    backend.write_bytes(b'backend-v1')
    source.write_bytes(b'other')
    assert TraceStore.for_stream(source, backend, 'CODED').path != first


def test_quota_reclaims_only_our_old_cache_files(tmp_path):
    import os
    root = tmp_path / 'cache'
    path = trace(tmp_path)
    first = TraceStore(root, 'first')
    first.build(path, clean=True)
    size = first.path.stat().st_size
    second = TraceStore(root, 'second', max_bytes=size * 2)
    second.build(path, clean=True)
    unrelated = root / 'personal.sqlite'
    unrelated.write_bytes(b'user file, not an analyzer cache')
    os.utime(first.path, (1, 1))
    os.utime(second.path, (2, 2))
    third = TraceStore(root, 'third', max_bytes=size * 2)
    third.build(path, clean=True)
    assert not first.path.exists()
    assert second.path.exists() and third.path.exists()
    assert unrelated.read_bytes() == b'user file, not an analyzer cache'


def test_uncached_fallback_retains_frame_identity_and_truncation(tmp_path):
    from video_analyzer.adapters.vtm.trace_store import read_uncached_frame
    path = trace(tmp_path)
    _, poc, stats = read_uncached_frame(path, 2, clean=True)
    assert poc == 0 and stats[0].scalar == 3
    _, _, stats = read_uncached_frame(path, 2, clean=False)
    assert stats is None
