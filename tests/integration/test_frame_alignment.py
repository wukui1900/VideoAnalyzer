"""Reordered pictures must use one frame identity across pixels and blocks."""
import numpy as np
import pytest
from video_analyzer.core.session import AnalysisSession
from video_analyzer.adapters.pyav.decode import decode_range
from video_analyzer.adapters.ffmpeg.blockdata import FfmpegBlockDataProvider


@pytest.mark.parametrize('name', ['basic.mp4', 'hevc_basic.mp4', 'vvc_ibc_off.266'])
def test_pixels_use_display_position_but_keep_access_unit_identity(fixture_path, name):
    session = AnalysisSession.open(fixture_path(name))
    try:
        session.build_index()
        entry = next(e for e in session.index.entries if e.display_order != e.decode_order)
        width, height = session._dimensions(entry)
        reference = decode_range(session.es.data_path, start_frame=entry.display_order,
            count=1, width=width, height=height, pix_fmt=session._pix_fmt(entry))[0]
        actual = session.frame(entry.decode_order)
        assert actual.ok, actual.error_zh
        assert actual.decode_order == entry.decode_order
        for expected, got in zip(reference.planes, actual.planes):
            np.testing.assert_array_equal(expected, got)
    finally:
        session.clear_caches()


def test_ffmpeg_block_side_data_uses_same_display_position(fixture_path):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    provider = None
    try:
        session.build_index()
        entry = session.index.entry(1)
        assert entry.display_order != 1
        provider = FfmpegBlockDataProvider(session.es.data_path)
        reference = provider.get_blocks(session.es, entry.display_order)
        actual = session.blocks(1)
        assert actual.ok and reference.ok
        assert actual.frame_decode_order == 1
        assert actual.blocks == reference.blocks
    finally:
        if provider is not None:
            provider.close()
        session.clear_caches()


def test_vvc_pixels_match_vtm_reconstruction_for_block_poc(fixture_path, tmp_path):
    import subprocess
    from video_analyzer.adapters.vtm.blockdata import find_decoder, available
    if not available():
        pytest.skip('tracing VTM required')
    session = AnalysisSession.open(fixture_path('vvc_ibc_off.266'))
    try:
        session.build_index()
        entry = session.index.entry(0)
        assert entry.display_order != 0
        width, height = session._dimensions(entry)
        output = tmp_path / 'recon.yuv'
        result = subprocess.run([str(find_decoder()), '-b', str(session.es.data_path),
            '-o', str(output)], capture_output=True, text=True, timeout=30, check=False)
        assert result.returncode == 0, result.stderr
        fmt = session._pix_fmt(entry)
        assert fmt == 'yuv420p10le', 'fixture format changed; update reconstruction reader'
        raw = np.frombuffer(output.read_bytes(), dtype='<u2')
        samples = width * height * 3 // 2
        assert raw.size == samples * session.frame_count
        expected_y = raw[entry.display_order * samples:entry.display_order * samples + width * height].reshape(height, width)
        frame = session.frame(entry.decode_order)
        blocks = session.blocks(entry.decode_order)
        assert blocks.poc == entry.poc
        np.testing.assert_array_equal(frame.planes[0], expected_y)
    finally:
        session.clear_caches()
