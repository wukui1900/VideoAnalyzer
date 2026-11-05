import json
from types import SimpleNamespace

import numpy as np
import pytest

from video_analyzer.core.color import frame_to_rgb
from video_analyzer.core.reference import read_reference_frame, compare_frames, comparison_dict, difference_rgb, compare_session_frame
from video_analyzer.models.enums import AvailabilityState
from video_analyzer.models.frame import DecodedFrame


def frame(depth=8, width=4, height=2):
    scale = 1 << (depth - 8)
    dtype = np.uint8 if depth == 8 else np.uint16
    return DecodedFrame(decode_order=0, availability=AvailabilityState.AVAILABLE,
                        width=width, height=height, bit_depth=depth, pixel_format='yuv420p',
                        planes=(np.full((height, width), 16 * scale, dtype=dtype),
                                np.full(((height + 1)//2, (width + 1)//2), 128 * scale, dtype=dtype),
                                np.full(((height + 1)//2, (width + 1)//2), 128 * scale, dtype=dtype)))


@pytest.mark.parametrize('matrix', ['bt601', 'bt709', 'bt2020'])
@pytest.mark.parametrize('depth', [8, 10, 12])
def test_limited_range_black_white_neutral_and_original_samples(depth, matrix):
    f = frame(depth)
    original = f.planes[0].copy()
    assert np.max(frame_to_rgb(f, matrix=matrix)) == 0
    assert np.array_equal(f.planes[0], original)
    white = f.model_copy(update={'planes': (np.full_like(f.planes[0], 235 << (depth - 8)), *f.planes[1:])})
    assert np.min(frame_to_rgb(white, matrix=matrix)) >= 254


def test_odd_size_component_and_direct_mapping():
    f = frame(width=5, height=3)
    rgb = frame_to_rgb(f, component='U')
    assert rgb.shape == (3, 5, 3)
    assert np.all(rgb == 128)
    assert tuple(frame_to_rgb(f, matrix='yuv-as-rgb')[0, 0]) == (16, 128, 128)
    assert tuple(frame_to_rgb(f, matrix='yuv-as-bgr')[0, 0]) == (128, 128, 16)


def test_missing_chroma_is_not_invented():
    f = frame().model_copy(update={'planes': (frame().planes[0],), 'pixel_format': 'gray'})
    with pytest.raises(ValueError, match='没有 U'):
        frame_to_rgb(f, component='U')


@pytest.mark.parametrize('depth', [8, 10, 12])
def test_planar_reference_read_and_exact_json_psnr(tmp_path, depth):
    f = frame(depth)
    path = tmp_path / 'reference.yuv'
    data = b''.join(p.tobytes() for p in f.planes)
    path.write_bytes(data * 2)
    reference = read_reference_frame(path, f, 1)
    assert all(np.array_equal(a, b) for a, b in zip(f.planes, reference.planes))
    report = comparison_dict(f, reference)
    assert report['exact']
    assert report['source'] == 'internal'
    assert report['bit_depth'] == depth
    assert all(p['psnr_db'] is None for p in report['planes'])
    json.dumps(report, allow_nan=False)
    assert np.all(difference_rgb(f, reference) == 128)


def test_nv12_is_deinterleaved_without_swapping_u_v(tmp_path):
    f = frame()
    path = tmp_path / 'reference.nv12'
    path.write_bytes(f.planes[0].tobytes() + bytes([10, 20, 30, 40]))
    reference = read_reference_frame(path, f, 0, layout='nv12')
    assert reference.planes[1].tolist() == [[10, 30]]
    assert reference.planes[2].tolist() == [[20, 40]]
    with pytest.raises(ValueError, match='NV12'):
        read_reference_frame(path, frame(10), 0, layout='nv12')


def test_difference_uses_signed_high_depth_samples_without_overflow():
    f = frame(12)
    y = f.planes[0].copy()
    y[0, 0] = 4095
    changed = f.model_copy(update={'planes': (y, *f.planes[1:])})
    result = compare_frames(f, changed)[0]
    assert result.mismatches == 1
    assert result.first_difference == dict(x=0, y=0, actual=256, reference=4095)
    assert result.mse == pytest.approx(3839**2 / 8)
    assert difference_rgb(f, changed)[0, 0, 0] == 255
    assert difference_rgb(changed, f)[0, 0, 0] == 0


def test_reference_frame_bounds_and_partial_input_are_rejected(tmp_path):
    f = frame()
    path = tmp_path / 'reference.yuv'
    path.write_bytes(b''.join(p.tobytes() for p in f.planes))
    for number in [-1, 1]:
        with pytest.raises(ValueError):
            read_reference_frame(path, f, number)
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match='完整帧'):
        read_reference_frame(path, f, 0)


def test_high_depth_reference_rejects_unsupported_msb_alignment(tmp_path):
    f = frame(10)
    path = tmp_path / 'normalized.yuv'
    path.write_bytes(b''.join((p << 6).tobytes() for p in f.planes))
    with pytest.raises(ValueError, match='低位对齐'):
        read_reference_frame(path, f, 0)


def test_reference_uses_explicit_display_order_and_offset(tmp_path):
    f = frame()
    second = f.model_copy(update={'planes': (np.full_like(f.planes[0], 32), *f.planes[1:])})
    path = tmp_path / 'reference.yuv'
    path.write_bytes(b''.join(p.tobytes() for p in f.planes) + b''.join(p.tobytes() for p in second.planes))
    session = SimpleNamespace(frame=lambda *a, **kw: f,
                              require_index=lambda: SimpleNamespace(entry=lambda n: SimpleNamespace(display_order=2)))
    _, ref, report = compare_session_frame(session, path, 0, order='display', offset=1)
    assert ref.planes[0][0, 0] == 32
    assert report['reference_frame'] == 1
    assert not report['exact']
    with pytest.raises(ValueError, match='格式中途改变'):
        compare_session_frame(session, path, 0, expected_format=('different',))
