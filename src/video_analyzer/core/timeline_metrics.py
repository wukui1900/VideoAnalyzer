"""Per-picture measurements for the navigation strip."""
from fractions import Fraction
from math import ceil


def rolling_bitrate(entries, frame_rate, *, cancel=None):
    """One-second trailing bitrate in presentation time, keyed by decode order."""
    timed = []
    scales = {}
    for i, entry in enumerate(entries):
        if cancel is not None and i % 1024 == 0:
            cancel.raise_if_cancelled()
        association = entry.timestamp_association
        if entry.timestamp_status != 'verified' or entry.pts is None or not association:
            break
        base = association.time_base
        if base not in scales:
            scales[base] = Fraction(base)
        timed.append((entry.pts * scales[base], entry))
    if len(timed) == len(entries) and timed:
        timed.sort(key=lambda pair: pair[0])
        basis = '已核对 PTS'
    elif frame_rate and frame_rate > 0:
        display_ready = all(e.display_order is not None for e in entries)
        ordered = sorted(entries, key=lambda e: e.display_order) if display_ready else entries
        width = ceil(frame_rate)
        total = 0
        values = {}
        for i, entry in enumerate(ordered):
            if cancel is not None and i % 1024 == 0:
                cancel.raise_if_cancelled()
            total += entry.size_bytes * 8
            if i >= width:
                total -= ordered[i-width].size_bytes * 8
            values[entry.decode_order] = total
        return values, '按轨道帧率估算 · ' + ('显示序' if display_ready else '解码序')
    else:
        return {}, '缺少可靠时间戳或帧率'

    values = {}
    start = total = 0
    i = 0
    while i < len(timed):
        if cancel is not None:
            cancel.raise_if_cancelled()
        time = timed[i][0]
        while start < i and timed[start][0] <= time - 1:
            total -= timed[start][1].size_bytes * 8
            start += 1
        end = i
        while end < len(timed) and timed[end][0] == time:
            total += timed[end][1].size_bytes * 8
            end += 1
        for _, entry in timed[i:end]:
            values[entry.decode_order] = total
        i = end
    return values, basis
