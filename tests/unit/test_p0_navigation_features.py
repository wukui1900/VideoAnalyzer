from types import SimpleNamespace
import json
import pytest

from video_analyzer.core.navigation import FrameNavigation
from video_analyzer.core.features import stage_readiness
from video_analyzer.models.features import FeatureState as S, FeatureStatus


def nav(values):
    return FrameNavigation.from_entries([SimpleNamespace(decode_order=i, display_order=v) for i, v in enumerate(values)])


def test_b_frame_navigation_is_bijective_and_stable_across_poc_resets():
    model = nav([0, 4, 2, 1, 3])
    assert model.display_ready
    assert [model.decode_at(i) for i in range(5)] == [0, 3, 2, 4, 1]
    assert [model.position(n) for n in (0, 3, 2, 4, 1)] == list(range(5))
    assert model.decode_at(-1) is None and model.decode_at(5) is None


@pytest.mark.parametrize('values', [[], [0, None], [0, 0], [0, 2], [True, 0]])
def test_incomplete_or_nonunique_display_order_cannot_fall_back_to_decode(values):
    model = nav(values)
    assert not model.display_ready
    with pytest.raises(ValueError):
        model.decode_at(0)


@pytest.mark.parametrize('options, expected', [
    ({'codec': ''}, S.NOT_LOADED),
    ({'codec': 'hevc'}, S.UNSUPPORTED),
    ({'width': 8192}, S.UNSUPPORTED),
    ({'height': 4320}, S.UNSUPPORTED),
    ({'backend': None}, S.PROBING),
    ({'backend': FeatureStatus(S.BACKEND_MISSING, 'missing')}, S.BACKEND_MISSING),
    ({'light': True}, S.NEED_INDEX),
    ({'poc': None}, S.UNAVAILABLE),
    ({}, S.READY),
    ({'result': FeatureStatus(S.VERIFIED, 'checked')}, S.VERIFIED),
])
def test_readiness_does_not_equate_codec_with_verified_support(options, expected):
    data = dict(codec='vvc', stage='prediction', width=1920, height=1080,
                light=False, poc=0, backend=FeatureStatus(S.READY, 'channels found'))
    data.update(options)
    result = stage_readiness(**data)
    assert result.state is expected
    assert result.can_request == (expected in (S.READY, S.VERIFIED))


def test_vtm_probe_requires_both_real_channels_and_invalidates_changed_binary(tmp_path, monkeypatch):
    from video_analyzer.adapters.vtm import readiness
    path = tmp_path / 'DecoderApp'
    path.write_bytes(b'fake old executable')
    monkeypatch.setattr(readiness, 'find_decoder', lambda: path)
    calls = []
    def run(*args, **kwargs):
        calls.append(args)
        channels = 'D_VA_STAGE\n' if len(calls) == 1 else 'D_VA_STAGE\nD_VA_SIGNALS\n'
        return SimpleNamespace(returncode=1, stdout='Decoder Version 23.14\n'+channels, stderr='No input file')
    monkeypatch.setattr(readiness, 'run', run)
    assert readiness.probe_stage_backend().state is S.BACKEND_INCOMPATIBLE
    assert readiness.probe_stage_backend().state is S.BACKEND_INCOMPATIBLE
    assert len(calls) == 1
    path.write_bytes(b'fake updated executable with both channels')
    assert readiness.probe_stage_backend().state is S.READY
    assert len(calls) == 2


def test_gop_estimate_is_exported_without_strict_boolean():
    from video_analyzer.core.index_builder import StreamIndex
    from video_analyzer.core.statistics import compute_statistics
    from video_analyzer.models.frame import FrameIndexEntry
    from video_analyzer.export.json_export import _statistics
    entries = tuple(FrameIndexEntry(decode_order=i, display_order=i, is_idr=i==0,
                                    byte_offset=i, size_bytes=1) for i in range(3))
    statistics = compute_statistics(StreamIndex(entries=entries))
    gop = statistics.gop_summary
    assert gop.is_closed_gop is None
    assert gop.closed_gop_estimate is True
    assert gop.closed_gop_assessment == 'estimated'
    exported = _statistics(statistics)['gop_summary']
    assert exported['is_closed_gop'] is None
    assert exported['closed_gop_estimate'] is True
    assert exported['closed_gop_basis'] == 'display_order_within_idr_intervals'


def test_abnormal_probe_exit_cannot_be_claimed_ready_even_with_channel_names(tmp_path, monkeypatch):
    from video_analyzer.adapters.vtm import readiness
    path = tmp_path/'broken-decoder'
    path.write_bytes(b'broken')
    monkeypatch.setattr(readiness, 'find_decoder', lambda: path)
    monkeypatch.setattr(readiness, 'run', lambda *a, **kw: SimpleNamespace(returncode=-6,
        stdout='D_VA_STAGE\nD_VA_SIGNALS\n', stderr=''))
    status = readiness.probe_stage_backend()
    assert status.state is S.PROBE_FAILED and not status.can_request
