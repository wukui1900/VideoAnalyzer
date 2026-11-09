import json
import math
import numpy as np
import pytest
from video_analyzer.core.block_comparison import compare_block
from video_analyzer.models.frame import DecodedFrame
from video_analyzer.models.enums import AvailabilityState


def frame(width=7,height=5,subsampling='420',depth=8):
    dtype = np.uint8 if depth<=8 else np.uint16
    shapes = [(height,width)]
    if subsampling != '400':
        cw = width if subsampling=='444' else (width+1)//2
        ch = (height+1)//2 if subsampling=='420' else height
        shapes += [(ch,cw),(ch,cw)]
    return DecodedFrame(decode_order=0,width=width,height=height,bit_depth=depth,
        availability=AvailabilityState.AVAILABLE,
        planes=tuple(np.zeros(shape,dtype=dtype) for shape in shapes))


def changed(actual):
    return actual.model_copy(update={'planes':tuple(p.copy() for p in actual.planes)})


@pytest.mark.parametrize('subsampling,expected',[
    ('420',[(3,1,2,2),(1,0,2,2),(1,0,2,2)]),
    ('422',[(3,1,2,2),(1,1,2,2),(1,1,2,2)]),
    ('444',[(3,1,2,2)]*3),('400',[(3,1,2,2)])])
def test_odd_regions_cover_actual_component_samples(subsampling,expected):
    actual = frame(subsampling=subsampling)
    report = compare_block(actual,actual,(3,1,2,2)).as_dict()
    assert [p['rect'] for p in report['planes']] == expected
    assert all(p['exact'] and p['psnr_db'] is None for p in report['planes'])
    json.dumps(report,allow_nan=False)


@pytest.mark.parametrize('depth',[8,10,12,16])
def test_per_plane_mse_psnr_matches_independent_samples(depth):
    actual = frame(depth=depth)
    reference = changed(actual)
    for p in reference.planes:p[:]=1
    result = compare_block(actual,reference,(0,0,7,5))
    for plane in result.planes:
        assert plane.mse == 1
        assert plane.psnr_db == pytest.approx(20*math.log10((1<<depth)-1))
        assert plane.mismatches == plane.sample_count


def test_edge_clipping_and_first_chroma_difference_navigation():
    actual = frame()
    reference = changed(actual)
    reference.planes[1][2,3]=4
    report = compare_block(actual,reference,(5,3,16,16)).as_dict()
    assert report['clipped'] and report['luma_rect'] == (5,3,2,2)
    plane = report['planes'][1]
    assert plane['rect'] == (2,1,2,2)
    assert plane['mse'] == 4 and plane['mismatches']==1
    assert plane['first_difference'] == dict(x=3,y=2,actual=0,reference=4,luma_x=6,luma_y=4)


def test_chroma_anchor_stays_inside_odd_selected_region():
    actual = frame()
    reference = changed(actual)
    reference.planes[1][0,1]=1
    first = compare_block(actual,reference,(3,1,1,1)).planes[1].first_difference
    assert (first['luma_x'],first['luma_y']) == (3,1)


@pytest.mark.parametrize('rect',[(-1,0,1,1),(8,0,1,1),(0,0,0,1),(0,0,1.5,1)])
def test_invalid_regions_are_not_reported_as_exact(rect):
    actual=frame()
    with pytest.raises(ValueError):compare_block(actual,actual,rect)


def test_invalid_format_domain_and_samples_rejected():
    actual=frame()
    with pytest.raises(ValueError,match='格式'):compare_block(actual,frame(depth=10),(0,0,1,1))
    signed=actual.model_copy(update={'sample_domain':'residual'})
    with pytest.raises(ValueError,match='采样域'):compare_block(signed,signed,(0,0,1,1))
    bad=actual.model_copy(update={'planes':tuple(p.astype(np.int32) for p in actual.planes)})
    bad.planes[0][0,0]=-1
    with pytest.raises(ValueError,match='位深'):compare_block(actual,bad,(0,0,1,1))


def test_chunks_bound_work_and_observe_cancel():
    from video_analyzer.adapters.ffmpeg.runner import Cancelled
    actual=frame(width=16,height=512,subsampling='400')
    class Cancel:
        calls=0
        def raise_if_cancelled(self):
            self.calls+=1
            if self.calls==2:raise Cancelled()
    cancel=Cancel()
    with pytest.raises(Cancelled):compare_block(actual,actual,(0,0,16,512),cancel=cancel)
    assert cancel.calls==2


def test_first_difference_keeps_absolute_coordinates_after_chunk_boundary():
    actual=frame(width=16,height=512,subsampling='400',depth=10)
    reference=changed(actual)
    reference.planes[0][231,5]=3
    plane=compare_block(actual,reference,(3,100,5,300)).planes[0]
    assert plane.sample_count==1500 and plane.mismatches==1
    assert plane.mse==pytest.approx(9/1500)
    assert plane.first_difference==dict(x=5,y=231,actual=0,reference=3,luma_x=5,luma_y=231)
