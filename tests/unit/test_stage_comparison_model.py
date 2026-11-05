import numpy as np
import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken,Cancelled
from video_analyzer.core.stage_comparison import LOOP_STAGES,PAIRS,StageSnapshot,delta_statistics,preview_rgb
from video_analyzer.models.enums import AvailabilityState,SourceKind
from video_analyzer.models.frame import DecodedFrame


def snapshot(depth=10,gray=False):
    maximum=(1<<depth)-1
    shapes=((3,5),(2,3),(2,3))[:1 if gray else 3]
    pred=tuple(np.full(shape,20,np.int16) for shape in shapes)
    resi=tuple(np.zeros(shape,np.int16) for shape in shapes)
    for p,r in zip(pred,resi):
        p[0,:3]=(0,maximum,20)
        r[0,:3]=(-10,10,-5)
    reco=tuple(np.clip(p.astype(np.int32)+r,0,maximum).astype(np.uint16) for p,r in zip(pred,resi))
    def frame(planes,domain='reconstruction'):
        for p in planes:
            p.flags.writeable=False
        return DecodedFrame(decode_order=5,availability=AvailabilityState.AVAILABLE,width=5,height=3,
            bit_depth=depth,pixel_format='gray' if gray else 'yuv420p10le',planes=planes,
            source=SourceKind.VTM_TRACE,sample_domain=domain)
    frames={stage:frame(reco) for stage in LOOP_STAGES}
    frames['prediction']=frame(pred,'prediction')
    frames['residual']=frame(resi,'residual')
    return StageSnapshot(5,0,6,frames)


@pytest.mark.parametrize('depth',[8,10,12])
def test_exact_signed_addition_clipping_and_raw_sample_identity(depth):
    s=snapshot(depth)
    low=s.sample('Y',0,0)
    high=s.sample('Y',1,0)
    ordinary=s.sample('Y',2,0)
    assert low['stages']['residual']==-10 and low['total']==-10
    assert low['clipped']==0 and low['clip_adjustment']==10 and low['matched']
    assert high['clipped']==(1<<depth)-1 and high['clip_adjustment']==-10 and high['matched']
    assert ordinary['clipped']==15 and ordinary['clip_adjustment']==0 and ordinary['matched']
    assert low['decode_order']==5 and low['poc']==0 and low['display_order']==6


def test_odd_chroma_coordinate_roundtrip_and_regions_are_not_guessed_as_luma():
    s=snapshot()
    assert s.component_point('U',4,2)==(2,1)
    assert s.luma_point('U',2,1)==(4,2)
    assert s.component_rect('U',(1,1,3,2))==(0,0,2,2)
    assert s.luma_rect('U',(1,0,1,1))==(2,0,2,2)
    for x in range(3):
        for y in range(2):
            assert s.component_point('V',*s.luma_point('V',x,y))==(x,y)


@pytest.mark.parametrize('component,x,y',[('U',5,0),('Y',-1,0),('Y',0,3),('Y',True,0),('Q',0,0)])
def test_invalid_coordinates_and_unknown_components_are_explicit(component,x,y):
    with pytest.raises(ValueError):
        snapshot().sample(component,x,y)


def test_missing_signals_and_monochrome_do_not_invent_chroma_or_residual():
    s=snapshot(gray=True)
    loop=StageSnapshot(5,0,6,{key:value for key,value in s.frames.items() if key in LOOP_STAGES})
    assert not loop.has_signals and loop.components==('Y',)
    assert 'total' not in loop.sample('Y',0,0)
    with pytest.raises(ValueError,match='预测'):
        loop.view_frames('reconstruction','Y')
    with pytest.raises(ValueError,match='没有 U'):
        loop.view_frames('difference','U')


def test_immutable_snapshot_rejects_mixed_frames_shapes_sources_or_writable_arrays():
    s=snapshot()
    with pytest.raises(TypeError):
        s.frames['alf']=s.frames['alf']
    for update in ({'decode_order':0},{'width':4},{'source':SourceKind.FFMPEG_DECODE},
                   {'planes':tuple(p.copy() for p in s.frames['alf'].planes)}):
        with pytest.raises(ValueError):
            StageSnapshot(5,0,6,{**s.frames,'alf':s.frames['alf'].model_copy(update=update)})


def test_difference_is_signed_derived_and_not_named_coding_residual():
    s=snapshot(12)
    before=s.frames['deblocking']
    changed=tuple(p.copy() for p in before.planes)
    changed[0][0,1]=0
    changed[0][1,0]=4095
    for p in changed:
        p.flags.writeable=False
    s=StageSnapshot(5,0,6,{**s.frames,'sao':before.model_copy(update={'planes':changed})})
    a,b,delta=s.view_frames('difference','Y',('deblocking','sao'))
    assert delta.planes[0][0,1]==-4095 and delta.planes[0][1,0]==4075
    assert delta.sample_domain=='stage_difference' and delta.source is SourceKind.DERIVED
    assert not delta.planes[0].flags.writeable
    stats=delta_statistics(delta.planes[0],(0,0,2,2))
    assert stats['changed']==2 and stats['count']==4
    assert stats['minimum']==-4095 and stats['maximum']==4075
    assert stats['mean']==-5 and stats['mean_absolute']==2042.5
    with pytest.raises(ValueError,match='相邻'):
        s.view_frames('difference','Y',('prediction','alf'))


def test_component_views_share_native_planes_without_copying_and_gain_changes_only_preview():
    s=snapshot()
    views=s.view_frames('reconstruction','U')
    assert views[0].width==3 and views[0].height==2
    assert views[0].planes[0] is s.frames['prediction'].planes[1]
    plane=views[1].planes[0]
    original=plane.copy()
    quiet=preview_rgb(views[1],gain=1)
    loud=preview_rgb(views[1],gain=64)
    assert quiet[1,0,0]==128
    assert loud[0,0,0]<quiet[0,0,0]<128
    assert np.array_equal(plane,original)


def test_render_and_statistics_are_cancellable_without_publishing_partial_outputs():
    s=snapshot()
    token=CancelToken()
    token.cancel()
    for action in (lambda:s.view_frames('difference','Y',PAIRS[0],cancel=token),
                   lambda:preview_rgb(s.view_frames('reconstruction','Y')[0],cancel=token),
                   lambda:delta_statistics(np.zeros((3,5),np.int32),cancel=token)):
        with pytest.raises(Cancelled):
            action()
