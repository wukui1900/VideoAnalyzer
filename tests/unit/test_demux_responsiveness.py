"""Opening/cancelling large inputs must not require a whole-file allocation."""
from fractions import Fraction
from types import SimpleNamespace
import tracemalloc

import pytest

from video_analyzer.adapters.ffmpeg.runner import Cancelled, CancelToken
from video_analyzer.demux import ffmpeg_demux as demux
from video_analyzer.models.enums import ContainerKind
from video_analyzer.models.stream import MediaSource, TrackInfo, PacketTimestamp, StreamTimestamps
from video_analyzer.models.enums import AvailabilityState


class CancelAfterChecks(CancelToken):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit
        self.checks = 0

    def raise_if_cancelled(self):
        self.checks += 1
        if self.checks >= self.limit:
            self.cancel()
        super().raise_if_cancelled()


def raw_source(path):
    track = TrackInfo(index=0, codec="vvc", is_supported=True)
    return MediaSource(path=path, container=ContainerKind.RAW_ANNEXB,
                       size_bytes=path.stat().st_size, tracks=(track,)), track


def test_raw_extraction_memory_is_bounded_and_bytes_are_exact(tmp_path):
    source = tmp_path / "large.vvc"
    chunk = bytes(range(256)) * 4096
    with source.open("wb") as writer:
        for _ in range(16):
            writer.write(chunk)
    media, track = raw_source(source)
    target = tmp_path / "copy.vvc"
    tracemalloc.start()
    try:
        stream = demux.extract_es(media, track, out_path=target, cancel=CancelToken())
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * 1024 * 1024
    assert stream.size_bytes == source.stat().st_size
    with target.open("rb") as reader:
        for _ in range(16):
            assert reader.read(len(chunk)) == chunk
        assert reader.read(1) == b""
    assert stream.timestamps.pts_list is None


def test_raw_copy_can_cancel_mid_file_without_retaining_partial_data(tmp_path):
    source = tmp_path / "source.vvc"
    source.write_bytes(b"a" * (4 * 1024 * 1024))
    media, track = raw_source(source)
    target = tmp_path / "partial.vvc"
    with pytest.raises(Cancelled):
        demux.extract_es(media, track, out_path=target, cancel=CancelAfterChecks(4))
    assert not target.exists()
    assert source.stat().st_size == 4 * 1024 * 1024


def test_raw_copy_refuses_a_hard_link_to_the_source(tmp_path):
    source = tmp_path / "source.vvc"
    source.write_bytes(b"original compressed stream")
    target = tmp_path / "link.vvc"
    target.hardlink_to(source)
    media, track = raw_source(source)
    with pytest.raises(ValueError, match="不能覆盖"):
        demux.extract_es(media, track, out_path=target)
    assert source.read_bytes() == b"original compressed stream"


def test_selected_video_track_uses_its_own_timestamps(tmp_path, monkeypatch):
    audio = TrackInfo(index=0, codec="aac", codec_type="audio")
    first = TrackInfo(index=1, codec="h264", is_supported=True)
    selected = TrackInfo(index=3, codec="h264", is_supported=True, frame_rate=Fraction(25))
    source = MediaSource(path=tmp_path / "multi.mp4", container=ContainerKind.MP4,
                         size_bytes=0, tracks=(audio, first, selected))
    called = []

    def timestamps(path, *, track_index, cancel):
        called.append((track_index, cancel))
        return StreamTimestamps(availability=AvailabilityState.AVAILABLE,
            records=(PacketTimestamp(0, 900, 875), PacketTimestamp(1, 925, 900)),
            time_base=Fraction(1, 90000), stream_index=3, provider='ffprobe', record_unit='container_packet')

    monkeypatch.setattr(demux, "probe_packet_timestamps", timestamps)
    cancel = CancelToken()
    result = demux._collect_timestamps(source, selected, cancel=cancel, issues=[])
    assert called == [(1, cancel)]
    assert result.pts_list == (900, 925)
    assert result.time_base == Fraction(1, 90000)


def test_backend_forwards_cancellation_to_both_pyav_probe_paths(monkeypatch, tmp_path):
    pytest.importorskip("av")
    from video_analyzer.adapters import backend
    from video_analyzer.adapters.pyav import probe

    calls = []
    cancel = CancelToken()
    monkeypatch.setattr(backend, "select_backend", lambda prefer: backend.Backend.PYAV)
    monkeypatch.setattr(probe, "probe_media",
                        lambda path, *, cancel: calls.append(("media", cancel)))
    monkeypatch.setattr(probe, "probe_frame_timestamps",
                        lambda path, *, track_index, cancel:
                        calls.append(("timestamps", track_index, cancel)))
    backend.probe_media(tmp_path / "input", cancel=cancel)
    backend.probe_frame_timestamps(tmp_path / "input", track_index=1, cancel=cancel)
    assert calls == [("media", cancel), ("timestamps", 1, cancel)]


def test_native_pyav_probe_observes_cancellation_during_open(fixture_path):
    pytest.importorskip("av")
    from video_analyzer.adapters.pyav.probe import probe_media

    cancel = CancelAfterChecks(5)
    with pytest.raises(Cancelled):
        probe_media(fixture_path("basic.h264"), cancel=cancel)
    assert cancel.checks >= 5


def test_timestamp_scan_stops_between_packets_and_closes_input(tmp_path, monkeypatch):
    av = pytest.importorskip("av")
    from video_analyzer.adapters.pyav.probe import probe_frame_timestamps

    source = tmp_path / "input.mp4"
    source.write_bytes(b"placeholder")
    cancel = CancelToken()
    closed = []
    inputs = []

    def packets(stream):
        yield SimpleNamespace(pts=1, dts=0)
        cancel.cancel()
        yield SimpleNamespace(pts=2, dts=1)
        pytest.fail("timestamp scan continued after cancellation")

    def open_input(file):
        inputs.append(file)
        return SimpleNamespace(streams=[SimpleNamespace(type="video")],
                               demux=packets, close=lambda: closed.append(True))

    monkeypatch.setattr(av, "open", open_input)
    with pytest.raises(Cancelled):
        probe_frame_timestamps(source, cancel=cancel)
    assert closed == [True]
    assert inputs[0]._source.closed
