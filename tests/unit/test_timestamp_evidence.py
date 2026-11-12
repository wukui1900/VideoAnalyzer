from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.models.enums import AvailabilityState, ContainerKind
from video_analyzer.models.stream import MediaSource, PacketTimestamp, StreamTimestamps, TrackInfo


def ffprobe_payload():
    return dict(streams=[dict(index=3, id='0x102', time_base='1/90000')], packets=[
        dict(stream_index=3, pts='0', dts='-7200', duration=3600, pos='120', size='15'),
        dict(stream_index=3, dts='-3600', duration=3600, pos='180', size='20'),
        dict(stream_index=3, pts='10800', duration=7200, size='30'),
        dict(stream_index=3, pos='280', size='25'),
        dict(stream_index=3, pts='7200', dts='3600', duration=3600, pos='310', size='10')])


def test_ffprobe_keeps_missing_slots_negative_ticks_and_actual_stream_clock(tmp_path, monkeypatch):
    from video_analyzer.adapters.ffmpeg import probe
    calls = []
    def run(argv, **kwargs):calls.append(argv);return ffprobe_payload()
    monkeypatch.setattr(probe, 'run_json', run)
    value = probe.probe_packet_timestamps(tmp_path/'multi.mp4', track_index=1)
    assert '-show_packets' in calls[0] and 'v:1' in calls[0]
    assert value.pts_list == (0, None, 10800, None, 7200)
    assert value.dts_list == (-7200, -3600, None, None, 3600)
    assert value.time_base == Fraction(1,90000) and value.stream_index == 3 and value.track_id == 0x102
    assert value.video_ordinal == 1 and value.records[1].byte_offset == 180
    assert value.records[3].size_bytes == 25 and value.provider == 'ffprobe'
    assert value.source_path == (tmp_path/'multi.mp4').resolve()


@pytest.mark.parametrize('clock', [None, '0/0', '0/25', '-1/90000', 'invalid'])
def test_missing_clock_stays_unknown_even_with_known_ticks(tmp_path, monkeypatch, clock):
    from video_analyzer.adapters.ffmpeg import probe
    data = ffprobe_payload();data['streams'][0]['time_base'] = clock
    monkeypatch.setattr(probe, 'run_json', lambda *a, **kw:data)
    value = probe.probe_packet_timestamps(tmp_path/'input')
    assert value.time_base is None and value.pts_at(0) == 0


@pytest.mark.parametrize('bad', ['N/A', True, 1.5])
def test_malformed_numeric_fields_are_missing_not_rounded(tmp_path, monkeypatch, bad):
    from video_analyzer.adapters.ffmpeg import probe
    data=ffprobe_payload();data['packets'][0]['pts']=bad
    monkeypatch.setattr(probe, 'run_json', lambda *a, **kw:data)
    assert probe.probe_packet_timestamps(tmp_path/'input').records[0].pts is None


def test_foreign_track_is_rejected_and_cancel_is_propagated(tmp_path, monkeypatch):
    from video_analyzer.adapters.ffmpeg import probe
    data = ffprobe_payload();data['packets'][1]['stream_index']=0
    monkeypatch.setattr(probe, 'run_json', lambda *a, **kw:data)
    with pytest.raises(ValueError, match='其他轨道'):probe.probe_packet_timestamps(tmp_path/'input')
    token = CancelToken();token.cancel()
    with pytest.raises(Cancelled):probe.probe_packet_timestamps(tmp_path/'input', cancel=token)


def test_pyav_retains_untimed_payload_and_ambiguous_empty_record(tmp_path, monkeypatch):
    from video_analyzer.adapters.pyav import probe
    stream = SimpleNamespace(type='video', index=3, id=12, time_base=Fraction(1,90000))
    audio = SimpleNamespace(type='audio')
    other = SimpleNamespace(type='video')
    packets = [SimpleNamespace(pts=0,dts=-3600,duration=3600,size=10,pos=100),
        SimpleNamespace(pts=None,dts=None,duration=0,size=50,pos=120),
        SimpleNamespace(pts=7200,dts=0,duration=7200,size=20,pos=170),
        SimpleNamespace(pts=None,dts=None,duration=0,size=0,pos=None)]
    selected = []
    @contextmanager
    def open_input(*args):
        yield SimpleNamespace(streams=[audio,other,stream],demux=lambda s:selected.append(s) or iter(packets))
    monkeypatch.setattr(probe, '_open_container', open_input)
    value = probe.probe_packet_timestamps(tmp_path/'multi.mp4', track_index=1)
    assert selected == [stream] and value.stream_index == 3 and value.track_id == 12
    assert value.pts_list == (0, None, 7200, None) and value.dts_list == (-3600, None, 0, None)
    assert value.records[1].kind == 'packet' and value.records[3].kind == 'empty_or_flush'
    assert value.time_base == Fraction(1,90000)


def test_dts_only_and_all_missing_are_separate_from_record_inventory(monkeypatch, tmp_path):
    from video_analyzer.adapters.ffmpeg import probe
    data = ffprobe_payload()
    for row in data['packets']:row.pop('pts', None)
    monkeypatch.setattr(probe, 'run_json', lambda *a, **kw:data)
    value = probe.probe_packet_timestamps(tmp_path/'input')
    assert value.availability.ok and value.pts_list == (None,)*5 and value.dts_at(0) == -7200
    for row in data['packets']:row.pop('dts', None)
    value = probe.probe_packet_timestamps(tmp_path/'input')
    assert not value.availability.ok and len(value.records) == 5


def test_legacy_arrays_migrate_without_inventing_alignment_or_clock():
    old = dict(availability='available', pts_list=[0,7200],dts_list=[-3600,0,3600],time_base='1/25')
    value = StreamTimestamps.model_validate(old)
    assert value.records is None and value.time_base is None and value.frame_mapping == 'unverified'
    assert value.legacy_declared_time_base == '1/25'
    assert value.pts_list == (0,7200) and value.dts_list == (-3600,0,3600)
    restored = StreamTimestamps.model_validate_json(value.model_dump_json())
    assert restored == value and value.to_contract_dict()['legacy_dts_list'] == [-3600,0,3600]


def test_metadata_only_historical_timestamp_is_not_upgraded_to_a_real_clock():
    value=StreamTimestamps.model_validate(dict(availability='available',time_base='1/25',reason_zh='旧报告原说明'))
    assert value.provider == 'legacy' and value.time_base is None and value.records is None
    assert value.legacy_declared_time_base == '1/25' and '旧报告原说明' in value.reason_zh


@pytest.mark.parametrize('declared', ['N/A','0/0','-1/25'])
def test_unusable_legacy_clock_is_retained_as_an_opaque_claim(declared):
    value = StreamTimestamps.model_validate(dict(schema_version='1.1',availability='available',
        pts_list=[0,None,3],dts_list=[None,0],time_base=declared))
    assert value.time_base is None and value.legacy_declared_time_base == declared
    assert value.pts_list == (0,None,3) and value.dts_list == (None,0)


def test_packet_probe_fallback_keeps_one_provider_and_never_retries_cancellation(monkeypatch, tmp_path):
    from video_analyzer.adapters import backend
    from video_analyzer.adapters.pyav import probe as av
    from video_analyzer.adapters.ffmpeg import probe as ff
    monkeypatch.setattr(backend,'select_backend',lambda prefer:backend.Backend.PYAV)
    def broken(*args,**kwargs):raise av.ProbeError('native scan failed')
    monkeypatch.setattr(av,'probe_packet_timestamps',broken)
    calls=[]
    expected=StreamTimestamps(availability='available',records=(PacketTimestamp(0,0,-1),),
        provider='ffprobe',record_unit='container_packet',stream_index=0,time_base=Fraction(1,90000))
    def fallback(*args,**kwargs):calls.append(kwargs);return expected
    monkeypatch.setattr(ff,'probe_packet_timestamps',fallback)
    assert backend.probe_packet_timestamps(tmp_path/'input') is expected and len(calls)==1
    def cancelled(*args,**kwargs):raise Cancelled()
    monkeypatch.setattr(av,'probe_packet_timestamps',cancelled)
    with pytest.raises(Cancelled):backend.probe_packet_timestamps(tmp_path/'input')
    assert len(calls)==1


@pytest.mark.parametrize('light', [False, True])
def test_index_never_assigns_packet_ordinals_to_frames(fixture_path, tmp_path, light):
    from video_analyzer.core.session import AnalysisSession
    from video_analyzer.core.index_builder import build_index
    with AnalysisSession.open(fixture_path('basic.mp4')) as session:
        records = tuple(PacketTimestamp(i, i*3600, (i-2)*3600) for i in range(60))
        timestamps = StreamTimestamps(availability='available',records=records,time_base=Fraction(1,90000),
            provider='ffprobe',record_unit='container_packet',stream_index=0)
        es = session.es.model_copy(update={'timestamps':timestamps})
        index = build_index(es, light=light)
        assert index.frame_count == len(records)
        assert all(row.pts is None and row.dts is None and row.timestamp_status=='unverified' for row in index.entries)


def test_selected_track_mismatch_degrades_timing_without_losing_video(tmp_path, monkeypatch):
    from video_analyzer.demux import ffmpeg_demux as demux
    track = TrackInfo(index=3,codec='h264',frame_rate=Fraction(25))
    source = MediaSource(path=tmp_path/'source',container=ContainerKind.MP4,size_bytes=0,tracks=(track,))
    monkeypatch.setattr(demux,'probe_packet_timestamps',lambda *a,**kw:StreamTimestamps(
        availability='available',records=(PacketTimestamp(0,1,0),),time_base=Fraction(1,90000),stream_index=1))
    issues=[]
    result=demux._collect_timestamps(source,track,cancel=None,issues=issues)
    assert not result.availability.ok and issues[0].code == 'INPUT_TIMESTAMP_PROBE_FAILED'


@pytest.mark.parametrize('numerator,denominator,expected', [(90000,3600,Fraction(1,25)),(0,1,None),(25,0,None)])
def test_ivf_header_clock_and_record_positions_are_preserved(tmp_path, numerator, denominator, expected):
    import struct
    from video_analyzer.demux.ffmpeg_demux import extract_es
    source_path=tmp_path/'input.ivf'
    header=struct.pack('<4sHH4sHHIIII',b'DKIF',0,32,b'AV01',64,48,numerator,denominator,2,0)
    payload=b'\x12\x00'
    source_path.write_bytes(header+struct.pack('<IQ',len(payload),0)+payload+struct.pack('<IQ',len(payload),5)+payload)
    track=TrackInfo(index=0,codec='av1',frame_rate=Fraction(30),is_supported=True)
    source=MediaSource(path=source_path,container=ContainerKind.IVF,size_bytes=source_path.stat().st_size,tracks=(track,))
    stream=extract_es(source,track,out_path=tmp_path/'output.obu')
    assert stream.timestamps.time_base == expected
    assert stream.timestamps.pts_list == (0,5) and stream.timestamps.dts_list == (None,None)
    assert [row.byte_offset for row in stream.timestamps.records] == [32,46]
    assert stream.timestamps.record_unit == 'ivf_frame_record' and stream.timestamps.frame_mapping == 'unverified'
