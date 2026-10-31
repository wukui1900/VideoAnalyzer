from pathlib import Path
import pytest
from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.adapters.vtm import blockdata
from video_analyzer.adapters.vtm.vtmbms import parse_file


@pytest.mark.parametrize('method', ['get_blocks_cancellable', 'get_chroma_blocks_cancellable', 'get_geometry_cancellable'])
def test_cancel_is_propagated_instead_of_cached_as_decode_failure(monkeypatch, tmp_path, method):
    token = CancelToken()
    token.cancel()
    monkeypatch.setattr(blockdata, 'find_decoder', lambda override=None: Path('fake-decoder'))
    def cancelled(*args, cancel=None):
        assert cancel is token
        cancel.raise_if_cancelled()
    monkeypatch.setattr(blockdata, '_run_decoder', cancelled)
    provider = blockdata.VtmBlockDataProvider(tmp_path / 'stream.266')
    with pytest.raises(Cancelled):
        getattr(provider, method)(None, 0, cancel=token)
    assert not provider._cache.keys()


def test_trace_parser_checks_cancellation(tmp_path):
    path = tmp_path / 'trace.txt'
    path.write_text('# cancelled before parsing\n')
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        parse_file(path, cancel=token)
