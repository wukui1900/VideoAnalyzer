import pytest
from video_analyzer.adapters.ffmpeg.runner import CancelToken,Cancelled
from video_analyzer.core.overlay_builder import build_overlay
from video_analyzer.core.partition_geometry import partition_edges
from video_analyzer.models.blocks import BlockInfo,BlockInfoSet,BlockOverlay,BorderPath,OverlayLegend
from video_analyzer.models.enums import AvailabilityState,OverlayKind


def test_shared_edges_of_unequal_blocks_and_t_junctions_are_merged_once():
    blocks=BlockInfoSet(frame_decode_order=0,availability=AvailabilityState.AVAILABLE,
        blocks=(BlockInfo(x=0,y=0,width=16,height=16),BlockInfo(x=16,y=0,width=16,height=8),
                BlockInfo(x=16,y=8,width=16,height=8)))
    groups=partition_edges(build_overlay(OverlayKind.MB_PARTITION,blocks))
    assert len(groups)==1
    assert set(groups[0][1])=={
        ((0,0),(32,0)),((0,16),(32,16)),((16,8),(32,8)),
        ((0,0),(0,16)),((16,0),(16,16)),((32,0),(32,16))}


def test_generic_diagonal_border_is_not_projected_onto_a_grid_axis():
    overlay=BlockOverlay(kind=OverlayKind.MB_PARTITION,frame_decode_order=0,opacity=.6,
        legend=OverlayLegend(title_zh='test'),primitives=(
            BorderPath(points=((2,3),(12,17)),rgba=(100,255,255,255)),))
    assert partition_edges(overlay)[0][1]==(((2,3),(12,17)),)


def test_cancelled_geometry_build_does_not_publish_partial_paths():
    blocks=BlockInfoSet(frame_decode_order=0,availability=AvailabilityState.AVAILABLE,
        blocks=(BlockInfo(x=0,y=0,width=16,height=16),))
    token=CancelToken();token.cancel()
    with pytest.raises(Cancelled):
        partition_edges(build_overlay(OverlayKind.MB_PARTITION,blocks),cancel=token)
