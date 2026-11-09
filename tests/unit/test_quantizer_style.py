import json
import pytest
from video_analyzer.models.quantizer import QuantizerStyle
from video_analyzer.models import palette
from video_analyzer.core.overlay_builder import build_overlay
from video_analyzer.models.blocks import BlockInfo, BlockInfoSet
from video_analyzer.models.enums import AvailabilityState, MbType, OverlayKind, SourceKind


def blocks(values, source=SourceKind.VTM_TRACE):
    return BlockInfoSet(frame_decode_order=0, availability=AvailabilityState.AVAILABLE,
        source=source, mb_width=len(values), mb_height=1,
        blocks=tuple(BlockInfo(x=i*16, y=0, width=16, height=16,
            mb_type=MbType.INTRA_16X16, qp=value) for i, value in enumerate(values)))


def test_style_json_roundtrip_is_hashable_and_immutable():
    original = QuantizerStyle('custom', True, -12, 63, (10, 30, 90), (250, 230, 200))
    restored = QuantizerStyle.from_dict(json.loads(json.dumps(original.to_dict())))
    assert original == restored and hash(original) == hash(restored)


@pytest.mark.parametrize('data', [None, [], {'preset': 'wrong'}, {'locked': 1},
    {'minimum': 20, 'maximum': 20}, {'minimum': True}, {'maximum': 256},
    {'low_color': [1, 2]}, {'high_color': [0, 0, 256]}, {'unknown': 1}])
def test_invalid_styles_rejected(data):
    with pytest.raises(ValueError):
        QuantizerStyle.from_dict(data)


def test_sequential_luminance_is_monotonic_including_negative_qp():
    colors = [palette.qp_color(q, minimum=-12, maximum=63, ramp_name='sequential') for q in range(-12, 64)]
    brightness = [sum(c*w for c, w in zip(rgb[:3], (.2126, .7152, .0722))) for rgb in colors]
    assert all(b > a for a, b in zip(brightness, brightness[1:]))


def test_fixed_range_across_frames_preserves_values_and_missing():
    style = QuantizerStyle('custom', True, 0, 63, (10, 20, 30), (220, 230, 240))
    a = build_overlay(OverlayKind.QP_HEATMAP, blocks([-12, 0, None, 63, 70]), quantizer_style=style)
    b = build_overlay(OverlayKind.QP_HEATMAP, blocks([0, 63]), quantizer_style=style)
    assert len(a.primitives) == 4
    assert a.primitives[0].rgba == a.primitives[1].rgba == (10, 20, 30, 160)
    assert a.primitives[-1].rgba == a.primitives[-2].rgba == (220, 230, 240, 160)
    assert a.legend.colormap == b.legend.colormap
    assert '-12–70' in a.legend.title_zh


def test_av1_auto_range_remains_qindex():
    result = build_overlay(OverlayKind.QP_HEATMAP, blocks([0, 255], SourceKind.LIBAOM_INSPECT), quantizer_style=QuantizerStyle())
    assert result.legend.colormap.max_value == 255
    assert 'q_index' in result.legend.title_zh


def test_png_export_records_style_snapshot_and_actual_legend(fixture_path, tmp_path):
    import struct
    from video_analyzer.core.session import AnalysisSession
    from video_analyzer.export.png_export import export_session_frame_png
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    try:
        session.build_index()
        style = QuantizerStyle('custom', True, -12, 63, (10, 20, 30), (240, 250, 255))
        path = tmp_path / 'qp.png'
        export_session_frame_png(session, 0, path, kinds=[OverlayKind.QP_HEATMAP], quantizer_style=style)
        data = path.read_bytes()
        offset = 8
        metadata = None
        while offset < len(data):
            length = struct.unpack('>I', data[offset:offset+4])[0]
            tag, payload = data[offset+4:offset+8], data[offset+8:offset+8+length]
            if tag == b'tEXt' and payload.startswith(b'VideoAnalyzer\x00'):
                metadata = json.loads(payload.split(b'\x00', 1)[1])
            offset += length + 12
        assert QuantizerStyle.from_dict(metadata['quantizer_style']) == style
        assert metadata['decode_order'] == 0
        assert metadata['legends'][0]['colormap']['min_value'] == -12
        assert metadata['legends'][0]['colormap']['max_value'] == 63
    finally:
        session.clear_caches()
