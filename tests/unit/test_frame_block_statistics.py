import json
from types import SimpleNamespace
import numpy as np
import pytest
from video_analyzer.core.block_statistics import compute_block_statistics
from video_analyzer.models.blocks import BlockInfo,BlockInfoSet,MotionVector
from video_analyzer.models.enums import AvailabilityState,MbType,QpGranularity
from video_analyzer.export.block_statistics import export_block_statistics


def block(x,y,w,h,qp=None,gran=QpGranularity.BLOCK,kind=MbType.INTER_16X16,mvs=()):
    return BlockInfo(x=x,y=y,width=w,height=h,qp=qp,qp_granularity=gran,mb_type=kind,motion_vectors=mvs)

def dataset(*blocks):
    return BlockInfoSet(frame_decode_order=0,availability=AvailabilityState.AVAILABLE,blocks=blocks)


def test_count_area_means_and_header_value_are_distinct():
    report=compute_block_statistics(dataset(block(0,0,2,4,0),block(2,0,8,4,20)),10,4,codec='h264',slice_qp=30)
    assert report['quantizer']['record_mean']==10
    assert report['quantizer']['area_mean']==16
    assert report['header_quantizer']==30
    assert report['coverage_percent']==100
    assert report['quantizer']['area_coverage_percent']==100
    assert not report['overlapping_records']
    json.dumps(report,allow_nan=False)


def test_slice_missing_negative_and_zero_quantizers_keep_their_semantics():
    data=dataset(block(0,0,2,2,-2),block(2,0,2,2,0),
        block(0,2,2,2,51,QpGranularity.SLICE),block(2,2,2,2,None))
    report=compute_block_statistics(data,4,4,codec='vvc')
    qp=report['quantizer']
    assert qp['record_mean']==qp['area_mean']==-1
    assert qp['valid_block_records']==2 and qp['missing_records']==qp['slice_records']==1
    assert qp['area_coverage_percent']==50
    assert sum(row['count_percent'] for row in report['groups']['quantizer'])==100


def test_overlap_uses_union_and_never_reports_ambiguous_area_mean():
    data=dataset(block(0,0,4,4,10),block(2,0,4,4,30))
    report=compute_block_statistics(data,6,4,codec='hevc')
    assert report['record_area']==32 and report['covered_area']==24
    assert report['coverage_percent']==100 and report['overlapping_records']
    assert report['quantizer']['record_mean']==20
    assert report['quantizer']['area_mean'] is None


def test_union_matches_independent_small_pixel_mask_and_clips_edges():
    rng=np.random.default_rng(7)
    blocks=[];mask=np.zeros((13,17),dtype=bool);area=0
    for _ in range(50):
        x,y,w,h=map(int,(rng.integers(0,20),rng.integers(0,16),rng.integers(1,8),rng.integers(1,8)))
        blocks.append(block(x,y,w,h,1))
        cw,ch=max(0,min(17,x+w)-x),max(0,min(13,y+h)-y)
        area+=cw*ch
        mask[y:y+h,x:x+w]=True
    report=compute_block_statistics(dataset(*blocks),17,13,codec='h264')
    assert report['covered_area']==int(mask.sum())
    assert report['record_area']==area
    assert report['clipped_records']>0 and report['outside_records']>0


def test_mv_zero_missing_and_two_lists_are_record_counts_not_frame_area():
    def mv(idx,dx):return MotionVector(part_x=0,part_y=0,part_w=4,part_h=4,
        list_idx=idx,mv_x=dx,mv_y=0)
    report=compute_block_statistics(dataset(block(0,0,4,4,0,mvs=(mv(0,0),mv(1,8))),block(4,0,4,4,10)),8,4,codec='av1')
    assert report['quantizer_unit']=='QIndex'
    assert report['motion_records']==2 and report['records_without_mv']==1
    assert report['motion_record_area']==32
    assert {r['value'] for r in report['groups']['motion']}=={'L0 · 零 px','L1 · [1,4) px'}


def test_empty_unavailable_and_cancel_are_not_zero_quantizer_reports():
    report=compute_block_statistics(dataset(),4,4,codec='av1')
    assert report['quantizer']['record_mean'] is None and report['coverage_percent']==0
    with pytest.raises(ValueError):compute_block_statistics(BlockInfoSet.unavailable(0,AvailabilityState.UNAVAILABLE_TOOL_MISSING,'missing'),4,4,codec='h264')
    from video_analyzer.adapters.ffmpeg.runner import Cancelled
    class Cancel:
        def raise_if_cancelled(self):raise Cancelled()
    with pytest.raises(Cancelled):compute_block_statistics(dataset(block(0,0,4,4,0)),4,4,codec='h264',cancel=Cancel())


def test_json_csv_export_metadata_atomic_cancel_and_active_source(tmp_path):
    report=compute_block_statistics(dataset(block(0,0,4,4,0)),4,4,codec='h264')
    path=tmp_path/'stats.json'
    export_block_statistics(report,path)
    assert json.loads(path.read_text())==report
    csv=tmp_path/'stats.csv';export_block_statistics(report,csv)
    assert 'metadata_json' in csv.read_text() and 'record_mean' in csv.read_text()
    from video_analyzer.adapters.ffmpeg.runner import Cancelled
    class Cancel:
        calls=0
        def raise_if_cancelled(self):
            self.calls+=1
            if self.calls==5:raise Cancelled()
    old=path.read_bytes()
    with pytest.raises(Cancelled):export_block_statistics(report,path,cancel=Cancel())
    assert path.read_bytes()==old and not list(tmp_path.glob('.va-block-stats-*'))
    with pytest.raises(ValueError,match='覆盖'):export_block_statistics(report,path,protected_paths=(path,))
