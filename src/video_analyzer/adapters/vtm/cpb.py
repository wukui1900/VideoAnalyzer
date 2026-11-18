"""Reconstruct AU-level VVC CPB from decoder-evidenced SPS and SEI."""
from collections import defaultdict
from fractions import Fraction
from math import ceil
from pathlib import Path
import re
import tempfile

from video_analyzer.adapters.ffmpeg.runner import run
from video_analyzer.adapters.vtm.blockdata import DECODE_TIMEOUT, find_decoder
from video_analyzer.syntax.cpb import occupancy_rows

_HRD = re.compile(r'VA_HRD (\d+) (-?\d+)( \d+){10}\s*$')


def analyze_cpb(session, *, cancel):
    index = session.index
    if index is None or index.is_light or index.parse_result is None or not index.entries:
        raise ValueError('VVC 缓冲分析需要完整帧索引')
    if any(entry.picture_identity is None or entry.picture_identity.status != 'derived'
           for entry in index.entries):
        raise ValueError('VVC 缓冲分析需要可核对的逐帧身份')
    with tempfile.TemporaryDirectory(prefix='va-vvc-hrd-') as directory:
        trace = Path(directory) / 'hrd.txt'
        decoder = find_decoder()
        result = run([str(decoder), '-b', str(session.es.data_path),
                      f'--TraceFile={trace}', '--TraceRule=D_VA_HRD:va_frame>=0'],
                     timeout=DECODE_TIMEOUT, cancel=cancel, check=False)
        if result.returncode or not trace.is_file():
            raise ValueError('VTM HRD 跟踪不可用，需要支持 HRD 导出的 DecoderApp')
        with trace.open(encoding='utf-8') as stream:
            return _analyze_trace(index, stream, cancel=cancel)


def _analyze_trace(index, lines, *, cancel):
    bytes_by_au = defaultdict(int)
    au_by_nal = {}
    for i, nal in enumerate(index.parse_result.nals):
        if i % 1024 == 0:
            cancel.raise_if_cancelled()
        bytes_by_au[nal.au_index] += nal.length_bytes
        au_by_nal[nal.index] = nal.au_index
    previous_end = Fraction(0)
    timing = []
    parameters = None
    for row in lines:
        cancel.raise_if_cancelled()
        if not row.strip():
            continue
        if not _HRD.fullmatch(row):
            raise ValueError('VTM HRD 记录格式无效')
        n, poc, rate, capacity, units, scale, cbr, low_delay, delay, period, initial, offset = map(int, row.split()[1:])
        if n >= len(index.entries) or n != len(timing) or poc != index.entries[n].poc:
            raise ValueError('VTM HRD 记录与源帧的解码序号或 POC 不一致')
        if min(rate, capacity, units, scale, delay) <= 0 or any(flag not in (0, 1) for flag in (cbr, low_delay, period)):
            raise ValueError('VTM HRD 信令值无效')
        current = rate, capacity, units, scale, cbr, low_delay
        if parameters is not None and current != parameters:
            raise ValueError('VVC SPS HRD 调度切换尚未支持')
        parameters = current
        tick = Fraction(units, scale)
        if not n and not period:
            raise ValueError('VVC 首帧缺少缓冲期 SEI')
        if period:
            period_delay = Fraction(initial, 90000)
            period_offset = Fraction(offset, 90000)
        nominal = anchor + tick*delay if n else period_delay
        if n and nominal <= previous_nominal:
            raise ValueError('VVC 名义移除时间逆序')
        previous_nominal = nominal
        if period:
            anchor = nominal
        earliest = nominal-period_delay-(0 if period else period_offset)
        start = max(previous_end, earliest) if n and not cbr else previous_end
        entry = index.entries[n]
        pictures = {au_by_nal.get(k) for k in entry.nal_indices}
        if len(pictures) != 1 or any(au is None or au < 0 for au in pictures):
            raise ValueError('VVC AU 字节量无法与图像关联')
        size = bytes_by_au[next(iter(pictures))]*8
        end = start + Fraction(size, rate)
        removal = nominal
        if low_delay and end > nominal:
            removal += tick*ceil((end-nominal)/tick)
        if not size or (timing and removal < timing[-1][3]):
            raise ValueError('VVC AU 字节量缺失或实际移除时间逆序')
        timing.append((n, start, end, removal, size))
        previous_end = end
    if len(timing) != len(index.entries):
        raise ValueError('VVC 需要单时序子层、单 NAL 调度项、完整 BP/PT SEI 和逐帧原生记录')
    return rate, capacity, occupancy_rows(timing, rate, capacity, cancel=cancel)
