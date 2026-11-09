"""Cancelling a seek preserves the native decoder's next output identity."""
from unittest.mock import Mock

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.models.blocks import BlockInfoSet
from video_analyzer.models.enums import AvailabilityState


def test_avc_cancelled_scan_resumes_without_decoding_or_renumbering_prefix(tmp_path, monkeypatch):
    from video_analyzer.adapters.ffmpeg import blockdata
    monkeypatch.setattr(blockdata, '_frame_blocks_sizeof', lambda value: 1)
    token = CancelToken()
    decoded = []
    def frames():
        for number in range(10):
            decoded.append(number)
            yield number
    provider = blockdata.FfmpegBlockDataProvider(tmp_path/'input.h264')
    opened = Mock(return_value=(Mock(), frames()))
    monkeypatch.setattr(provider, '_open_decoder', opened)
    def extract(frame):
        if frame == 1:
            token.cancel()
        return frame
    monkeypatch.setattr(blockdata, '_extract', extract)
    try:
        with pytest.raises(Cancelled):
            provider._scan(upto=9, cancel=token)
        assert decoded == [0, 1]
        provider._scan(upto=3, cancel=CancelToken())
        assert decoded == [0, 1, 2, 3]
        assert provider._cache.get(3) == 3
        opened.assert_called_once()
    finally:
        provider.close()


def test_hevc_cancelled_scan_retains_decoder_and_resumes_at_correct_frame(tmp_path, monkeypatch):
    from video_analyzer.adapters.libde265 import bindings, blockdata
    path = tmp_path/'input.h265'
    path.write_bytes(b'test')
    library = Mock()
    library.new_decoder.return_value = object()
    library.next_picture.return_value = object()
    monkeypatch.setattr(bindings, 'load', lambda *a: library)
    token = CancelToken()
    provider = blockdata.Libde265BlockDataProvider(path)
    extracted = []
    def extract(lib, image, number):
        extracted.append(number)
        if number == 1:
            token.cancel()
        return BlockInfoSet(frame_decode_order=number, availability=AvailabilityState.AVAILABLE)
    monkeypatch.setattr(provider, '_extract', extract)
    try:
        with pytest.raises(Cancelled):
            provider.get_blocks_cancellable(None, 9, cancel=token)
        assert extracted == [0, 1]
        assert provider.get_blocks_cancellable(None, 3, cancel=CancelToken()).frame_decode_order == 3
        assert extracted == [0, 1, 2, 3]
        library.new_decoder.assert_called_once()
        assert library.free_decoder.call_count == 0
    finally:
        provider.close()
    library.free_decoder.assert_called_once()


def test_av1_cancelled_inspect_is_propagated_without_caching_failure(tmp_path, monkeypatch):
    from video_analyzer.adapters.libaom import blockdata
    token = CancelToken()
    provider = blockdata.LibaomBlockDataProvider(tmp_path/'input.ivf')
    monkeypatch.setattr(blockdata, 'find_inspect', lambda *a: tmp_path/'inspect')
    monkeypatch.setattr(provider, '_ensure_ivf', lambda: tmp_path/'input.ivf')
    def inspect(*args, cancel=None):
        token.cancel()
        cancel.raise_if_cancelled()
    monkeypatch.setattr(blockdata, '_run_inspect', inspect)
    with pytest.raises(Cancelled):
        provider.get_blocks_cancellable(None, 9, cancel=token)
    assert provider._cache.get(9) is None
