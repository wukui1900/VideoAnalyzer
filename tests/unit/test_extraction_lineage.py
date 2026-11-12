"""Same-pass extraction evidence, including mutating/buffering native filters."""
from contextlib import contextmanager
from fractions import Fraction
from hashlib import sha256
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.models.enums import AvailabilityState
from video_analyzer.models.stream import (
    ElementaryStream, ExtractionLineage, PacketESSpan, PacketTimestamp, StreamTimestamps,
)


class Packet:
    def __init__(self, payload, stream, *, pts=None, dts=None, duration=0, pos=-1):
        self.payload = payload
        self.size = len(payload)
        self.stream = stream
        self.pts, self.dts, self.duration, self.pos = pts, dts, duration, pos
        self.time_base = stream.time_base

    def __bytes__(self):
        return self.payload


def fake_native(monkeypatch, packets_factory=None, transform=None, flush=(), cancel=None):
    from video_analyzer.adapters.pyav import probe
    import av.bitstream

    stream = SimpleNamespace(type='video', index=3, id=12, time_base=Fraction(1, 90000),
                             codec_context=SimpleNamespace(name='h264'))
    packets = packets_factory(stream) if packets_factory else [
        Packet(b'abc', stream, pts=0, dts=-3600, duration=3600, pos=100),
        Packet(b'defg', stream, pos=160),  # Real untimed payload must be written.
        Packet(b'', stream),            # Ambiguous flush emission is evidence.
    ]
    closed, calls = [], []

    @contextmanager
    def opened(path, token):
        try:
            yield SimpleNamespace(streams=[SimpleNamespace(type='audio', index=0),
                SimpleNamespace(type='video', index=1), stream],
                demux=lambda selected: iter(packets) if selected is stream else iter(()))
        finally:
            closed.append(True)

    class Filter:
        def __init__(self, name, *, in_stream):
            assert in_stream is stream

        def filter(self, packet):
            calls.append(packet)
            if packet is None:
                return [Packet(payload, stream) for payload in flush]
            output = Packet(b'prefix:' + bytes(packet), stream, pts=packet.pts, dts=packet.dts,
                            duration=packet.duration)
            outputs = transform(packet, output) if transform else [output]
            # Emulate av_bsf_send_packet consuming the input AVPacket.
            packet.size, packet.pts, packet.dts, packet.duration = 0, None, None, 0
            if cancel is not None:
                cancel.cancel()
            return outputs

    monkeypatch.setattr(probe, '_open_container', opened)
    monkeypatch.setattr(av.bitstream, 'BitStreamFilterContext', Filter)
    return stream, packets, closed, calls


def test_mutating_filter_snapshots_before_send_and_keeps_untimed_payload(tmp_path, monkeypatch):
    from video_analyzer.adapters.pyav.extract import extract_annexb
    stream, packets, closed, calls = fake_native(monkeypatch)
    target = tmp_path/'output.h264'
    result = extract_annexb(tmp_path/'source.mp4', 3, 'h264', target)
    assert closed == [True] and calls[-1] is None and len(calls) == 3
    assert target.read_bytes() == b'prefix:abcprefix:defg'
    ts, lineage = result.timestamps, result.lineage
    assert ts.stream_index == 3 and ts.video_ordinal == 1 and ts.time_base == Fraction(1, 90000)
    assert ts.records == (PacketTimestamp(0, 0, -3600, 3600, 100, 3),
                          PacketTimestamp(1, None, None, 0, 160, 4),
                          PacketTimestamp(2, None, None, 0, None, 0, 'empty_or_flush'))
    assert lineage.status == 'recorded' and lineage.frame_mapping == 'unverified'
    assert lineage.spans == (PacketESSpan(0, 0, 10), PacketESSpan(1, 10, 11))
    assert lineage.es_size_bytes == 21 and lineage.es_sha256 == sha256(target.read_bytes()).hexdigest()
    # Timing was captured before the native packet was consumed.
    assert packets[0].pts is None and ts.records[0].pts == 0


@pytest.mark.parametrize('mode', ['buffer', 'split', 'changed_pts', 'changed_clock', 'flush'])
def test_ambiguous_filter_preserves_output_but_withholds_all_packet_ranges(tmp_path, monkeypatch, mode):
    from video_analyzer.adapters.pyav.extract import extract_annexb

    def transform(packet, output):
        if mode == 'buffer':
            return []
        if mode == 'split':
            return [output, Packet(b'extra', packet.stream)]
        if mode == 'changed_pts':
            output.pts = 123
        if mode == 'changed_clock':
            output.time_base = Fraction(1, 25)
        return [output]

    fake_native(monkeypatch, transform=transform, flush=(b'late',) if mode in ('buffer', 'flush') else ())
    target = tmp_path/'output.h264'
    result = extract_annexb(tmp_path/'source.mp4', 3, 'h264', target)
    assert result.lineage.status == 'unavailable' and result.lineage.spans == ()
    assert result.lineage.reason_zh
    assert result.lineage.es_sha256 == sha256(target.read_bytes()).hexdigest()
    assert result.timestamps.records[0].pts == 0 and result.timestamps.records[1].size_bytes == 4


def test_cancel_after_native_filter_removes_partial_output_and_closes_input(tmp_path, monkeypatch):
    from video_analyzer.adapters import backend
    token = CancelToken()
    _, _, closed, _ = fake_native(monkeypatch, cancel=token)
    monkeypatch.setattr(backend, 'select_backend', lambda prefer: backend.Backend.PYAV)
    from video_analyzer.adapters.ffmpeg import extract
    monkeypatch.setattr(extract, 'extract_annexb', lambda *a, **kw: pytest.fail('cancel retried via CLI'))
    target = tmp_path/'partial.h264'
    with pytest.raises(Cancelled):
        backend.extract_annexb(tmp_path/'source.mp4', 3, 'h264', target, cancel=token)
    assert closed == [True] and not target.exists()


def test_failed_pyav_extraction_falls_back_without_leaking_lineage(tmp_path, monkeypatch):
    from video_analyzer.adapters import backend
    from video_analyzer.adapters.pyav import extract as av_extract
    from video_analyzer.adapters.ffmpeg import extract as ff_extract
    monkeypatch.setattr(backend, 'select_backend', lambda prefer: backend.Backend.PYAV)
    target = tmp_path/'output.h264'

    def broken(*args, **kwargs):
        target.write_bytes(b'partial')
        raise av_extract.ExtractError('native failure')

    monkeypatch.setattr(av_extract, 'extract_annexb', broken)
    monkeypatch.setattr(ff_extract, 'extract_annexb', lambda *a, **kw: target.write_bytes(b'cli output'))
    assert backend.extract_annexb(tmp_path/'source.mp4', 3, 'h264', target) is None
    assert target.read_bytes() == b'cli output'


def test_same_pass_success_does_not_launch_a_second_timestamp_scan(tmp_path, monkeypatch):
    from video_analyzer.demux import ffmpeg_demux as demux
    from video_analyzer.models.enums import ContainerKind
    from video_analyzer.models.stream import MediaSource, TrackInfo
    fake_native(monkeypatch)
    track = TrackInfo(index=3, codec='h264', is_supported=True)
    source = MediaSource(path=tmp_path/'source.mp4', container=ContainerKind.MP4,
                         size_bytes=1, tracks=(track,))
    monkeypatch.setattr(demux, '_collect_timestamps', lambda *a, **kw: pytest.fail('second timestamp scan'))
    result = demux.extract_es(source, track, out_path=tmp_path/'out.h264')
    assert result.timestamps.provider == 'pyav' and result.extraction_lineage.status == 'recorded'


def lineage(**changes):
    value = dict(status='recorded', provider='pyav', transform='h264_mp4toannexb',
                 stream_index=3, es_sha256='a'*64, es_size_bytes=10,
                 spans=(PacketESSpan(0, 0, 10),))
    value.update(changes)
    return ExtractionLineage(**value)


@pytest.mark.parametrize('changes', [
    {'spans': (PacketESSpan(0, 1, 10),)},
    {'spans': (PacketESSpan(0, 0, 5), PacketESSpan(0, 5, 5))},
    {'spans': (PacketESSpan(0, 0, 6), PacketESSpan(1, 5, 5))},
    {'es_size_bytes': 11}, {'es_sha256': None}, {'stream_index': None},
    {'transform': None}, {'status': 'unavailable'},
])
def test_lineage_contract_rejects_gaps_overlaps_duplicates_and_missing_evidence(changes):
    with pytest.raises(ValidationError):
        lineage(**changes)


@pytest.mark.parametrize('change', ['track', 'provider', 'size', 'record', 'empty', 'omitted_payload'])
def test_elementary_stream_rejects_foreign_or_missing_packet_evidence(tmp_path, change):
    ts = dict(availability=AvailabilityState.AVAILABLE, provider='pyav', record_unit='container_packet',
              stream_index=3, records=(PacketTimestamp(0, 0, 0, 1, 0, 5),))
    kwargs = dict(codec='h264', data_path=tmp_path/'out', size_bytes=10,
                  origin_track=3, extraction_lineage=lineage())
    if change == 'track':
        kwargs['origin_track'] = 1
    elif change == 'provider':
        ts['provider'] = 'ffprobe'
    elif change == 'size':
        kwargs['size_bytes'] = 20
    elif change == 'record':
        ts['records'] = ()
    elif change == 'omitted_payload':
        ts['records'] += (PacketTimestamp(1, 100, 90, 10, 100, 5),)
    else:
        ts['records'] = (PacketTimestamp(0, None, None, 0, None, 0, 'empty_or_flush'),)
    with pytest.raises(ValidationError):
        ElementaryStream(timestamps=StreamTimestamps(**ts), **kwargs)


@pytest.mark.parametrize('split', [False, True])
@pytest.mark.parametrize('light', [False, True])
def test_packet_spans_never_imply_picture_identity(fixture_path, split, light):
    from video_analyzer.core.index_builder import build_index
    path = fixture_path('edge_single_frame.h264' if split else 'basic.h264')
    raw = path.read_bytes()
    middle = len(raw)//2
    spans = ((PacketESSpan(0, 0, middle), PacketESSpan(1, middle, len(raw)-middle)) if split else
             (PacketESSpan(0, 0, len(raw)),))
    evidence = lineage(es_size_bytes=len(raw), es_sha256=sha256(raw).hexdigest(), spans=spans)
    records = tuple(PacketTimestamp(i, 90000+i*3600, 90000+i*3600, 3600, i*100, span.size_bytes)
                    for i, span in enumerate(spans))
    es = ElementaryStream(codec='h264', data_path=path, size_bytes=len(raw), origin_track=3,
        extraction_lineage=evidence, timestamps=StreamTimestamps(provider='pyav', stream_index=3,
            record_unit='container_packet', records=records, availability=AvailabilityState.AVAILABLE))
    index = build_index(es, light=light)
    assert index.frame_count != len(spans)
    assert all(e.timestamp_status == 'unverified' and e.pts is None and e.dts is None
               for e in index.entries)
