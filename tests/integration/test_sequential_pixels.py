"""Pixel equivalence and actual decoder-open counts, not timing guesses."""
import numpy as np
import pytest
from video_analyzer.adapters.pyav.decode import SequentialDecoder, decode_range
from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled


@pytest.mark.parametrize('name', ['basic.h264', 'hevc_basic.h265', 'av1_basic.ivf', 'vvc_ibc_off.266'])
def test_forward_batches_reuse_decoder_and_rewind_is_exact(fixture_path, name, monkeypatch):
    import av
    path = fixture_path(name)
    reference = decode_range(path, start_frame=0, count=5, width=640, height=480)
    calls = []
    original = av.open
    def counted(*a, **kw):
        calls.append(a[0])
        return original(*a, **kw)
    monkeypatch.setattr(av, 'open', counted)
    decoder = SequentialDecoder(path)
    try:
        first = decoder.decode_range(start_frame=0, count=2, width=640, height=480)
        later = decoder.decode_range(start_frame=2, count=3, width=640, height=480)
        assert len(calls) == 1
        for actual, expected in zip(first + later, reference):
            assert actual.ok, actual.error_zh
            assert actual.decode_order == expected.decode_order
            for a, b in zip(actual.planes, expected.planes):
                np.testing.assert_array_equal(a, b)
        back = decoder.decode_range(start_frame=1, count=1, width=640, height=480)[0]
        assert len(calls) == 2
        np.testing.assert_array_equal(back.planes[0], reference[1].planes[0])
    finally:
        decoder.close()
    assert decoder.closed


def test_default_session_cache_keeps_forward_display_navigation_in_one_decoder(fixture_path, monkeypatch):
    import av
    from video_analyzer.core.session import AnalysisSession
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    session.build_index()
    original = av.open
    calls = []
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(av, 'open', counted)
    try:
        for display in range(session.frame_count):
            entry = session.index.by_display_order(display)
            assert session.frame(entry.decode_order).ok
        assert len(calls) == 1
    finally:
        session.clear_caches()


def test_cancelled_request_does_not_corrupt_next_request(fixture_path):
    decoder = SequentialDecoder(fixture_path('basic.h264'))
    try:
        token = CancelToken()
        token.cancel()
        with pytest.raises(Cancelled):
            decoder.decode_range(start_frame=0, count=1, width=640, height=480, cancel=token)
        assert decoder.decode_range(start_frame=0, count=1, width=640, height=480)[0].ok
    finally:
        decoder.close()


def test_first_picture_does_not_wait_for_forward_prefetch(fixture_path):
    from video_analyzer.core.session import AnalysisSession
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    session.build_index()
    try:
        for output_order in range(3):
            entry = session.index.by_display_order(output_order)
            assert session.frame(entry.decode_order).ok
            assert session._pixel_decoder.position == output_order + 1
    finally:
        session.clear_caches()


def test_session_reuses_decoder_and_tiny_cache_still_returns_requested_frame(fixture_path, monkeypatch):
    import av
    from video_analyzer.core.session import AnalysisSession
    from video_analyzer.models.cache import LruCache
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    session.build_index()
    original = av.open
    calls = []
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(av, 'open', counted)
    session._frame_cache = LruCache(max_items=1, max_bytes=1)
    try:
        for number in range(5):
            entry = session.index.by_display_order(number)
            frame = session.frame(entry.decode_order)
            assert frame.ok, frame.error_zh
            assert frame.decode_order == entry.decode_order
        assert len(calls) == 1
        decoder = session._pixel_decoder
    finally:
        session.clear_caches()
    assert decoder.closed
