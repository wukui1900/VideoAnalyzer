"""Reject superficially matching packet/frame counts and altered snapshots."""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.core.index_builder import StreamIndex, build_index, build_index_iter
from video_analyzer.core.timestamp_association import resolve_frame_times
from video_analyzer.models.enums import AvailabilityState
from video_analyzer.models.stream import ElementaryStream, ExtractionLineage, PacketESSpan, PacketTimestamp, StreamTimestamps
from video_analyzer.syntax.h264.parser import parse_stream


def stream_for(path, raw, *, cuts=(), ticks=None, clock=Fraction(1, 90000)):
    positions = (0, *cuts, len(raw))
    spans = tuple(PacketESSpan(i, start, end-start) for i, (start, end) in
                  enumerate(zip(positions, positions[1:])))
    rows = tuple(PacketTimestamp(i, *(ticks[i] if ticks is not None else (90000+i*3600, 82800+i*3600)),
                                3600, i*100, span.size_bytes) for i, span in enumerate(spans))
    return ElementaryStream(codec='h264', data_path=path, size_bytes=len(raw), origin_track=3,
        timestamps=StreamTimestamps(provider='pyav', stream_index=3, records=rows, time_base=clock,
            record_unit='container_packet', availability=AvailabilityState.AVAILABLE),
        extraction_lineage=ExtractionLineage(status='recorded',provider='pyav',stream_index=3,
            transform='h264_mp4toannexb',es_sha256=sha256(raw).hexdigest(),es_size_bytes=len(raw),spans=spans))


@pytest.fixture
def single(tmp_path, fixture_path):
    raw=fixture_path('edge_single_frame.h264').read_bytes()
    path=tmp_path/'single.h264';path.write_bytes(raw)
    return path,raw


def test_full_index_has_snapshot_and_packet_audit_reference(single):
    path,raw=single
    es=stream_for(path,raw)
    entry=build_index(es,light=False).entries[0]
    assert (entry.pts,entry.dts,entry.timestamp_status)==(90000,82800,'verified')
    proof=entry.timestamp_association
    assert proof.stream_index==3 and proof.packet_ordinal==0 and proof.time_base=='1/90000'
    assert proof.es_sha256==sha256(raw).hexdigest() and proof.nal_indices==entry.nal_indices
    assert proof.sps_ref==entry.sps_ref and proof.pps_ref==entry.pps_ref
    light=build_index(es,light=True).entries[0]
    assert light.pts is None and light.timestamp_association is None and '轻量' in light.timestamp_reason_zh


@pytest.mark.parametrize('ticks', [[(0,None)],[(None,-3600)],[(None,None)]])
def test_missing_raw_fields_stay_missing_without_zero_fill(single,ticks):
    path,raw=single
    e=build_index(stream_for(path,raw,ticks=ticks)).entries[0]
    assert (e.pts,e.dts)==ticks[0]
    assert e.timestamp_status==('unavailable' if ticks[0]==(None,None) else 'verified')
    assert e.timestamp_association is not None


def test_unknown_time_base_does_not_publish_ticks(single):
    path,raw=single
    e=build_index(stream_for(path,raw,clock=None)).entries[0]
    assert e.pts is None and e.timestamp_association is None and '时间基' in e.timestamp_reason_zh


@pytest.mark.parametrize('mode',['digest','size','track','provider','transform','gap','duplicate','omitted'])
def test_invalid_evidence_is_rechecked_even_when_model_copy_bypasses_validation(single,mode):
    path,raw=single
    es=stream_for(path,raw)
    changes={}
    if mode=='digest':changes['es_sha256']='0'*64
    elif mode=='size':changes['es_size_bytes']=len(raw)+1
    elif mode=='track':changes['stream_index']=1
    elif mode=='provider':es=es.model_copy(update={'timestamps':es.timestamps.model_copy(update={'provider':'ffprobe'})})
    elif mode=='transform':changes['transform']='hevc_mp4toannexb'
    elif mode=='gap':changes['spans']=(PacketESSpan(0,1,len(raw)),)
    elif mode=='duplicate':changes['spans']=(PacketESSpan(0,0,len(raw)//2),PacketESSpan(0,len(raw)//2,len(raw)-len(raw)//2))
    else:changes['spans']=()
    es=es.model_copy(update={'extraction_lineage':es.extraction_lineage.model_copy(update=changes)})
    e=build_index(es).entries[0]
    assert e.pts is None and e.dts is None and e.timestamp_association is None


def test_in_place_es_change_is_detected_even_when_size_is_unchanged(single):
    path,raw=single
    es=stream_for(path,raw)
    changed=bytearray(raw);changed[-1]^=1;path.write_bytes(changed)
    e=build_index(es).entries[0]
    assert e.pts is None and '摘要' in e.timestamp_reason_zh


def test_change_during_generator_progress_revokes_association(single):
    path,raw=single
    generator=build_index_iter(stream_for(path,raw))
    for item in generator:
        if isinstance(item,StreamIndex):
            e=item.entries[0]
            assert e.pts is None and e.timestamp_association is None and '发生变化' in e.timestamp_reason_zh
        elif item.stage_zh=='建立帧索引':
            # This event is emitted after the association has been computed.
            changed=bytearray(raw);changed[-1]^=1;path.write_bytes(changed)


def test_one_packet_with_many_pictures_is_ambiguous(fixture_path):
    path=fixture_path('basic.h264');raw=path.read_bytes()
    entries=build_index(stream_for(path,raw)).entries
    assert len(entries)==60
    assert all(e.pts is None and '多个访问单元' in e.timestamp_reason_zh for e in entries)


def test_one_picture_split_across_payload_packets_is_ambiguous(single):
    path,raw=single
    entries=build_index(stream_for(path,raw,cuts=(len(raw)//2,))).entries
    assert len(entries)==1 and entries[0].pts is None and '多个包' in entries[0].timestamp_reason_zh


@pytest.mark.parametrize('mutation',['field','fmo','redundant','extension','inconsistent','duplicate_picture'])
def test_full_picture_identity_is_independently_checked(fixture_path,mutation):
    path=fixture_path('edge_multi_slice.h264');raw=path.read_bytes()
    parsed=parse_stream(raw)
    by_au=parsed.slices_by_au();first_au=min(by_au);slices=by_au[first_au]
    assert len(slices)>1
    # One payload per existing AU, so packet-count and boundary checks alone
    # would pass. Alter semantic evidence without altering those byte spans.
    offsets=[]
    last=parsed.raw_nals[0].au_index
    for n in parsed.raw_nals:
        if n.au_index!=last:
            offsets.append(n.start_code_offset);last=n.au_index
    es=stream_for(path,raw,cuts=tuple(offsets))
    first=slices[0]
    if mutation=='field':
        sps=parsed.store.sps_versions[first.sps_key]
        parsed.store.sps_versions[first.sps_key]=replace(sps,frame_mbs_only_flag=0)
    elif mutation in ('fmo','redundant'):
        pps=parsed.store.pps_versions[first.pps_key]
        change={'num_slice_groups':2} if mutation=='fmo' else {'redundant_pic_cnt_present_flag':1}
        parsed.store.pps_versions[first.pps_key]=replace(pps,**change)
    elif mutation=='extension':
        parsed.raw_nals[0]=replace(parsed.raw_nals[0],nal_type=14)
    elif mutation=='inconsistent':
        target=slices[1];target.header=replace(target.header,frame_num=target.header.frame_num+1)
    else:
        # Make adjacent AUs claim the same primary picture identity.
        second=by_au[sorted(by_au)[1]]
        source_nal=next(n for n in parsed.nals if n.index==first.nal_index)
        for target in second:
            target.header=replace(first.header,first_mb_in_slice=target.header.first_mb_in_slice)
            target.nal_type=first.nal_type
            next(n for n in parsed.nals if n.index==target.nal_index).nal_ref_idc=source_nal.nal_ref_idc
    result=resolve_frame_times(es,raw,parsed,light=False)
    target_au=sorted(by_au)[1] if mutation=='duplicate_picture' else first_au
    assert result.for_au(target_au).pts is None and result.for_au(target_au).timestamp_association is None


def test_hash_verification_observes_cancellation(single):
    path,raw=single
    token=CancelToken();token.cancel()
    with pytest.raises(Cancelled):
        resolve_frame_times(stream_for(path,raw),raw,parse_stream(raw),light=False,cancel=token)


def test_replaced_snapshot_path_revokes_time_association(single):
    import os
    if os.name=='nt':
        pytest.skip('Windows replacement of an actively mapped file needs native handle validation')
    path,raw=single
    generator=build_index_iter(stream_for(path,raw))
    for item in generator:
        if isinstance(item,StreamIndex):
            assert all(e.pts is None and e.timestamp_association is None for e in item.entries)
            assert '发生变化' in item.entries[0].timestamp_reason_zh
        elif item.stage_zh=='建立帧索引':
            replacement=path.with_suffix('.new');replacement.write_bytes(raw)
            replacement.replace(path)


def test_cancellation_during_digest_does_not_publish_partial_proof(single,monkeypatch):
    from video_analyzer.core import timestamp_association as module
    path,raw=single
    token=CancelToken();updated=[]
    real=sha256()
    class Digest:
        def update(self,data):
            real.update(data);updated.append(True);token.cancel()
        def hexdigest(self):
            pytest.fail('digest completed despite cancellation')
    monkeypatch.setattr(module,'sha256',Digest)
    with pytest.raises(Cancelled):
        resolve_frame_times(stream_for(path,raw),raw,parse_stream(raw),light=False,cancel=token)
    assert updated


@pytest.mark.parametrize('value',['1/0','0','-1/90000','N/A'])
def test_proof_rejects_invalid_clock_as_validation_error(single,value):
    from pydantic import ValidationError
    from video_analyzer.models.frame import FrameTimestampAssociation
    path,raw=single
    entry=build_index(stream_for(path,raw)).entries[0]
    fields=entry.timestamp_association.model_dump();fields['time_base']=value
    with pytest.raises(ValidationError):FrameTimestampAssociation(**fields)


@pytest.mark.parametrize('invalid',['slice_type','idr_pic_id','idr_frame_num','idr_reference'])
def test_invalid_idr_headers_are_not_promoted_by_consistent_identity(single,invalid):
    path,raw=single
    parsed=parse_stream(raw)
    assert parsed.slices and all(s.nal_type==5 for s in parsed.slices)
    for s in parsed.slices:
        if invalid=='slice_type':s.header=replace(s.header,slice_type_raw=100)
        elif invalid=='idr_pic_id':s.header=replace(s.header,idr_pic_id=65536)
        elif invalid=='idr_frame_num':s.header=replace(s.header,frame_num=1)
        else:next(n for n in parsed.nals if n.index==s.nal_index).nal_ref_idc=0
    result=resolve_frame_times(stream_for(path,raw),raw,parsed,light=False)
    assert all(value.pts is None and value.timestamp_association is None for value in result.by_au.values())
