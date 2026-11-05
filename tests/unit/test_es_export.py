from types import SimpleNamespace

import pytest

from video_analyzer.adapters.ffmpeg.runner import Cancelled
from video_analyzer.export.es_export import export_es


def test_streamed_export_preserves_exact_bytes(tmp_path):
    source = tmp_path / 'in.h264'
    source.write_bytes(bytes(range(256)) * 12000)
    out = export_es(SimpleNamespace(data_path=source), tmp_path / 'out.h264')
    assert out.read_bytes() == source.read_bytes()
    assert not list(tmp_path.glob('.va-export-*'))


def test_cancelled_export_preserves_previous_file_and_removes_temporary(tmp_path):
    source = tmp_path / 'in.h264'
    source.write_bytes(b'x' * (3 * 1024**2))
    out = tmp_path / 'out.h264'
    out.write_bytes(b'old export')

    class CancelAfterFirstChunk:
        count = 0

        def raise_if_cancelled(self):
            self.count += 1
            if self.count >= 3:
                raise Cancelled()

    with pytest.raises(Cancelled):
        export_es(SimpleNamespace(data_path=source), out, cancel=CancelAfterFirstChunk())
    assert out.read_bytes() == b'old export'
    assert not list(tmp_path.glob('.va-export-*'))


def test_cannot_overwrite_active_source(tmp_path):
    source = tmp_path / 'in.h264'
    source.write_bytes(b'original')
    with pytest.raises(ValueError, match='覆盖'):
        export_es(SimpleNamespace(data_path=source), source)
    assert source.read_bytes() == b'original'
