import numpy as np
import pytest
from video_analyzer.adapters.ffmpeg.decode import _frame_from_bytes, _bytes_per_sample, plane_shapes


@pytest.mark.parametrize('fmt,depth', [('gray12le', 12), ('yuv444p12le', 12), ('yuv420p10le', 10)])
def test_raw_pixel_samples_keep_depth_and_values(fmt, depth):
    shapes = plane_shapes(fmt, 4, 4)
    planes = [np.full(shape, (1 << depth) - 1, dtype=np.uint16) for shape in shapes]
    frame = _frame_from_bytes(b''.join(p.tobytes() for p in planes), decode_order=0,
        shapes=shapes, width=4, height=4, pix_fmt=fmt, bps=_bytes_per_sample(fmt))
    assert frame.bit_depth == depth
    assert frame.pixel_yuv(0, 0)[0] == (1 << depth) - 1


def test_pyav_12bit_monochrome_is_not_downconverted():
    av = pytest.importorskip('av')
    from video_analyzer.adapters.pyav.decode import _to_decoded
    frame = av.VideoFrame(16, 16, 'gray12le')
    plane = frame.planes[0]
    plane.update(np.full(plane.buffer_size // 2, 4095, dtype=np.uint16).tobytes())
    decoded = _to_decoded(frame, 0, 16, 16, 'gray12le')
    assert decoded.bit_depth == 12
    assert decoded.pixel_yuv(0, 0)[0] == 4095
