import json
from fractions import Fraction
import subprocess

import pytest

from video_analyzer.adapters.ffmpeg.probe import probe_packet_timestamps as cli_probe
from video_analyzer.adapters.pyav.probe import probe_packet_timestamps as av_probe
from video_analyzer.core.session import AnalysisSession
from video_analyzer.export.json_export import build_report


@pytest.fixture
def multiplexed(tmp_path):
    target = tmp_path/'audio-first.mp4'
    process = subprocess.run(['ffmpeg','-v','error','-y',
        '-f','lavfi','-i','sine=frequency=440:duration=0.4',
        '-f','lavfi','-i','testsrc2=size=64x48:rate=25:duration=0.4',
        '-map','0:a','-map','1:v','-map','1:v','-c:a','aac','-c:v','libx264',
        '-preset','fast','-bf','2','-g','10','-video_track_timescale','90000','-shortest',str(target)],
        capture_output=True,text=True,timeout=30)
    assert process.returncode == 0,process.stderr
    return target


def test_real_audio_first_two_video_tracks_preserve_clock_and_packet_evidence(multiplexed):
    pytest.importorskip('av')
    for ordinal, absolute in ((0,1),(1,2)):
        cli = cli_probe(multiplexed,track_index=ordinal)
        av = av_probe(multiplexed,track_index=ordinal)
        assert cli.stream_index == av.stream_index == absolute
        assert cli.time_base == av.time_base == Fraction(1,90000)
        assert cli.video_ordinal == av.video_ordinal == ordinal
        packets = tuple(row for row in av.records if row.kind == 'packet')
        assert cli.records == packets
        assert len(cli.records) == 10 and cli.records[0].pts == 0 and cli.records[0].dts < 0
        assert [row.pts for row in cli.records] != sorted(row.pts for row in cli.records)
    with AnalysisSession.open(multiplexed,track_index=2) as session:
        session.build_index()
        assert session.track.index == 2 and session.track.frame_rate == Fraction(25)
        assert session.track.time_base == session.es.timestamps.time_base == Fraction(1,90000)
        assert session.es.timestamps.stream_index == 2
        report = build_report(session)
        assert report['schema_version'] == '1.3'
        timestamps = report['elementary_stream']['timestamps']
        assert timestamps['time_base'] == '1/90000' and timestamps['frame_mapping'] == 'unverified'
        assert all(row['pts'] is None and row['dts'] is None for row in report['frame_index'])
        lineage = report['elementary_stream']['extraction_lineage']
        from hashlib import sha256
        assert lineage['status'] == 'recorded' and lineage['stream_index'] == 2
        assert lineage['es_sha256'] == sha256(session.es.read_bytes()).hexdigest()
        assert len(lineage['spans']) == 10 and lineage['frame_mapping'] == 'unverified'
        assert sum(span['size_bytes'] for span in lineage['spans']) == session.es.size_bytes
        # Extraction snapshots and an independent source probe agree, including
        # the final ambiguous empty emission. Spans refer only to payload rows.
        assert session.es.timestamps.records == av_probe(multiplexed, track_index=1).records


def test_real_vfr_and_nonzero_start_preserve_source_values(tmp_path):
    path = tmp_path/'vfr.mp4'
    result = subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',
        'testsrc2=size=64x48:rate=25:duration=0.4','-vf',
        r'setpts=PTS+1/TB+if(gte(N\,4)\,0.08/TB\,0)',
        '-fps_mode','vfr','-c:v','libx264','-bf','2','-video_track_timescale','90000',str(path)],
        capture_output=True,text=True,timeout=30)
    assert result.returncode == 0,result.stderr
    direct = subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-show_packets',
        '-show_entries','packet=pts,dts','-of','json',str(path)],capture_output=True,text=True,check=True)
    expected = json.loads(direct.stdout)['packets']
    value = cli_probe(path)
    assert value.time_base == Fraction(1,90000)
    assert [row.pts for row in value.records] == [row.get('pts') for row in expected]
    assert [row.dts for row in value.records] == [row.get('dts') for row in expected]
    with AnalysisSession.open(path) as session:
        session.build_index()
        assert session.es.extraction_lineage.status == 'recorded'
        assert [row.pts for row in session.es.timestamps.records if row.kind == 'packet'] == [row['pts'] for row in expected]
        assert all(entry.pts is None and entry.timestamp_status == 'unverified' for entry in session.index.entries)
    pts = sorted(row.pts for row in value.records)
    assert pts[0] == 90000 and len({b-a for a,b in zip(pts,pts[1:])}) > 1
