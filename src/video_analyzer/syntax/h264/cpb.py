"""AVC Annex C analysis for a constant single NAL HRD schedule."""
from fractions import Fraction
from math import ceil

from video_analyzer.syntax.bitreader import BitReader
from video_analyzer.syntax.cpb import occupancy_rows, timing_payloads


def analyze_cpb(index, *, cancel):
    entries = index.entries
    parsed = index.parse_result
    if index.is_light or parsed is None or not entries or entries[0].sps_ref is None:
        raise ValueError('需要完整索引和有效 SPS')
    sps = parsed.store.sps_versions[entries[0].sps_ref]
    root = sps.root
    if (root.get_int('nal_hrd_parameters_present_flag') != 1 or
            root.get_int('vcl_hrd_parameters_present_flag') == 1 or
            root.get_int('cpb_cnt_minus1') != 0):
        raise ValueError('目前需要单个 AVC NAL HRD 调度项')

    def required(name):
        value = root.get_int(name)
        if value is None:
            raise ValueError(f'缺少 HRD 字段 {name}')
        return value

    rate = (required('bit_rate_value_minus1[0]') + 1) << (6 + required('bit_rate_scale'))
    capacity = (required('cpb_size_value_minus1[0]') + 1) << (4 + required('cpb_size_scale'))
    tick = Fraction(required('num_units_in_tick'), required('time_scale'))
    if tick <= 0:
        raise ValueError('HRD 时钟无效')
    initial_width = 1 + required('initial_cpb_removal_delay_length_minus1')
    delay_width = 1 + required('cpb_removal_delay_length_minus1')
    output_width = 1 + required('dpb_output_delay_length_minus1')
    by_au = {}
    by_nal = {}
    for i, nal in enumerate(parsed.nals):
        if i % 1024 == 0:
            cancel.raise_if_cancelled()
        by_au.setdefault(nal.au_index, []).append(nal)
        by_nal[nal.index] = nal.au_index

    cbr = required('cbr_flag[0]') == 1
    low_delay = root.get_int('low_delay_hrd_flag') == 1
    modulus = 1 << delay_width
    timing = []
    previous_end = Fraction(0)
    previous_nominal = None
    anchor = Fraction(0)
    previous_delay = elapsed = 0
    for i, entry in enumerate(entries):
        cancel.raise_if_cancelled()
        if entry.sps_ref != entries[0].sps_ref or not entry.nal_indices:
            raise ValueError('SPS 切换或 AU 关联缺失，无法保持同一 HRD 调度')
        au = by_nal.get(entry.nal_indices[0])
        if au is None or au < 0 or any(by_nal.get(n) != au for n in entry.nal_indices):
            raise ValueError('缺少可核对的 NAL 到 AU 关联')
        nals = by_au[au]
        messages = timing_payloads(nals, 6)
        starts_period = 0 in messages
        if 1 not in messages or (not i and not starts_period):
            raise ValueError('需要首帧 buffering_period 和每帧 pic_timing')
        if starts_period:
            period = BitReader(messages[0])
            if period.ue() != entry.sps_ref[0]:
                raise ValueError('缓冲期引用的 SPS 与当前 AU 不一致')
            initial = Fraction(period.u(initial_width), 90000)
            offset = Fraction(period.u(initial_width), 90000)
        picture = BitReader(messages[1])
        delay = picture.u(delay_width)
        picture.u(output_width)
        # A new period's first AU still signals its delay from the previous
        # period. Only its successors use the new nominal removal anchor.
        if not i:
            nominal = initial
        else:
            elapsed += (delay - previous_delay) % modulus
            nominal = anchor + elapsed * tick
            if nominal <= previous_nominal:
                raise ValueError('HRD 名义移除时间没有递增')
        previous_delay = delay
        previous_nominal = nominal
        if starts_period:
            anchor, elapsed, previous_delay = nominal, 0, 0
        size = sum(nal.length_bytes * 8 for nal in nals)
        if not size:
            raise ValueError('AU 的 NAL 大小不可用')
        earliest = nominal - initial - (0 if starts_period else offset)
        start = max(previous_end, earliest) if i and not cbr else previous_end
        end = start + Fraction(size, rate)
        removal = nominal
        if low_delay and end > nominal:
            removal += tick * ceil((end - nominal) / tick)
        if timing and removal < timing[-1][3]:
            raise ValueError('实际移除时间逆序，无法按解码序计算 CPB')
        timing.append((entry.decode_order, start, end, removal, size))
        previous_end = end

    return rate, capacity, occupancy_rows(timing, rate, capacity, cancel=cancel)
