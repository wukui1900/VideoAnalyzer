from fractions import Fraction
from types import SimpleNamespace
import subprocess

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken
from video_analyzer.core.session import AnalysisSession
from video_analyzer.core.timeline_metrics import rolling_bitrate
from video_analyzer.models.frame import FrameIndexEntry
from video_analyzer.syntax.h264.cpb import analyze_cpb


def test_bitrate_groups_verified_pts_and_uses_display_order_for_rate_fallback():
    entries = tuple(FrameIndexEntry(decode_order=i, display_order=display, byte_offset=i, size_bytes=size)
                    for i, (display, size) in enumerate(((0, 4), (2, 12), (1, 8))))
    assert rolling_bitrate(entries, None)[0] == {}
    values, basis = rolling_bitrate(entries, Fraction(2))
    assert values == {0: 32, 2: 96, 1: 160} and '估算' in basis
    values, basis = rolling_bitrate([
        SimpleNamespace(decode_order=i, pts=pts, size_bytes=size, timestamp_status='verified',
                        timestamp_association=SimpleNamespace(time_base='1/10'))
        for i, (pts, size) in enumerate(((0, 4), (10, 12), (10, 8)))
    ], None)
    assert values == {0: 32, 1: 160, 2: 160} and 'PTS' in basis


@pytest.mark.needs_ffmpeg
@pytest.mark.parametrize('mode,keyint,frames', [('cbr', 250, 15), ('vbr', 8, 24)])
def test_cpb_uses_signaled_avc_rate_capacity_and_removal_clock(tmp_path, mode, keyint, frames):
    path = tmp_path / 'hrd.h264'
    command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
               'testsrc2=size=160x96:rate=25', '-frames:v', str(frames), '-c:v', 'libx264',
               '-b:v', '200k', '-minrate', '200k', '-maxrate', '200k', '-bufsize', '400k',
               '-x264-params', f'nal-hrd={mode}:keyint={keyint}:min-keyint={keyint}:scenecut=0', '-f', 'h264', str(path)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    if 'Unknown encoder' in result.stderr:
        pytest.skip('FFmpeg lacks the libx264 fixture encoder')
    assert result.returncode == 0, result.stderr
    token = CancelToken()
    with AnalysisSession.open(path, cancel=token) as session:
        index = session.ensure_full_index(cancel=token)
        rate, capacity, rows = analyze_cpb(index, cancel=token)
    assert (rate, capacity, len(rows)) == (200000, 400000, frames)
    assert [row[3] - rows[0][3] for row in rows] == pytest.approx([n * 0.04 for n in range(frames)])
    assert all(row[1] < row[2] <= row[3] and not row[6] and not row[7] for row in rows)


def test_bit_spans_skip_emulation_prevention_byte():
    from video_analyzer.syntax.bitreader import BitReader, extract_rbsp
    from video_analyzer.syntax.tree import TreeBuilder

    rbsp = extract_rbsp(b'\0\0\x03\x02')
    builder = TreeBuilder(BitReader(rbsp.data), rbsp, 800)
    with builder.structure('test'):
        assert builder.u('crossing', 24) == 2
    field = builder.root().find('crossing')
    assert field.bit_offset == 800 and field.bit_length == 24
    assert field.es_bit_spans == ((800, 16), (824, 8))


@pytest.mark.needs_ffmpeg
def test_hevc_cpb_on_x265_hrd_sample(tmp_path):
    from video_analyzer.syntax.hevc.cpb import analyze_cpb as analyze_hevc_cpb

    path = tmp_path / 'hrd.265'
    result = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
        'testsrc2=size=160x96:rate=25', '-frames:v', '12', '-c:v', 'libx265', '-x265-params',
        'hrd=1:vbv-maxrate=200:vbv-bufsize=400:keyint=30:pools=1:log-level=error', '-f', 'hevc', str(path)],
        capture_output=True, text=True, timeout=15)
    if 'Unknown encoder' in result.stderr:
        pytest.skip('FFmpeg lacks libx265')
    assert result.returncode == 0, result.stderr
    token = CancelToken()
    with AnalysisSession.open(path, cancel=token) as session:
        index = session.ensure_full_index(cancel=token)
        rate, capacity, rows = analyze_hevc_cpb(index, cancel=token)
    assert (rate, capacity, len(rows)) == (200000, 400000, 12)
    assert [row[3] - rows[0][3] for row in rows] == pytest.approx([n * .04 for n in range(12)])
    assert all(row[1] < row[2] <= row[3] and not row[6] and not row[7] for row in rows)


def test_avc_reference_inventory_handles_reordered_pictures(fixture_path):
    from video_analyzer.syntax.h264.references import reference_inventory

    token = CancelToken()
    with AnalysisSession.open(fixture_path('basic.mp4'), cancel=token) as session:
        index = session.ensure_full_index(cancel=token)
        pictures, lists = reference_inventory(index, 2, cancel=token)
    assert {pic.decode_order for pic in pictures} >= {0, 2}
    assert {lane: [pic.decode_order for pic in refs] for _, lane, refs in lists} == {0: [0], 1: [1]}


@pytest.mark.needs_ffmpeg
def test_av1_slots_replay_hidden_frames_and_show_existing(fixture_path):
    from video_analyzer.adapters.ffmpeg.av1_references import reference_inventory

    token = CancelToken()
    with AnalysisSession.open(fixture_path('av1_basic.ivf'), cancel=token) as session:
        session.ensure_full_index(cancel=token)
        rows = reference_inventory(session, 5, cancel=token)
    assert len([role for _, role in rows if role.startswith('槽位 ')]) == 8
    assert (3, '重显槽位 5') in [(pic.decode_order, role) for pic, role in rows]


@pytest.mark.needs_ffmpeg
@pytest.mark.parametrize('mode', [1, 2])
def test_av1_smoothing_buffer_uses_annex_e_timing(tmp_path, mode):
    from video_analyzer.adapters.ffmpeg.av1_cpb import analyze_cpb as analyze_av1_cpb

    path = tmp_path / 'scheduled.ivf'
    result = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
        'testsrc2=size=160x96:rate=25', '-frames:v', '12', '-c:v', 'libaom-av1', '-b:v', '200k',
        '-cpu-used', '8', '-lag-in-frames', '0', '-aom-params', f'timing-info={mode}', '-f', 'ivf', str(path)],
        capture_output=True, text=True, timeout=15)
    if 'Unknown encoder' in result.stderr or 'timing-info: Invalid parameter' in result.stderr:
        pytest.skip('FFmpeg lacks the required libaom schedule mode')
    assert result.returncode == 0, result.stderr
    token = CancelToken()
    with AnalysisSession.open(path, cancel=token) as session:
        session.ensure_full_index(cancel=token)
        rate, capacity, rows = analyze_av1_cpb(session, cancel=token)
    assert (rate, capacity, len(rows)) == (1500000, 1500000, 12)
    if mode == 2:
        assert [row[3] for row in rows] == pytest.approx([.5 + n*.04 for n in range(12)])
    else:
        assert rows[0][3] == pytest.approx(70000/90000)
        assert rows[1][3] - rows[0][3] == pytest.approx(160*96/5529600)
        assert all(b[3] > a[3] for a, b in zip(rows, rows[1:]))
    assert all(row[1] < row[2] <= row[3] and not row[6] and not row[7] for row in rows)


def test_vvc_native_cpb_rows_require_complete_matching_picture_identity():
    from video_analyzer.adapters.vtm.cpb import _analyze_trace

    nals = [SimpleNamespace(au_index=i, index=i, length_bytes=100) for i in range(2)]
    entries = [SimpleNamespace(poc=i, decode_order=i, nal_indices=(i,)) for i in range(2)]
    index = SimpleNamespace(entries=entries, parse_result=SimpleNamespace(nals=nals))
    rows = ['VA_HRD 0 0 100000 200000 1 25 0 0 1 1 90000 90000\n',
            'VA_HRD 1 1 100000 200000 1 25 0 0 1 0 0 0\n']
    rate, capacity, result = _analyze_trace(index, rows, cancel=CancelToken())
    assert (rate, capacity) == (100000, 200000)
    assert result[1][3] == pytest.approx(1.04)
    with pytest.raises(ValueError, match='POC'):
        _analyze_trace(index, [rows[0], rows[1].replace('1 1 100000', '1 2 100000')], cancel=CancelToken())
    with pytest.raises(ValueError, match='完整'):
        _analyze_trace(index, rows[:1], cancel=CancelToken())
