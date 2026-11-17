from types import SimpleNamespace as NS

import numpy as np
import pytest

from video_analyzer.core.vvc_geometry import resolve_vvc_geometry
from video_analyzer.models.enums import AvailabilityState
from video_analyzer.models.frame import DecodedFrame
from video_analyzer.models.syntax import SyntaxNode


def root(**values):
    return SyntaxNode(name='test',bit_offset=0,bit_length=0,children=[
        SyntaxNode(name=name,value=value,bit_offset=0,bit_length=1) for name,value in values.items()])


def parameters(chroma=1,**offsets):
    values=dict(sps_conformance_window_flag=1,sps_conf_win_left_offset=0,
        sps_conf_win_right_offset=4,sps_conf_win_top_offset=0,sps_conf_win_bottom_offset=4)
    values.update(offsets)
    sps=NS(width=64,height=48,bit_depth=10,sps_chroma_format_idc=chroma,root=root(**values))
    pps=NS(pps_pic_width_in_luma_samples=64,pps_pic_height_in_luma_samples=48,
        root=root(pps_conformance_window_flag=0,pps_scaling_window_explicit_signalling_flag=0))
    return sps,pps


@pytest.mark.parametrize('chroma,expected',[(0,(60,44)),(1,(56,40)),(2,(56,44)),(3,(60,44))])
def test_conformance_offsets_are_chroma_units(chroma,expected):
    geometry=resolve_vvc_geometry(*parameters(chroma))
    assert (geometry.width,geometry.height)==expected
    assert (geometry.coded_width,geometry.coded_height)==(64,48)


@pytest.mark.parametrize('invalid',['left','top','missing','negative','outside','pps_window','scaling','pps_size','chroma'])
def test_unmapped_or_invalid_geometry_is_rejected(invalid):
    sps,pps=parameters()
    if invalid in ('left','top'):sps.root.find(f'sps_conf_win_{invalid}_offset').value=1
    elif invalid=='missing':sps.root.children.pop()
    elif invalid=='negative':sps.root.find('sps_conf_win_right_offset').value=-1
    elif invalid=='outside':sps.root.find('sps_conf_win_bottom_offset').value=24
    elif invalid=='pps_window':pps.root.find('pps_conformance_window_flag').value=1
    elif invalid=='scaling':pps.root.find('pps_scaling_window_explicit_signalling_flag').value=1
    elif invalid=='pps_size':pps.pps_pic_height_in_luma_samples=32
    else:sps.sps_chroma_format_idc=4
    with pytest.raises(ValueError):resolve_vvc_geometry(sps,pps)


@pytest.mark.parametrize('chroma',[0,1,2,3])
def test_native_planes_are_trimmed_without_resizing_and_signed_residual_is_preserved(chroma):
    geometry=resolve_vvc_geometry(*parameters(chroma))
    sx,sy=(2 if chroma in (1,2) else 1),(2 if chroma==1 else 1)
    shapes=[(48,64)]+([(48//sy,64//sx)]*2 if chroma else [])
    planes=tuple(np.arange(h*w,dtype=np.int16).reshape(h,w)-200 for h,w in shapes)
    native=DecodedFrame(decode_order=1,width=64,height=48,bit_depth=10,
        availability=AvailabilityState.AVAILABLE,planes=planes)
    result=geometry.crop_native_frame(native)
    assert (result.width,result.height)==(geometry.width,geometry.height)
    for i,(source,actual) in enumerate(zip(planes,result.planes)):
        x,y=(1,1) if i==0 else (sx,sy)
        expected=source[:geometry.height//y,:geometry.width//x]
        assert np.array_equal(actual,expected) and actual.dtype==np.int16
        assert not np.shares_memory(actual,source)
    assert native.planes[0].shape==(48,64)


@pytest.mark.parametrize('mismatch',['size','depth','component','plane'])
def test_bad_native_geometry_cannot_be_hidden_by_trimming(mismatch):
    geometry=resolve_vvc_geometry(*parameters())
    frame=DecodedFrame(decode_order=0,width=64,height=48,bit_depth=10,
        availability=AvailabilityState.AVAILABLE,planes=(np.zeros((48,64)),np.zeros((24,32)),np.zeros((24,32))))
    if mismatch=='size':frame=frame.model_copy(update={'width':63})
    elif mismatch=='depth':frame=frame.model_copy(update={'bit_depth':8})
    elif mismatch=='component':frame=frame.model_copy(update={'planes':frame.planes[:1]})
    else:frame=frame.model_copy(update={'planes':(np.zeros((47,64)),*frame.planes[1:])})
    with pytest.raises(ValueError):geometry.crop_native_frame(frame)


def test_portrait_544_coded_pixels_display_as_540_without_coordinate_shift():
    sps,pps=parameters(1,sps_conf_win_right_offset=2,sps_conf_win_bottom_offset=0)
    sps.width=pps.pps_pic_width_in_luma_samples=544
    sps.height=pps.pps_pic_height_in_luma_samples=960
    geometry=resolve_vvc_geometry(sps,pps)
    assert (geometry.width,geometry.height)==(540,960)
    y=np.arange(960*544,dtype=np.uint16).reshape(960,544)%1024
    uv=np.arange(480*272,dtype=np.uint16).reshape(480,272)%1024
    frame=DecodedFrame(decode_order=0,width=544,height=960,bit_depth=10,
        availability=AvailabilityState.AVAILABLE,planes=(y,uv,uv.copy()))
    result=geometry.crop_native_frame(frame)
    assert np.array_equal(result.planes[0],y[:,:540])
    assert np.array_equal(result.planes[1],uv[:,:270])
    assert np.array_equal(result.planes[0][:,0],y[:,0])


def test_bottom_only_crop_does_not_retain_padded_allocation():
    geometry=resolve_vvc_geometry(*parameters(0,sps_conf_win_right_offset=0))
    plane=np.zeros((48,64),dtype=np.int16)
    frame=DecodedFrame(decode_order=0,width=64,height=48,bit_depth=10,
        availability=AvailabilityState.AVAILABLE,planes=(plane,))
    actual=geometry.crop_native_frame(frame)
    assert actual.planes[0].shape==(44,64)
    assert not np.shares_memory(actual.planes[0],plane)


def test_explicit_zero_conformance_offsets_are_not_a_scaling_operation():
    geometry=resolve_vvc_geometry(*parameters(sps_conf_win_right_offset=0,sps_conf_win_bottom_offset=0))
    assert not geometry.cropped and (geometry.width,geometry.height)==(64,48)
