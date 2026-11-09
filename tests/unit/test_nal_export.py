from types import SimpleNamespace
import os
import pytest
from video_analyzer.export.nal_export import NalRange, export_nals
from video_analyzer.adapters.ffmpeg.runner import Cancelled


@pytest.fixture
def stream(tmp_path):
    source = tmp_path / 'in.h264'
    parts = (b'\x00\x00\x00\x01\x67abc\x00\x00',
             b'\x00\x00\x01\x68def', b'\x00\x00\x01\x65xyz\x00\x00')
    source.write_bytes(b''.join(parts))
    es = SimpleNamespace(data_path=source, codec='h264', format='annexb', size_bytes=source.stat().st_size)
    ranges = (NalRange(0, 0, len(parts[0]), 4),
              NalRange(1, len(parts[0]), len(parts[1]), 3),
              NalRange(2, len(parts[0])+len(parts[1]), len(parts[2]), 3))
    return es, ranges, parts


def test_export_orders_deduplicates_and_keeps_prefixes_and_trailing_zeros(stream, tmp_path):
    es, ranges, parts = stream
    out = export_nals(es, [ranges[2], ranges[0], ranges[2]], tmp_path/'out.h264')
    assert out.read_bytes() == parts[0] + parts[2]
    assert not list(tmp_path.glob('.va-nals-*'))


@pytest.mark.parametrize('bad', [(), (NalRange(1, -1, 5, 3),), (NalRange(1, 0, 1000, 4),),
    (NalRange(1, 0, 6, 2),), (NalRange(1, 0, 4, 4),),
    (NalRange(1, 0, 8, 4), NalRange(2, 5, 8, 3)),
    (NalRange(1, 0, 8, 4), NalRange(1, 0, 9, 4))])
def test_bad_ranges_do_not_replace_existing_output(stream, tmp_path, bad):
    es, _, _ = stream
    out = tmp_path/'out.h264'; out.write_bytes(b'previous')
    with pytest.raises(ValueError):
        export_nals(es, bad, out)
    assert out.read_bytes() == b'previous'


def test_active_file_aliases_and_container_are_protected(stream, tmp_path):
    es, ranges, _ = stream
    link = tmp_path/'hardlink.h264'; os.link(es.data_path, link)
    container = tmp_path/'source.mp4'; container.write_bytes(b'container')
    for out in (es.data_path, link, container):
        with pytest.raises(ValueError, match='覆盖'):
            export_nals(es, ranges, out, protected_paths=(container,))
    assert container.read_bytes() == b'container'


def test_truncation_and_changed_prefix_reject_without_overwriting(stream, tmp_path):
    es, ranges, _ = stream
    out = tmp_path/'out.h264'; out.write_bytes(b'previous')
    original = es.data_path.read_bytes()
    es.data_path.write_bytes(b'x' + original[1:])
    with pytest.raises(ValueError, match='起始码'):
        export_nals(es, ranges, out)
    es.data_path.write_bytes(original[:-1])
    with pytest.raises(ValueError, match='大小'):
        export_nals(es, ranges, out)
    assert out.read_bytes() == b'previous'
    assert not list(tmp_path.glob('.va-nals-*'))


def test_bounded_reads_and_mid_export_cancel_preserve_output(tmp_path, monkeypatch):
    source = tmp_path/'large.h264'; source.write_bytes(b'\x00\x00\x01\x65' + b'x'*(3*1024**2))
    es = SimpleNamespace(data_path=source, codec='h264', format='annexb', size_bytes=source.stat().st_size)
    ranges = [NalRange(0, 0, es.size_bytes, 3)]
    out = tmp_path/'out.h264'; out.write_bytes(b'previous')
    original_open = type(source).open
    sizes = []
    class Reader:
        def __init__(self, wrapped): self.wrapped = wrapped
        def __enter__(self): return self
        def __exit__(self, *args): self.wrapped.close()
        def __getattr__(self, key): return getattr(self.wrapped, key)
        def read(self, size):
            sizes.append(size)
            assert 0 <= size <= 1024**2
            return self.wrapped.read(size)
    def bounded_open(path, *args, **kwargs):
        handle = original_open(path, *args, **kwargs)
        return Reader(handle) if path == source and args == ('rb',) else handle
    monkeypatch.setattr(type(source), 'open', bounded_open)
    class Cancel:
        def raise_if_cancelled(self):
            if len(sizes) >= 2: raise Cancelled()
    with pytest.raises(Cancelled):
        export_nals(es, ranges, out, cancel=Cancel())
    assert out.read_bytes() == b'previous'
    assert sizes == [3, 1024**2]
    assert not list(tmp_path.glob('.va-nals-*'))


def test_unsupported_framing_rejected(stream, tmp_path):
    es, ranges, _ = stream
    es.format = 'obu'; es.codec = 'av1'
    with pytest.raises(ValueError, match='Annex-B'):
        export_nals(es, ranges, tmp_path/'out.obu')


def test_source_changes_during_export_are_rejected(stream, tmp_path):
    es, ranges, _ = stream
    out = tmp_path/'out.h264'; out.write_bytes(b'previous')
    class ChangeAfterPrefixRead:
        count = 0
        def raise_if_cancelled(self):
            self.count += 1
            if self.count == 4:
                stamp = es.data_path.stat()
                with es.data_path.open('r+b') as handle:
                    handle.seek(5); handle.write(b'!')
                os.utime(es.data_path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 10**9))
    with pytest.raises(ValueError, match='变化'):
        export_nals(es, ranges, out, cancel=ChangeAfterPrefixRead())
    assert out.read_bytes() == b'previous'
    assert not list(tmp_path.glob('.va-nals-*'))
