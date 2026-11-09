import numpy as np
from video_analyzer.core.overlay_builder import build_overlay
from video_analyzer.models import palette
from video_analyzer.models.blocks import BlockInfo, BlockInfoSet, Dot, LineSegment, ReferenceLabel, MotionVector
from video_analyzer.models.enums import AvailabilityState, MbType, OverlayKind


def mv(ref=0, list_idx=0, dx=40, dy=0, x=0, y=0):
    return MotionVector(part_x=x, part_y=y, part_w=16, part_h=16,
        list_idx=list_idx, ref_idx=ref, ref_poc=100, mv_x=dx, mv_y=dy)


def block(vectors=(), mb_type=MbType.INTER_16X16, x=0):
    return BlockInfo(x=x, y=0, width=16, height=16, mb_type=mb_type, motion_vectors=vectors)


def dataset(*blocks):
    return BlockInfoSet(frame_decode_order=0, availability=AvailabilityState.AVAILABLE,
        mb_width=len(blocks), mb_height=1, blocks=blocks)


def test_simple_motion_keeps_zero_short_intra_and_missing_distinct():
    result = build_overlay(OverlayKind.SIMPLE_MOTION, dataset(
        block(mb_type=MbType.INTRA_4X4), block((mv(dx=0),), x=16),
        block((mv(dx=1, list_idx=1),), x=32), block(x=48)))
    assert len(result.primitives) == 3
    assert all(isinstance(p, Dot) for p in result.primitives)
    assert result.primitives[0].rgba == palette.INTRA_DOT_COLOR
    assert result.primitives[1].rgba == palette.SIMPLE_L0_COLOR
    assert result.primitives[2].rgba == palette.SIMPLE_L1_COLOR
    assert '未导出 MV 块 1' in result.legend.title_zh


def test_simple_motion_line_style_is_actual_reference_index_not_poc():
    result = build_overlay(OverlayKind.SIMPLE_MOTION,
        dataset(block((mv(0), mv(2,list_idx=1,x=16), mv(None,x=32), mv(-1,x=48)))))
    assert all(isinstance(p, LineSegment) for p in result.primitives)
    assert [p.style for p in result.primitives] == ['solid','dash','dot','dot']
    assert result.primitives[0].x1-result.primitives[0].x0 == 10
    assert result.primitives[1].rgba == palette.SIMPLE_L1_COLOR
    assert '未导出引用索引 MV 2' in result.legend.title_zh


def test_bidirectional_zero_vectors_have_two_list_colours():
    result = build_overlay(OverlayKind.SIMPLE_MOTION,
        dataset(block((mv(dx=0), mv(dx=0,list_idx=1)))))
    assert len(result.primitives) == 1
    dot = result.primitives[0]
    assert dot.rgba == palette.SIMPLE_L0_COLOR and dot.secondary_rgba == palette.SIMPLE_L1_COLOR
    assert dot.x == 8 and dot.y == 8


def test_reference_pairs_use_partition_geometry_and_keep_zero():
    result = build_overlay(OverlayKind.REFERENCE_INDEX, dataset(block((mv(0), mv(2,1), mv(4,x=16)))))
    assert len(result.primitives) == 2
    first, second = result.primitives
    assert isinstance(first, ReferenceLabel)
    assert (first.x,first.y,first.width,first.height,first.l0,first.l1) == (0,0,16,16,0,2)
    assert (second.x,second.l0,second.l1) == (16,4,None)


def test_reference_poc_never_substitutes_for_missing_or_negative_index():
    result = build_overlay(OverlayKind.REFERENCE_INDEX, dataset(block((mv(None),mv(-1,1)))))
    assert not result.primitives
    assert '无可用索引分区 1' in result.legend.title_zh


def test_reference_conflicts_are_not_silently_resolved():
    result = build_overlay(OverlayKind.REFERENCE_INDEX, dataset(block((mv(0),mv(1),mv(2,1)))))
    assert len(result.primitives) == 1
    assert result.primitives[0].l0 is None and result.primitives[0].l1 == 2
    assert '冲突列表 1' in result.legend.title_zh
    result = build_overlay(OverlayKind.REFERENCE_INDEX, dataset(block((mv(0),mv(None)))))
    assert not result.primitives


def test_png_new_primitives_draw_without_qt(fixture_path):
    from video_analyzer.core.session import AnalysisSession
    from video_analyzer.export.png_export import compose
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    try:
        session.build_index()
        frame = session.frame(0)
        base = compose(frame)
        vectors = build_overlay(OverlayKind.SIMPLE_MOTION, dataset(block((mv(dx=0),mv(dx=0,list_idx=1)))))
        image = compose(frame,[vectors])
        assert np.any(base[6:11,6:11] != image[6:11,6:11])
        reference = build_overlay(OverlayKind.REFERENCE_INDEX, dataset(block((mv(0),mv(2,1)))))
        image = compose(frame,[reference])
        assert np.any(base[:16,:16] != image[:16,:16])
    finally:
        session.clear_caches()


def test_intra_blocks_do_not_show_reference_indices():
    result = build_overlay(OverlayKind.REFERENCE_INDEX,
        dataset(block((mv(0),), mb_type=MbType.INTRA_4X4)))
    assert not result.primitives


def test_new_motion_modes_respect_cancel_before_building():
    import pytest
    from video_analyzer.adapters.ffmpeg.runner import Cancelled
    class Cancel:
        def raise_if_cancelled(self): raise Cancelled()
    for kind in (OverlayKind.REFERENCE_INDEX, OverlayKind.SIMPLE_MOTION):
        with pytest.raises(Cancelled):
            build_overlay(kind, dataset(block((mv(0),))), cancel=Cancel())
