"""VVC POC arithmetic and rejection rules without a native decoder dependency."""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from video_analyzer.core.vvc_identity import VvcPocState,resolve_vvc_identities
from video_analyzer.models.enums import ParseState
from video_analyzer.models.syntax import SyntaxNode
from video_analyzer.syntax.vvc.slice_header import SliceHeader,ApsReferences,_parse_picture_header,parse_slice_header
from video_analyzer.syntax.vvc.parser import _Store,ParseResult,_parse_vcl
from video_analyzer.syntax.bitreader import BitReader,extract_rbsp
from video_analyzer.syntax.tree import TreeBuilder
from video_analyzer.syntax import registry


def root(**fields):
    return SyntaxNode(name='root',bit_offset=0,bit_length=0,
        children=[SyntaxNode(name=k,value=v,bit_offset=0,bit_length=1) for k,v in fields.items()])


def header(lsb,kind=1,**updates):
    value=SliceHeader(nal_type=kind,sh_picture_header_in_slice_header_flag=1,
        ph_pic_parameter_set_id=0,ph_pic_order_cnt_lsb=lsb,sh_slice_type=2 if kind in (7,8,9,10) else 1,
        sh_alf_enabled_flag=0,sh_sao_luma_used_flag=0,sh_sao_chroma_used_flag=0,
        sh_qp_delta=0,sh_lmcs_used_flag=0,aps_refs=ApsReferences(),
        ph_gdr_or_irap_pic_flag=int(kind in (7,8,9,10)),ph_gdr_pic_flag=int(kind==10),
        ph_recovery_poc_cnt=0 if kind==10 else None,root=root(sh_no_output_of_prior_pics_flag=0))
    return replace(value,**updates)


def parsed(pictures):
    sps=NS(sps_seq_parameter_set_id=0,sps_video_parameter_set_id=0,sps_max_sublayers_minus1=6,
        sps_subpic_info_present_flag=0,sps_log2_max_pic_order_cnt_lsb_minus4=0,
        sps_gdr_enabled_flag=1,ptl=NS(ptl_frame_only_constraint_flag=1,ptl_multilayer_enabled_flag=0),
        width=32,height=32,bit_depth=8,sps_chroma_format_idc=1,root=root(sps_conformance_window_flag=0))
    pps=NS(pps_pic_parameter_set_id=0,pps_seq_parameter_set_id=0,pps_no_pic_partition_flag=1,
        pps_num_slices=1,pps_mixed_nalu_types_in_pic_flag=0,
        pps_pic_width_in_luma_samples=32,pps_pic_height_in_luma_samples=32,
        root=root(pps_conformance_window_flag=0,pps_scaling_window_explicit_signalling_flag=0))
    slices=[NS(nal_index=i,header=h,sps_key=(0,1),pps_key=(0,1),nal_type=h.nal_type) for i,(h,tid) in enumerate(pictures)]
    raws=[NS(index=i,nal_type=h.nal_type,nuh_layer_id=0,temporal_id=tid,is_vcl=True,
             forbidden_zero_bit=0,truncated=False) for i,(h,tid) in enumerate(pictures)]
    return NS(slices=slices,raw_nals=raws,
        nals=[NS(index=i,parse_state=ParseState.PARSED,issues=[]) for i in range(len(slices))],
        store=NS(sps_versions={(0,1):sps},pps_versions={(0,1):pps}),
        slices_by_au=lambda:{i:[s] for i,s in enumerate(slices)})


@pytest.mark.parametrize('previous,lsb,expected',[(14,1,17),(1,15,-1),(8,0,16),(0,8,8)])
def test_wrap_and_half_cycle_boundaries_match_vtm(previous,lsb,expected):
    assert VvcPocState(previous).derive(header(lsb),4,1,0)==expected


def test_explicit_msb_is_not_lsb_and_idr_resets_previous_domain():
    state=VvcPocState(222)
    assert state.derive(header(1,8,ph_poc_msb_present_flag=1,ph_poc_msb_cycle_val=3),4,8,0)==49
    assert state.derive(header(2),4,1,0)==50
    assert state.derive(header(0,8),4,8,0)==0


@pytest.mark.parametrize('kind,tid,nonref',[(1,1,0),(1,0,1),(2,0,0),(3,0,0)])
def test_prev_tid0_excludes_higher_layers_non_reference_and_leading_pictures(kind,tid,nonref):
    state=VvcPocState(14)
    assert state.derive(header(1,kind,ph_non_ref_pic_flag=nonref),4,kind,tid)==17
    assert state.previous_tid0==14


def test_missing_anchor_is_unknown_but_zero_recovery_gdr_can_start():
    with pytest.raises(ValueError):VvcPocState().derive(header(5),4,1,0)
    assert VvcPocState().derive(header(0,10),4,10,0)==0


def test_cra_does_not_reset_msb_or_idr_domain():
    p=parsed([(header(14,8),0),(header(0,9),0),(header(15,3),1)])
    result=resolve_vvc_identities(p)
    assert [r.poc for r in result.values()]==[14,16,15]
    assert [r.domain for r in result.values()]==[0,0,0]
    assert registry.get('vvc').is_irap(nal_type=9)
    assert not registry.get('vvc').is_idr(nal_type=9)
    assert registry.get('vvc').is_idr(nal_type=8)


def test_gdr_flags_on_trailing_nals_do_not_turn_them_into_idr():
    p=parsed([(header(0,10),0),(header(4,1,ph_gdr_or_irap_pic_flag=1,ph_gdr_pic_flag=1,ph_recovery_poc_cnt=0),0)])
    result=resolve_vvc_identities(p)
    assert result[1].status=='derived' and result[1].access_point=='none' and result[1].poc==4


@pytest.mark.parametrize('mode',['multilayer','field','missing_vcl','duplicate','recovery','wrong_pps','format','no_output','opi','bad_parameter_header','light'])
def test_uncertain_identity_never_compresses_remaining_output_ordinals(mode):
    p=parsed([(header(0,8),0),(header(1),0)])
    if mode=='multilayer':p.raw_nals[0].nuh_layer_id=1
    elif mode=='field':p.store.sps_versions[(0,1)].ptl.ptl_frame_only_constraint_flag=0
    elif mode=='missing_vcl':p.raw_nals.append(NS(index=7,nal_type=1,nuh_layer_id=0,is_vcl=True,forbidden_zero_bit=0,truncated=False,temporal_id=0))
    elif mode=='duplicate':p.slices[1].header=header(0)
    elif mode=='recovery':p.slices[1].header=header(1,10,ph_recovery_poc_cnt=4);p.slices[1].nal_type=10
    elif mode=='wrong_pps':p.slices[1].header=header(1,ph_pic_parameter_set_id=2)
    elif mode=='format':p.store.pps_versions[(0,1)].pps_pic_width_in_luma_samples=64
    elif mode=='no_output':p.slices[1].header=header(1,9,root=root(sh_no_output_of_prior_pics_flag=1));p.slices[1].nal_type=9
    elif mode=='bad_parameter_header':p.raw_nals.append(NS(index=5,nal_type=15,nuh_layer_id=0,is_vcl=False,forbidden_zero_bit=1,truncated=False,temporal_id=0))
    elif mode=='opi':p.raw_nals.append(NS(index=4,nal_type=12,nuh_layer_id=0,is_vcl=False,forbidden_zero_bit=0,truncated=False,temporal_id=0))
    results=resolve_vvc_identities(p,light=mode=='light')
    assert len(results)==2 and all(r.status=='unknown' and r.poc is None for r in results.values())


def test_parameter_versions_preserve_history_and_deduplicate_only_identical_bytes():
    store=_Store();a=NS();b=NS()
    assert store.add('sps',a,3,0,b'first')==(3,1)
    assert store.add('sps',b,3,2,b'first')==(3,1)
    assert store.add('sps',b,3,4,b'different tail')==(3,2)
    assert store.sps_versions[(3,1)] is a and store.sps_nal_index[(3,1)]==0
    assert store.active('sps',3)==((3,2),b)


def bits_bytes(bits):
    padded=bits+'0'*((-len(bits))%8)
    return int(padded,2).to_bytes(len(padded)//8,'big')


def test_no_embedded_ph_is_rejected_before_default_pps_or_poc_can_escape():
    with pytest.raises(NotImplementedError,match='独立'):
        parse_slice_header(b'\x00',0,nal_type=1,sps=NS(),pps=NS())


def test_picture_header_extra_bits_and_explicit_msb_do_not_shift_following_fields():
    sps=NS(sps_log2_max_pic_order_cnt_lsb_minus4=0,sps_poc_msb_cycle_flag=1,
        sps_poc_msb_cycle_len_minus1=2,extra_ph_bits=(1,0,1),sps_alf_enabled_flag=0,
        sps_lmcs_enabled_flag=0,sps_explicit_scaling_list_enabled_flag=0,
        sps_virtual_boundaries_enabled_flag=0,sps_partition_constraints_override_enabled_flag=0,
        sps_joint_cbcr_enabled_flag=0,sps_qtbtt_dual_tree_intra_flag=0)
    pps=NS(pps_cu_qp_delta_enabled_flag=0)
    data=bits_bytes('0001'+'0010'+'01'+'1'+'101'+'10101')
    rbsp=extract_rbsp(data);reader=BitReader(rbsp.data);tb=TreeBuilder(reader,rbsp,0)
    with tb.structure('test'):h=_parse_picture_header(tb,sps=sps,pps=pps,nal_type=1)
    assert h.ph_pic_order_cnt_lsb==2 and h.ph_poc_msb_cycle_val==5 and reader.u(5)==21


def test_vcl_uses_referenced_pps_not_last_parameter_set(monkeypatch):
    import video_analyzer.syntax.vvc.parser as module
    r=ParseResult()
    sps0,sps1=NS(sps_seq_parameter_set_id=0),NS(sps_seq_parameter_set_id=1)
    pps0,pps1=NS(pps_pic_parameter_set_id=0,pps_seq_parameter_set_id=0),NS(pps_pic_parameter_set_id=1,pps_seq_parameter_set_id=1)
    r.sps_list=[sps0,sps1];r.pps_list=[pps0,pps1]
    for kind,objects in [('sps',(sps0,sps1)),('pps',(pps0,pps1))]:
        for i,obj in enumerate(objects):r.store.add(kind,obj,i,i,bytes([i]))
    called=[]
    monkeypatch.setattr(module,'parse_slice_header',lambda *a,**kw:called.append((kw['sps'],kw['pps'])) or header(0))
    nal=NS(issues=[],parse_state=None,syntax_root=None)
    _parse_vcl(NS(nal_type=1,index=5,start_code_offset=12,total_length=3),bits_bytes('10001'),0,r,nal)
    assert called==[(sps0,pps0)] and r.slices[0].sps_key==(0,1) and r.slices[0].pps_key==(0,1)


def test_missing_pps_reports_signalled_id_instead_of_assuming_zero():
    r=ParseResult();nal=NS(issues=[],parse_state=None)
    _parse_vcl(NS(nal_type=1,index=0,payload_offset=3),bits_bytes('1000'+'011'),0,r,nal)
    assert nal.parse_state==ParseState.FAILED and '2' in r.issues[0].message_zh and not r.slices


@pytest.mark.parametrize('leading',[2,3])
def test_idr_no_leading_pictures_cannot_claim_radl_or_rasl(leading):
    result=resolve_vvc_identities(parsed([(header(0,8),0),(header(15,leading),1)]))
    assert all(i.status=='unknown' for i in result.values())


def test_idr_with_radl_keeps_negative_full_poc_without_resetting_domain():
    result=resolve_vvc_identities(parsed([(header(0,7),0),(header(15,2),1)]))
    assert [r.poc for r in result.values()]==[0,-1]


def test_fixed_bottom_crop_preserves_full_picture_identity():
    value=parsed([(header(0,8),0),(header(1),0)])
    value.store.sps_versions[(0,1)].root=root(sps_conformance_window_flag=1,
        sps_conf_win_left_offset=0,sps_conf_win_right_offset=0,
        sps_conf_win_top_offset=0,sps_conf_win_bottom_offset=4)
    results=resolve_vvc_identities(value)
    assert [i.poc for i in results.values()]==[0,1]
    assert all(i.status=='derived' and '32×24' in i.reason_zh for i in results.values())


@pytest.mark.parametrize('change',['window','chroma'])
def test_changing_output_window_or_chroma_revokes_whole_stream_identity(change):
    from copy import copy
    value=parsed([(header(0,8),0),(header(1),0)])
    second=copy(value.store.sps_versions[(0,1)])
    if change=='window':second.root=root(sps_conformance_window_flag=1,
        sps_conf_win_left_offset=0,sps_conf_win_right_offset=0,
        sps_conf_win_top_offset=0,sps_conf_win_bottom_offset=4)
    else:second.sps_chroma_format_idc=2
    value.store.sps_versions[(0,2)]=second;value.slices[1].sps_key=(0,2)
    assert all(i.status=='unknown' for i in resolve_vvc_identities(value).values())
