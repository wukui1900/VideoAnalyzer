"""An index is not proof that pixels can be decoded (I01/I15)."""
import pytest
from video_analyzer.core.session import AnalysisSession


@pytest.mark.needs_ffmpeg
@pytest.mark.parametrize('name', ['basic.mp4', 'hevc_basic.mp4', 'av1_basic.ivf', 'vvc_ibc_off.266'])
def test_each_codec_reaches_actual_pixels(fixture_path, name):
    session = AnalysisSession.open(fixture_path(name))
    try:
        session.build_index()
        frame = session.frame(0)
        assert frame.ok, frame.error_zh
        assert frame.planes[0].shape == (frame.height, frame.width)
        assert frame.pixel_yuv(0, 0) is not None
    finally:
        session.clear_caches()
