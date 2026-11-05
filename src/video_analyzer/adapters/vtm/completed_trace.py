"""Validate a single native-frame block trace before publishing its cache.

POC is deliberately not the requested identity: it may reset and pictures may
be decoded out of display order. The native completion marker proves that the
requested decoding ordinal finished, including loop filters and hash checks.
"""
from pathlib import Path
import re

from video_analyzer.adapters.vtm.trace_store import MAX_FRAME_BYTES, TraceCacheError
from video_analyzer.adapters.vtm.vtmbms import VtmbmsError, parse_data_line, parse_header

_COMPLETE = re.compile(r'VA_COMPLETE version=1 frame=(\d+) poc=(-?\d+)\s*$')
_STOP = re.compile(r'^VA_STOP frame=(\d+) poc=(-?\d+) completed=(\d+)\s*$', re.MULTILINE)


class MissingTraceHeader(VtmbmsError):
    """An older stop-capable backend updates va_frame after its header hook."""


def read_completed_frame(path, number, *, clean, output, cancel=None):
    """Return one complete frame, rejecting partial or mixed-identity traces."""
    if not clean:
        raise VtmbmsError('VTM 未正常完成目标帧，拒绝使用部分块统计')
    stops = _STOP.findall(output)
    if len(stops) != 1 or int(stops[0][0]) != number or int(stops[0][2]) != number + 1:
        raise VtmbmsError('原生停止终点与请求帧不一致')
    poc = int(stops[0][1])
    if Path(path).stat().st_size > MAX_FRAME_BYTES:
        raise TraceCacheError('A trace frame exceeds the parse limit')
    header, stats = [], []
    completed = False
    with Path(path).open(encoding='utf-8', errors='strict') as stream:
        for i, line in enumerate(stream):
            if cancel is not None and i % 1024 == 0:
                cancel.raise_if_cancelled()
            if not line.strip():
                continue
            if completed:
                raise VtmbmsError('目标帧完成标记之后仍有统计数据')
            marker = _COMPLETE.fullmatch(line)
            if marker:
                if tuple(map(int, marker.groups())) != (number, poc):
                    raise VtmbmsError('目标帧完成标记身份不一致')
                completed = True
                continue
            if not stats and line.startswith('#'):
                header.append(line.rstrip('\n'))
                continue
            stat = parse_data_line(line)
            if stat is None or stat.poc != poc:
                raise VtmbmsError('目标帧块统计的格式或 POC 不一致')
            stats.append(stat)
    if not completed or not stats:
        raise VtmbmsError('缺少目标帧完整块统计或完成标记')
    if not header:
        raise MissingTraceHeader('旧版 VTM 未输出目标帧统计头部')
    parse_header(header)
    if cancel is not None:
        cancel.raise_if_cancelled()
    # This is a single-frame namespace, never a full-stream EOF assertion.
    return dict(header=header, reason='', frames=1), poc, stats
