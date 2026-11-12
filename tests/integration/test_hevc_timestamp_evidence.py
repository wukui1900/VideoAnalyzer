"""Real HEVC BSF/decoded-frame cross-checks, separate from output identity."""
from hashlib import sha256
import json
import subprocess

import pytest

from video_analyzer.core.session import AnalysisSession
from video_analyzer.export.json_export import build_report


def decoded_reference(path,ordinal=0):
    result=subprocess.run(['ffprobe','-v','error','-select_streams',f'v:{ordinal}','-show_frames',
        '-show_entries','frame=pts,pkt_pos','-of','json',str(path)],capture_output=True,text=True,check=True)
    return json.loads(result.stdout)['frames']


def check_source(session,path):
    session.build_index()
    es=session.es
    assert es.extraction_lineage.es_sha256==sha256(es.read_bytes()).hexdigest()
    by_position={}
    for e in session.index.entries:
        proof=e.timestamp_association
        assert proof is not None and e.timestamp_status=='verified'
        assert proof.vps_ref in session.index.parse_result.store.vps_versions
        row=es.timestamps.records[proof.packet_ordinal]
        assert (e.pts,e.dts)==(row.pts,row.dts)
        assert proof.nal_indices==e.nal_indices
        by_position[row.byte_offset]=e
    frames=decoded_reference(path,es.timestamps.video_ordinal)
    assert frames
    for frame in frames:
        entry=by_position[int(frame['pkt_pos'])]
        if entry.pts is not None:assert entry.pts==frame['pts']
    # A coded picture need not produce output (edit lists/discard). Do not
    # require all packets to appear in the decoded-frame reference.
    assert len(frames)<=len(session.index.entries)
    return build_report(session)


@pytest.mark.parametrize('name',['hevc_basic.mp4','hevc_basic.mkv','hevc_basic.ts'])
def test_container_hevc_timing_matches_raw_packets_and_decoded_frame_sources(fixture_path,name):
    path=fixture_path(name)
    with AnalysisSession.open(path) as session:
        report=check_source(session,path)
        assert report['schema_version']=='1.5'
        keys={(ps['ps_id'],ps['version']) for ps in report['parameter_sets'] if ps['kind']=='vps'}
        assert keys and all(tuple(e['timestamp_association']['vps_ref']) in keys for e in report['frame_index'])


def test_real_independent_multislices_and_suffix_sei_remain_one_au(tmp_path):
    path=tmp_path/'slices-hash.mp4'
    run=subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',
        'testsrc2=size=128x128:rate=25:duration=0.16','-c:v','libx265','-preset','fast',
        '-x265-params','log-level=error:pools=1:frame-threads=1:slices=2:hash=1',
        '-video_track_timescale','90000',str(path)],capture_output=True,text=True,timeout=30)
    assert run.returncode==0,run.stderr
    with AnalysisSession.open(path) as session:
        check_source(session,path)
        assert any(e.slice_count>1 for e in session.index.entries)
        nals=session.index.parse_result.raw_nals
        suffixes=[i for i,n in enumerate(nals) if n.nal_type==40]
        assert suffixes
        for i in suffixes:
            previous=next(n for n in reversed(nals[:i]) if n.is_vcl)
            assert nals[i].au_index==previous.au_index


def test_main10_raw_remux_preserves_time_and_format_scope(fixture_path,tmp_path):
    path=tmp_path/'main10.mp4'
    run=subprocess.run(['ffmpeg','-v','error','-y','-r','25','-i',str(fixture_path('hevc_10bit.h265')),
        '-c:v','copy','-video_track_timescale','90000',str(path)],capture_output=True,text=True,timeout=30)
    assert run.returncode==0,run.stderr
    with AnalysisSession.open(path) as session:
        check_source(session,path)
        assert all(s.general_profile_idc==2 and s.bit_depth_luma==10 for s in session.index.parse_result.store.sps_versions.values())


def test_audio_first_two_hevc_video_tracks_have_independent_clock_and_sources(tmp_path):
    path=tmp_path/'two-hevc.mp4'
    run=subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=duration=0.4',
        '-f','lavfi','-i','testsrc2=size=96x64:rate=25:duration=0.4',
        '-map','0:a','-map','1:v','-map','1:v','-c:a','aac','-c:v','libx265','-preset','fast',
        '-x265-params','log-level=error:pools=1:frame-threads=1:bframes=2',
        '-video_track_timescale','90000','-shortest',str(path)],capture_output=True,text=True,timeout=30)
    assert run.returncode==0,run.stderr
    for absolute in (1,2):
        with AnalysisSession.open(path,track_index=absolute) as session:
            check_source(session,path)
            assert all(e.timestamp_association.stream_index==absolute and e.timestamp_association.time_base=='1/90000'
                       for e in session.index.entries)
            assert any(e.dts is not None and e.dts<0 for e in session.index.entries)
            pts=[e.pts for e in session.index.entries]
            assert pts!=sorted(pts)


def test_vfr_nonzero_start_has_original_ticks_without_display_order_inference(tmp_path):
    path=tmp_path/'vfr-hevc.mp4'
    run=subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',
        'testsrc2=size=96x64:rate=25:duration=0.4','-vf',r'setpts=PTS+1/TB+if(gte(N\,4)\,0.08/TB\,0)',
        '-fps_mode','vfr','-c:v','libx265','-preset','fast',
        '-x265-params','log-level=error:pools=1:frame-threads=1:bframes=2',
        '-video_track_timescale','90000',str(path)],capture_output=True,text=True,timeout=30)
    assert run.returncode==0,run.stderr
    with AnalysisSession.open(path) as session:
        check_source(session,path)
        pts=sorted(e.pts for e in session.index.entries)
        assert pts[0]==90000 and len({b-a for a,b in zip(pts,pts[1:])})>1
