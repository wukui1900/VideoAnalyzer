from types import SimpleNamespace

import pytest

from video_analyzer.core.video_format import VideoFormatDescriptor


@pytest.mark.parametrize('codec,chroma_key,depth_key', [
    ('h264', 'chroma_format_idc', 'bit_depth_luma'),
    ('hevc', 'chroma_format_idc', 'bit_depth_luma'),
    ('vvc', 'sps_chroma_format_idc', 'bit_depth'),
])
@pytest.mark.parametrize('chroma,base', [(0, 'gray'), (1, 'yuv420p'), (2, 'yuv422p'), (3, 'yuv444p')])
@pytest.mark.parametrize('depth', [8, 10, 12])
def test_parameter_set_format(codec, chroma_key, depth_key, chroma, base, depth):
    sps = SimpleNamespace(width=64, height=48, **{chroma_key: chroma, depth_key: depth})
    fmt = VideoFormatDescriptor.from_parameter_set(codec, sps)
    assert fmt.pixel_format == base + (f'{depth}le' if depth > 8 else '')
    assert (fmt.width, fmt.height, fmt.bit_depth) == (64, 48, depth)


def test_unknown_sampling_is_not_assumed_to_be_420():
    with pytest.raises(ValueError, match='chroma'):
        VideoFormatDescriptor.from_parameter_set('vvc', SimpleNamespace(
            width=64, height=48, sps_chroma_format_idc=9, bit_depth=10))
