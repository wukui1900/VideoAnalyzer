"""Exercise real tools behind a git-shaped identity, without inventing API evidence."""
import re

import pytest


@pytest.fixture
def git_registry(monkeypatch):
    from video_analyzer.adapters import registry
    original = registry._run_probe

    def run(argv, **kwargs):
        result = original(argv, **kwargs)
        if argv[-1] == '-version':
            # Only the build identifier changes. Library versions and all CLI
            # feature lists come from the actual installed executable.
            result.stdout = re.sub(
                r'^(ffmpeg|ffprobe) version \S+',
                r'\1 version git-2024-03-08-9b86a29', result.stdout)
        return result

    monkeypatch.setattr(registry, '_run_probe', run)
    result = registry.probe()
    if any(result.tools[name].availability is registry.Availability.VERSION_TOO_OLD
           for name in ('ffmpeg', 'ffprobe')):
        pytest.skip('actual FFmpeg API is older than the supported minimum')
    return result


@pytest.mark.needs_ffmpeg
def test_git_identity_supports_actual_demux_decode_and_blocks(git_registry, fixture_path, tmp_path, monkeypatch):
    from video_analyzer.adapters import backend
    from video_analyzer.adapters.registry import Capability
    from video_analyzer.core.session import AnalysisSession
    from video_analyzer.models.enums import AvailabilityState

    assert git_registry.has(Capability.DEMUX)
    assert git_registry.has(Capability.DECODE)
    assert 'demux:h264' in git_registry.tools['ffmpeg'].verified_features
    assert 'decode:h264' in git_registry.tools['ffmpeg'].verified_features
    assert git_registry.tools['ffprobe'].verified_features == ('packet_probe',)
    monkeypatch.setattr(backend, 'select_backend', lambda prefer=None: backend.Backend.SUBPROCESS)
    session = AnalysisSession.open(fixture_path('basic.mp4'), es_out=tmp_path / 'video.h264')
    try:
        session.build_index()
        assert session.es.data_path.stat().st_size > 0
        assert session.frame(1).ok
        blocks = session.blocks(1)
        if git_registry.has(Capability.BLOCK_QP):
            assert blocks.availability is AvailabilityState.AVAILABLE
            assert blocks.blocks
            assert any(block.qp is not None for block in blocks.blocks)
        else:
            assert blocks.availability is not AvailabilityState.AVAILABLE
    finally:
        session.clear_caches()
