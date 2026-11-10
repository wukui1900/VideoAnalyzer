from unittest.mock import Mock
import pytest
from video_analyzer.adapters import backend


@pytest.mark.parametrize('preferred',[None,backend.Backend.SUBPROCESS,backend.Backend.PYAV])
def test_format_metadata_does_not_probe_or_import_native_backend(monkeypatch,preferred):
    native_probe=Mock(side_effect=AssertionError('format query loaded optional native code'))
    monkeypatch.setattr(backend,'_pyav_ok',native_probe)
    assert backend.supported_codecs(backend=preferred)==frozenset(('h264','hevc','av1','vvc'))
    native_probe.assert_not_called()
