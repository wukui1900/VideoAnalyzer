"""Single-layer HEVC admission and semantic rejection independent of counts."""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256

import pytest
from pydantic import ValidationError

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.core.index_builder import build_index
from video_analyzer.core.timestamp_association import resolve_frame_times
from video_analyzer.models.enums import AvailabilityState, ParseState
from video_analyzer.models.frame import FrameTimestampAssociation
from video_analyzer.models.stream import ElementaryStream, ExtractionLineage, PacketESSpan, PacketTimestamp, StreamTimestamps
from video_analyzer.syntax.hevc.parser import parse_stream
from video_analyzer.syntax.nal_scanner import assign_access_units, scan


def evidence(path, raw, *, cuts=None, ticks=None):
    parsed=parse_stream(raw)
    if cuts is None:
        cuts=[];previous=parsed.raw_nals[0].au_index
        for n in parsed.raw_nals:
            if n.au_index!=previous:cuts.append(n.start_code_offset);previous=n.au_index
    edges=(0,*cuts,len(raw))
    spans=tuple(PacketESSpan(i,a,b-a) for i,(a,b) in enumerate(zip(edges,edges[1:])))
    rows=tuple(PacketTimestamp(i,*(ticks[i] if ticks else (90000+i*3600,82800+i*3600)),
                               3600,i*100,span.size_bytes) for i,span in enumerate(spans))
    es=ElementaryStream(codec='hevc',data_path=path,size_bytes=len(raw),origin_track=3,
        timestamps=StreamTimestamps(provider='pyav',stream_index=3,time_base=Fraction(1,90000),
            records=rows,record_unit='container_packet',availability=AvailabilityState.AVAILABLE),
        extraction_lineage=ExtractionLineage(status='recorded',provider='pyav',stream_index=3,
            transform='hevc_mp4toannexb',es_sha256=sha256(raw).hexdigest(),es_size_bytes=len(raw),spans=spans))
    return es,parsed


@pytest.fixture
def scene(tmp_path,fixture_path):
    raw=fixture_path('hevc_multi_slice.h265').read_bytes()
    path=tmp_path/'multi.hevc';path.write_bytes(raw)
    es,parsed=evidence(path,raw)
    assert len(parsed.slices_by_au()[0])>1
    return es,raw,parsed


def test_full_hevc_proof_includes_real_vps_reference(scene):
    es,raw,parsed=scene
    index=build_index(es)
    assert len(index.entries)>1
    for e in index.entries:
        proof=e.timestamp_association
        assert e.timestamp_status=='verified'
        assert proof.verification_contract=='hevc-full-single-layer-progressive-v1'
        assert proof.schema_version=='1.1' and proof.subject=='primary_coded_picture'
        assert proof.vps_ref in parsed.store.vps_versions
        assert (e.pts,e.dts)==(es.timestamps.records[proof.packet_ordinal].pts,es.timestamps.records[proof.packet_ordinal].dts)
    assert all(e.pts is None and e.timestamp_association is None for e in build_index(es,light=True).entries)


@pytest.mark.parametrize('change',['profile','field','progressive_unknown','sps_extension','pps_extension',
    'vps_extension','dependent_enabled','tiles','header_extension','extra_bits','multilayer_vps',
    'missing_vps','redefined_vps','future_vps','wrong_vps_nal','wrong_sps_graph','multilayer_nal'])
def test_unsupported_parameter_or_layer_scope_is_unknown(scene,change):
    es,raw,parsed=scene
    first=parsed.slices[0];sps=parsed.store.sps_versions[first.sps_key];pps=parsed.store.pps_versions[first.pps_key]
    key=next(iter(parsed.store.vps_versions));vps=parsed.store.vps_versions[key]
    if change=='profile':parsed.store.sps_versions[first.sps_key]=replace(sps,general_profile_idc=4)
    elif change=='field':sps.root.find('field_seq_flag').value=1
    elif change=='progressive_unknown':sps.root.find('general_progressive_source_flag').value=None
    elif change=='sps_extension':sps.root.find('sps_extension_present_flag').value=1
    elif change=='pps_extension':pps.root.find('pps_extension_present_flag').value=1
    elif change=='vps_extension':vps.root.find('vps_extension_flag').value=1
    elif change=='multilayer_vps':parsed.store.vps_versions[key]=replace(vps,vps_max_layers=2)
    elif change=='missing_vps':parsed.store.vps_versions.clear()
    elif change=='redefined_vps':
        parsed.store.vps_versions[(key[0],2)]=vps;parsed.store.vps_nal_index[(key[0],2)]=0
    elif change=='future_vps':parsed.store.vps_nal_index[key]=10**6
    elif change=='wrong_vps_nal':parsed.store.vps_nal_index[key]=parsed.store.sps_nal_index[first.sps_key]
    elif change=='wrong_sps_graph':parsed.store.pps_versions[first.pps_key]=replace(pps,pps_seq_parameter_set_id=99)
    elif change=='multilayer_nal':parsed.raw_nals[0]=replace(parsed.raw_nals[0],nuh_layer_id=1)
    else:
        field={'dependent_enabled':'dependent_slice_segments_enabled_flag','tiles':'tiles_enabled_flag',
               'header_extension':'slice_segment_header_extension_present_flag','extra_bits':'num_extra_slice_header_bits'}[change]
        parsed.store.pps_versions[first.pps_key]=replace(pps,**{field:1})
    times=resolve_frame_times(es,raw,parsed,light=False)
    assert all(times.for_au(au).pts is None and times.for_au(au).timestamp_association is None
               for au in parsed.slices_by_au())


@pytest.mark.parametrize('change',['dependent','type','first_flag','address','duplicate_address','poc',
                                  'tid','zero_tid_plus1','failed_header','different_pps','output_flag'])
def test_bad_or_inconsistent_slice_identity_does_not_publish_time(scene,change):
    es,raw,parsed=scene
    slices=parsed.slices_by_au()[0];first=slices[0];target=slices[1]
    if change=='dependent':target.header=replace(target.header,dependent_slice_segment_flag=1)
    elif change=='type':target.header=replace(target.header,slice_type_raw=3)
    elif change=='first_flag':target.header=replace(target.header,first_slice_segment_in_pic_flag=1)
    elif change=='address':target.header=replace(target.header,slice_segment_address=10**6)
    elif change=='duplicate_address':target.header=replace(target.header,slice_segment_address=0)
    elif change=='poc':target.header=replace(target.header,slice_pic_order_cnt_lsb=1)
    elif change=='failed_header':next(n for n in parsed.nals if n.index==target.nal_index).parse_state=ParseState.FAILED
    elif change=='different_pps':target.header=replace(target.header,slice_pic_parameter_set_id=99)
    elif change=='output_flag':
        pps=parsed.store.pps_versions[first.pps_key]
        parsed.store.pps_versions[first.pps_key]=replace(pps,output_flag_present_flag=1)
    else:
        index=next(i for i,n in enumerate(parsed.raw_nals) if n.index==target.nal_index)
        parsed.raw_nals[index]=replace(parsed.raw_nals[index],temporal_id=-1 if change=='zero_tid_plus1' else 6)
    time=resolve_frame_times(es,raw,parsed,light=False).for_au(0)
    assert time.pts is None and time.timestamp_association is None and time.timestamp_reason_zh


@pytest.mark.parametrize('mode',['digest','provider','track','transform','gap','clock'])
def test_common_snapshot_and_provider_guards_apply_to_hevc(scene,mode):
    es,raw,parsed=scene
    if mode=='clock':es=es.model_copy(update={'timestamps':es.timestamps.model_copy(update={'time_base':None})})
    else:
        changes={'digest':{'es_sha256':'0'*64},'provider':{'provider':'unknown'},'track':{'stream_index':1},
                 'transform':{'transform':'h264_mp4toannexb'},'gap':{'spans':()}}[mode]
        es=es.model_copy(update={'extraction_lineage':es.extraction_lineage.model_copy(update=changes)})
    times=resolve_frame_times(es,raw,parsed,light=False)
    assert all(times.for_au(au).pts is None for au in parsed.slices_by_au())


def test_cross_packet_and_many_au_packets_are_ambiguous(scene):
    es,raw,parsed=scene
    combined,_=evidence(es.data_path,raw,cuts=())
    times=resolve_frame_times(combined,raw,parsed,light=False)
    assert all(times.for_au(au).pts is None for au in parsed.slices_by_au())
    cuts=[s.es_offset for s in es.extraction_lineage.spans[1:]]
    first_vcl=next(n for n in parsed.raw_nals if n.is_vcl)
    cuts.append(first_vcl.payload_offset+2)
    split,_=evidence(es.data_path,raw,cuts=tuple(sorted(cuts)))
    assert resolve_frame_times(split,raw,parsed,light=False).for_au(0).pts is None


@pytest.mark.parametrize('ticks',[(0,None),(None,-3600),(None,None)])
def test_missing_hevc_time_values_are_retained(scene,ticks):
    es,raw,parsed=scene
    rows=list(es.timestamps.records);rows[0]=replace(rows[0],pts=ticks[0],dts=ticks[1])
    es=es.model_copy(update={'timestamps':es.timestamps.model_copy(update={'records':tuple(rows)})})
    t=resolve_frame_times(es,raw,parsed,light=False).for_au(0)
    assert (t.pts,t.dts)==ticks and t.timestamp_association is not None
    assert t.timestamp_status==('unavailable' if ticks==(None,None) else 'verified')


def test_cancellation_does_not_emit_hevc_proof(scene):
    es,raw,parsed=scene
    token=CancelToken();token.cancel()
    with pytest.raises(Cancelled):resolve_frame_times(es,raw,parsed,light=False,cancel=token)


def test_suffix_sei_stays_with_current_hevc_access_unit():
    def nal(kind):return b'\x00\x00\x01'+bytes([kind<<1,1,0x80])
    raw=scan(nal(1)+nal(40)+nal(1),codec='hevc')
    assigned=assign_access_units(raw,{0:True,2:True},codec='hevc')
    assert [n.au_index for n in assigned]==[0,0,1]


def test_hevc_proof_rejects_missing_vps_or_legacy_contract_version(scene):
    es,raw,parsed=scene
    proof=resolve_frame_times(es,raw,parsed,light=False).for_au(0).timestamp_association
    for change in ({'vps_ref':None},{'schema_version':'1.0'}):
        with pytest.raises(ValidationError):FrameTimestampAssociation.model_validate(proof.model_dump()|change)


def test_repeated_idrs_have_distinct_packet_evidence_without_inventing_poc(tmp_path,fixture_path):
    raw=fixture_path('hevc_single_frame.h265').read_bytes()
    path=tmp_path/'two-idr.hevc';path.write_bytes(raw+raw)
    es,parsed=evidence(path,raw+raw,cuts=(len(raw),))
    index=build_index(es)
    assert len(index.entries)==2 and all(e.timestamp_status=='verified' for e in index.entries)
    assert [e.timestamp_association.packet_ordinal for e in index.entries]==[0,1]


def test_duplicate_non_idr_identity_is_not_disambiguated_with_timestamps(scene,tmp_path):
    _,raw,parsed=scene
    by_au=parsed.slices_by_au()
    target=next(au for au,slices in by_au.items() if slices[0].nal_type not in (19,20))
    start=min(n.start_code_offset for n in parsed.raw_nals if n.au_index==target)
    following=[n.start_code_offset for n in parsed.raw_nals if n.au_index>target]
    end=min(following) if following else len(raw)
    prefix=raw[:start];picture=raw[start:end]
    stream=prefix+picture+picture
    path=tmp_path/'duplicate.hevc';path.write_bytes(stream)
    es,p=evidence(path,stream)
    result=resolve_frame_times(es,stream,p,light=False)
    aus=sorted(p.slices_by_au())[-2:]
    assert all(result.for_au(au).pts is None and '重复' in result.for_au(au).timestamp_reason_zh for au in aus)
