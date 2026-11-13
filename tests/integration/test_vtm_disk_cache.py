import pytest
from video_analyzer.adapters.vtm import blockdata as bd
from video_analyzer.models.cache import LruCache

pytestmark = pytest.mark.skipif(not bd.available(), reason='tracing VTM required')


def test_lru_eviction_and_new_provider_do_not_redecode(fixture_path, monkeypatch):
    path = fixture_path('vvc_ibc_off.266')
    calls = []
    run = bd._run_decoder
    def counted(*args, **kwargs):
        calls.append(1)
        return run(*args, **kwargs)
    monkeypatch.setattr(bd, '_run_decoder', counted)
    provider = bd.VtmBlockDataProvider(path)
    provider._cache = LruCache(max_items=1)
    first = provider.get_blocks(None, 0)
    assert first.ok
    assert provider.get_blocks(None, 1).ok
    assert 0 not in provider._cache
    reloaded = provider.get_blocks(None, 0)
    assert reloaded.blocks == first.blocks
    reopened = bd.VtmBlockDataProvider(path).get_blocks(None, 0)
    assert reopened.blocks == first.blocks
    from video_analyzer.adapters.vtm.readiness import supports_stage_stop
    from video_analyzer.adapters.vtm.readiness import supports_block_session
    expected = 0 if supports_block_session(bd.find_decoder()) else 2 if supports_stage_stop(bd.find_decoder()) else 1
    assert len(calls) == expected


def test_chroma_eviction_can_reload_even_if_luma_is_cached(fixture_path, monkeypatch):
    provider = bd.VtmBlockDataProvider(fixture_path('vvc_ibc_off.266'))
    assert provider.get_blocks(None, 0).ok
    expected = provider.get_chroma_blocks(None, 0)
    provider._chroma_cache.clear()
    monkeypatch.setattr(bd, '_run_decoder', lambda *a, **kw: pytest.fail('unexpected full decode'))
    assert provider.get_chroma_blocks(None, 0).blocks == expected.blocks


def test_readonly_cache_does_not_disable_block_analysis(fixture_path, monkeypatch):
    from video_analyzer.adapters.vtm.trace_store import TraceStore
    def readonly(*args, **kwargs):
        raise PermissionError('read-only cache directory')
    monkeypatch.setattr(TraceStore, 'build', readonly)
    monkeypatch.setattr(TraceStore, 'build_completed_frame', readonly)
    provider = bd.VtmBlockDataProvider(fixture_path('vvc_ibc_off.266'))
    assert provider.get_blocks(None, 0).ok
    assert provider.get_chroma_blocks(None, 0).ok
