"""A native endpoint must prove the identity and completeness of cached blocks."""

import pytest

from video_analyzer.adapters.ffmpeg.runner import Cancelled, CancelToken
from video_analyzer.adapters.vtm import completed_trace
from video_analyzer.adapters.vtm.completed_trace import MissingTraceHeader, read_completed_frame
from video_analyzer.adapters.vtm.trace_store import TraceCacheError, TraceStore
from video_analyzer.adapters.vtm.vtmbms import MAGIC, VtmbmsError


def _header():
    return [MAGIC, '# Sequence size: [320x 240]',
            '# Block Statistic Type: Depth; Integer; [0, 7]']


def _stat(poc, value=2):
    return f'BlockStat: POC {poc} @(0,0) [8x8] Depth={value}'


def _trace(tmp_path, *, number=5, poc=0, lines=None, header=True, marker=True):
    data = _header() if header else []
    data += [_stat(poc)] if lines is None else lines
    if marker:
        data.append(f'VA_COMPLETE version=1 frame={number} poc={poc}')
    path = tmp_path / 'completed.txt'
    path.write_text('\n'.join(data) + '\n')
    return path


def _output(number=5, poc=0, completed=6):
    return f'POC {poc} [MD5:verified,(OK)]\nVA_STOP frame={number} poc={poc} completed={completed}\n'


def test_capture_persists_validated_frame_without_reopening_or_reparsing_trace(tmp_path,monkeypatch):
    path=_trace(tmp_path)
    data=read_completed_frame(path,5,clean=True,output=_output(),capture_cache=True)
    path.unlink()  # Persistence must use the validated snapshot, not a second read.
    import video_analyzer.adapters.vtm.trace_store as module
    original=module.parse_data_line
    def no_reparse(line):raise AssertionError('Persistence reparsed a validated line')
    monkeypatch.setattr(module,'parse_data_line',no_reparse)
    store=TraceStore(tmp_path/'cache','source/backend/channel')
    store.build_completed_frame(5,data)
    assert not store.path.exists()  # Never assert full-stream EOF with one frame.
    monkeypatch.setattr(module,'parse_data_line',original)
    reopened=store.for_frame(5).load(0)
    assert reopened[1:]==data[1:]
    assert reopened[0]['header']==data[0]['header'] and '_compressed_stats' not in reopened[0]
    assert store.for_frame(5).load(1)[2] is None


@pytest.mark.parametrize('fault',['cancel','quota','sqlite'])
def test_captured_cache_write_failure_preserves_ready_index(tmp_path,monkeypatch,fault):
    import sqlite3
    import video_analyzer.adapters.vtm.trace_store as module
    data=read_completed_frame(_trace(tmp_path),5,clean=True,output=_output(),capture_cache=True)
    store=TraceStore(tmp_path/'cache','identity')
    store.build_completed_frame(5,data)
    old=store.for_frame(5).path.read_bytes()
    token=CancelToken()
    if fault=='cancel':token.cancel()
    if fault=='quota':store.max_bytes=1
    if fault=='sqlite':
        def full(*a,**kw):raise sqlite3.OperationalError('database or disk is full')
        monkeypatch.setattr(module.sqlite3,'connect',full)
    with pytest.raises(Cancelled if fault=='cancel' else TraceCacheError):
        store.build_completed_frame(5,data,cancel=token)
    assert store.for_frame(5).path.read_bytes()==old
    assert not list(store.root.glob('*.tmp'))


@pytest.mark.parametrize('lines,marker', [([_stat(1)],True),([_stat(0)],False),
    ([_stat(0),'VA_COMPLETE version=1 frame=5 poc=0',_stat(0)],False)])
def test_compressed_capture_keeps_all_completion_checks(tmp_path,lines,marker):
    with pytest.raises(VtmbmsError):
        read_completed_frame(_trace(tmp_path,lines=lines,marker=marker),5,
            clean=True,output=_output(),capture_cache=True)


@pytest.mark.parametrize(('number', 'poc'), [(0, 0), (1, 4), (5, 0), (8, -1)])
def test_complete_trace_uses_native_ordinal_independent_of_poc(tmp_path, number, poc):
    path = _trace(tmp_path, number=number, poc=poc)
    metadata, actual_poc, stats = read_completed_frame(path, number, clean=True,
        output=_output(number, poc, number + 1))
    assert metadata == dict(header=_header(), reason='', frames=1)
    assert actual_poc == poc
    assert len(stats) == 1 and stats[0].poc == poc and stats[0].scalar == 2


@pytest.mark.parametrize('marker', [False, True])
def test_decoder_failure_cannot_validate_even_a_matching_complete_marker(tmp_path, marker):
    with pytest.raises(VtmbmsError, match='未正常完成'):
        read_completed_frame(_trace(tmp_path, marker=marker), 5,
                             clean=False, output=_output())


def test_missing_marker_rejects_an_otherwise_valid_frame(tmp_path):
    with pytest.raises(VtmbmsError, match='完成标记'):
        read_completed_frame(_trace(tmp_path, marker=False), 5,
                             clean=True, output=_output())


@pytest.mark.parametrize('output', ['', _output(4), _output(completed=0), _output(completed=5), _output() + _output()])
def test_native_stop_must_be_unique_and_match_requested_ordinal(tmp_path, output):
    with pytest.raises(VtmbmsError, match='原生停止终点'):
        read_completed_frame(_trace(tmp_path), 5, clean=True, output=output)


@pytest.mark.parametrize(('marker_frame', 'marker_poc'), [(4, 0), (5, 2)])
def test_complete_marker_must_match_native_stop_frame_and_poc(tmp_path, marker_frame, marker_poc):
    path = _trace(tmp_path, number=marker_frame, poc=marker_poc, lines=[_stat(0)])
    with pytest.raises(VtmbmsError, match='完成标记身份'):
        read_completed_frame(path, 5, clean=True, output=_output())


@pytest.mark.parametrize('lines', [[_stat(2)], [_stat(0), _stat(2)], ['BlockStat: truncated']])
def test_mixed_poc_or_malformed_statistics_are_rejected(tmp_path, lines):
    with pytest.raises(VtmbmsError, match='格式或 POC'):
        read_completed_frame(_trace(tmp_path, lines=lines), 5, clean=True, output=_output())


@pytest.mark.parametrize('suffix', [_stat(0), 'VA_COMPLETE version=1 frame=5 poc=0'])
def test_marker_must_be_the_last_nonblank_line(tmp_path, suffix):
    path = _trace(tmp_path)
    with path.open('a') as stream:
        stream.write('\n' + suffix + '\n')
    with pytest.raises(VtmbmsError, match='完成标记之后'):
        read_completed_frame(path, 5, clean=True, output=_output())


def test_empty_completed_frame_is_not_valid(tmp_path):
    with pytest.raises(VtmbmsError, match='完整块统计'):
        read_completed_frame(_trace(tmp_path, lines=[]), 5, clean=True, output=_output())


def test_verified_old_backend_without_header_has_distinct_fallback_signal(tmp_path):
    with pytest.raises(MissingTraceHeader):
        read_completed_frame(_trace(tmp_path, header=False), 5, clean=True, output=_output())
    # Missing headers must never hide a partial trace or incorrect identity.
    with pytest.raises(VtmbmsError) as error:
        read_completed_frame(_trace(tmp_path, header=False, marker=False), 5,
                             clean=True, output=_output())
    assert not isinstance(error.value, MissingTraceHeader)


def test_cancel_before_parse_and_during_large_frame(tmp_path):
    path = _trace(tmp_path, lines=[_stat(0)] * 2100)
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        read_completed_frame(path, 5, clean=True, output=_output(), cancel=token)

    class CancelDuringParse:
        checks = 0

        def raise_if_cancelled(self):
            self.checks += 1
            if self.checks == 2:
                raise Cancelled()

    token = CancelDuringParse()
    with pytest.raises(Cancelled):
        read_completed_frame(path, 5, clean=True, output=_output(), cancel=token)
    assert token.checks == 2


def test_oversized_frame_is_rejected_before_parsing(tmp_path, monkeypatch):
    path = _trace(tmp_path)
    monkeypatch.setattr(completed_trace, 'MAX_FRAME_BYTES', path.stat().st_size - 1)
    with pytest.raises(TraceCacheError, match='parse limit'):
        read_completed_frame(path, 5, clean=True, output=_output())


def test_completed_frame_cache_cannot_impersonate_stream_or_other_ordinal(tmp_path):
    stream = TraceStore(tmp_path / 'cache', 'stream-and-decoder-identity')
    fifth, first = stream.for_frame(5), stream.for_frame(0)
    assert len({stream.path, fifth.path, first.path}) == 3
    fifth.build(_trace(tmp_path), clean=True)
    assert stream.load(0) is None and first.load(0) is None
    reopened = TraceStore(stream.root, stream.key).for_frame(5)
    assert reopened.load(0)[1] == 0
    assert reopened.load(0)[2][0].scalar == 2
    assert reopened.load(5)[2] is None
    with pytest.raises(ValueError):
        stream.for_frame(-1)
