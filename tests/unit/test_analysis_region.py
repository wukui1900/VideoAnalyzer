import numpy as np
import pytest

from video_analyzer.core.color import frame_to_rgb
from video_analyzer.core.region import region_statistics
from video_analyzer.models.enums import AvailabilityState
from video_analyzer.models.frame import DecodedFrame


def frame(planes, **options):
    h, w = planes[0].shape
    return DecodedFrame(decode_order=0, availability=AvailabilityState.AVAILABLE,
                        width=w, height=h, planes=tuple(planes), **options)


def test_region_uses_last_included_pixel_for_subsampled_chroma():
    planes = [np.arange(24, dtype=np.uint8).reshape(4, 6),
              np.array([[10, 20, 30], [40, 50, 60]], dtype=np.uint8)]
    rows = region_statistics(frame(planes), (1, 1, 2, 2))
    assert rows[0]['rect'] == (1, 1, 2, 2)
    assert rows[1]['rect'] == (0, 0, 2, 2)
    for row, expected in zip(rows, (planes[0][1:3, 1:3], planes[1][:, :2])):
        assert row['mean'] == pytest.approx(expected.mean())
        assert row['stddev'] == pytest.approx(expected.std())
        assert row['minimum'] == expected.min()
        assert row['maximum'] == expected.max()


def test_signed_and_high_depth_values_never_overflow_squares():
    samples = np.array([[-1023, 0, 1023], [800, -800, 1000]], dtype=np.int16)
    row = region_statistics(frame([samples], bit_depth=10, sample_domain='residual'), (0, 0, 3, 2))[0]
    assert row['mean'] == pytest.approx(samples.mean())
    assert row['stddev'] == pytest.approx(samples.std())
    rgb = frame_to_rgb(frame([samples], bit_depth=10, sample_domain='residual'))
    assert list(rgb[0, :, 0]) == [1, 128, 255]
    assert np.array_equal(rgb[:, :, 0], rgb[:, :, 1])


@pytest.mark.parametrize('rect', [(0, 0, 0, 1), (-1, 0, 1, 1), (0, 0, 4, 1), (0, 0, True, 1)])
def test_invalid_region_is_not_silently_clamped(rect):
    with pytest.raises(ValueError):
        region_statistics(frame([np.zeros((3, 3), dtype=np.uint8)]), rect)
