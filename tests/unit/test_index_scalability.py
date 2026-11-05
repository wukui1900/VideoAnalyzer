"""Index scalability and cancellation regressions, without timing assertions."""

from dataclasses import replace
from itertools import product
from types import SimpleNamespace

import pytest

from video_analyzer.adapters.ffmpeg.runner import Cancelled, CancelToken
from video_analyzer.core import index_builder
from video_analyzer.models.enums import FrameType
from video_analyzer.models.stream import ElementaryStream
from video_analyzer.syntax import registry
from video_analyzer.syntax.bitreader import extract_rbsp


class CountedItems:
    def __init__(self, items):
        self.items = items
        self.visited = 0

    def __iter__(self):
        for item in self.items:
            self.visited += 1
            yield item


@pytest.mark.parametrize("light", [False, True])
def test_frame_metadata_visits_each_nal_once(tmp_path, monkeypatch, light):
    """A frame must not trigger a full NAL-table walk for reference/size/POC."""
    count = 2048
    # Non-contiguous NAL ids catch implementations that confuse id with row.
    nals = CountedItems([
        SimpleNamespace(index=100 + i * 3, nal_ref_idc=i % 2)
        for i in range(count)
    ])
    raw = CountedItems([
        SimpleNamespace(au_index=i, total_length=size)
        for i in range(count) for size in (7, 101)
    ])
    by_au = {}
    for i in range(count):
        header = SimpleNamespace(
            frame_type=FrameType.P, poc=i, slice_qp=lambda pps: 29.0
        )
        by_au[i] = [SimpleNamespace(
            nal_index=100 + i * 3, nal_type=1, sps_key=(0, 0),
            pps_key=(0, 0), header=header, frame_type=FrameType.P,
            byte_offset=i * 108,
        )]
    result = SimpleNamespace(
        nals=nals, raw_nals=raw, issues=[],
        store=SimpleNamespace(sps_versions={(0, 0): object()},
                              pps_versions={(0, 0): object()}),
        slices_by_au=lambda: by_au, light_slices_by_au=lambda: by_au,
    )
    backend = SimpleNamespace(
        scan_stream=lambda data, **kw: [], supports_light_index=True,
        parse_stream=lambda data, **kw: result,
        poc_state_factory=lambda: None, is_irap=lambda **kw: False,
        compute_poc=lambda header, **kw: header.poc,
    )
    monkeypatch.setattr(registry, "get", lambda codec: backend)
    path = tmp_path / "stream.h264"
    path.write_bytes(b"x")
    index = index_builder.build_index(
        ElementaryStream(codec="h264", data_path=path, size_bytes=1), light=light
    )
    assert index.frame_count == count
    assert nals.visited == count
    assert raw.visited == count * 2
    assert {entry.size_bytes for entry in index.entries} == {108}
    assert [entry.is_reference for entry in index.entries] == [
        bool(i % 2) for i in range(count)
    ]
    assert [entry.poc for entry in index.entries] == (
        [None] * count if light else list(range(count))
    )


def test_index_reuses_scan_and_does_not_read_whole_file(
    fixture_path, monkeypatch,
):
    from video_analyzer.syntax.h264 import parser

    path = fixture_path("basic.h264")
    es = ElementaryStream(codec="h264", data_path=path, size_bytes=path.stat().st_size)
    original = registry.get("h264")
    scans = []

    def scan(data, **kwargs):
        scans.append(type(data).__name__)
        return original.scan_stream(data, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Index reread the whole stream or repeated its NAL scan")

    monkeypatch.setattr(registry, "get", lambda codec: replace(original, scan_stream=scan))
    monkeypatch.setattr(ElementaryStream, "read_bytes", forbidden)
    monkeypatch.setattr(parser, "scan", forbidden)
    index = index_builder.build_index(es)
    assert index.frame_count == 60
    assert scans == ["mmap"]


@pytest.mark.parametrize("codec,nal", [
    ("h264", b"\x00\x00\x01\x41\xe0"),
    ("hevc", b"\x00\x00\x01\x02\x01\xc0"),
    ("vvc", b"\x00\x00\x01\x00\x01\x80"),
    ("av1", b"\x32\x01\xff"),
])
def test_scanner_and_parser_cancellation_propagates(codec, nal):
    """Cancellation inside parsing must escape, rather than become an issue."""
    backend = registry.get(codec)
    data = nal * 1024

    class CancelAfterChecks:
        def __init__(self, limit):
            self.remaining = limit

        def raise_if_cancelled(self):
            self.remaining -= 1
            if self.remaining == 0:
                raise Cancelled()

    with pytest.raises(Cancelled):
        backend.scan_stream(data, cancel=CancelAfterChecks(3))
    raw = backend.scan_stream(data)
    with pytest.raises(Cancelled):
        backend.parse_stream(data, raw_nals=raw, cancel=CancelAfterChecks(3))


def test_cancelled_index_does_not_open_source(tmp_path):
    token = CancelToken()
    token.cancel()
    es = ElementaryStream(codec="h264", data_path=tmp_path / "missing", size_bytes=0)
    with pytest.raises(Cancelled):
        index_builder.build_index(es, cancel=token)


@pytest.mark.parametrize("codec,header,body", [
    ("h264", b"\x41", b"\xe0"),
    ("hevc", b"\x02\x01", b"\xc0"),
])
def test_light_slice_pre_read_is_bounded(monkeypatch, codec, header, body):
    """Reading a few header bits must not process the complete coded picture."""
    from video_analyzer.syntax import bitreader

    sizes = []

    def record(payload):
        sizes.append(len(payload))
        return extract_rbsp(payload)

    monkeypatch.setattr(bitreader, "extract_rbsp", record)
    result = registry.get(codec).parse_stream(
        b"\x00\x00\x01" + header + body + b"\x55" * (256 * 1024),
        slice_headers=False,
    )
    assert len(result.light_slices) == 1
    assert sizes and max(sizes) <= 64


@pytest.mark.parametrize("codec,filename", [
    ("av1", "av1_basic.obu"),
    ("vvc", "vvc_basic.h266"),
])
def test_auto_light_only_applies_to_backends_with_cheaper_headers(
    fixture_path, monkeypatch, codec, filename,
):
    path = fixture_path(filename)
    monkeypatch.setattr(index_builder, "LIGHT_MODE_FRAME_THRESHOLD", 1)
    es = ElementaryStream(codec=codec, data_path=path, size_bytes=path.stat().st_size)
    auto = index_builder.build_index(es)
    explicit = index_builder.build_index(es, light=True)
    assert not auto.is_light
    assert explicit.is_light
    assert auto.frame_count == explicit.frame_count > 1
    assert any(entry.poc is not None for entry in auto.entries)
    assert all(entry.poc is None for entry in explicit.entries)


def test_epb_search_preserves_byte_walk_semantics():
    """EPB removal resets zero history; include malformed and adjacent patterns."""
    for length in range(9):
        for values in product((0, 1, 3), repeat=length):
            data = bytes(values)
            kept, removed, zeros = [], [], 0
            for i, value in enumerate(data):
                if zeros >= 2 and value == 3:
                    removed.append(i)
                    zeros = 0
                else:
                    kept.append(value)
                    zeros = zeros + 1 if value == 0 else 0
            rbsp = extract_rbsp(data)
            assert rbsp.data == bytes(kept)
            assert rbsp.epb_positions == tuple(removed)
