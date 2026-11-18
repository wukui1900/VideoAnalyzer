"""HEVC AU-level NAL HRD for one temporal sublayer and one schedule."""
from collections import defaultdict
from fractions import Fraction
from math import ceil

from video_analyzer.syntax.bitreader import BitReader
from video_analyzer.syntax.cpb import occupancy_rows, timing_payloads


def analyze_cpb(index, *, cancel):
    parsed = index.parse_result
    entries = index.entries
    if index.is_light or parsed is None or not entries or entries[0].sps_ref is None:
        raise ValueError('HEVC 缓冲分析需要完整索引和 SPS')
    key = entries[0].sps_ref
    sps = parsed.store.sps_versions[key]
    hrd = sps.root.find('hrd_parameters')
    if (sps.sps_max_sub_layers != 1 or hrd is None or
            hrd.get_int('nal_hrd_parameters_present_flag') != 1 or
            hrd.get_int('sub_pic_hrd_params_present_flag') or
            hrd.get_int('cpb_cnt_minus1[0]') not in (0, None)):
        raise ValueError('HEVC 缓冲分析需要单时序子层、单调度项及 AU 级 NAL HRD')
    schedule = hrd.find('nal_sub_layer_hrd_parameters[0]')

    def required(node, name):
        value = node.get_int(name) if node else None
        if value is None:
            raise ValueError(f'缺少 HEVC HRD 字段 {name}')
        return value

    rate = (required(schedule, 'bit_rate_value_minus1[0]')+1) << (6+required(hrd, 'bit_rate_scale'))
    capacity = (required(schedule, 'cpb_size_value_minus1[0]')+1) << (4+required(hrd, 'cpb_size_scale'))
    tick = Fraction(required(sps.root, 'vui_num_units_in_tick'), required(sps.root, 'vui_time_scale'))
    delay_width = required(hrd, 'au_cpb_removal_delay_length_minus1')+1
    initial_width = required(hrd, 'initial_cpb_removal_delay_length_minus1')+1
    output_width = required(hrd, 'dpb_output_delay_length_minus1')+1
    cbr = required(schedule, 'cbr_flag[0]') == 1
    low_delay = hrd.get_int('low_delay_hrd_flag[0]') == 1
    field_info = sps.root.get_int('frame_field_info_present_flag') == 1
    if tick <= 0:
        raise ValueError('HEVC HRD 时钟无效')
    by_au = defaultdict(list)
    by_nal = {}
    for i, nal in enumerate(parsed.nals):
        if i % 1024 == 0:
            cancel.raise_if_cancelled()
        by_au[nal.au_index].append(nal)
        by_nal[nal.index] = nal.au_index

    timing = []
    previous_end = Fraction(0)
    for i, entry in enumerate(entries):
        cancel.raise_if_cancelled()
        if entry.sps_ref != key or not entry.nal_indices:
            raise ValueError('HEVC AU 未关联到同一 SPS HRD 调度')
        au = by_nal.get(entry.nal_indices[0])
        if au is None or au < 0 or any(by_nal.get(n) != au for n in entry.nal_indices):
            raise ValueError('HEVC NAL 到 AU 的关联不完整')
        nals = by_au[au]
        payloads = timing_payloads(nals, 39)
        starts_period = 0 in payloads
        if 1 not in payloads or (i == 0 and not starts_period):
            raise ValueError('HEVC 需要首帧缓冲期 SEI 和逐帧图像时序 SEI')
        if starts_period:
            bp = BitReader(payloads[0])
            if bp.ue() != key[0]:
                raise ValueError('HEVC 缓冲期引用的 SPS 不一致')
            if bp.u(1) or bp.u(1):
                raise ValueError('HEVC 替代 IRAP 参数或 HRD 拼接尚未支持')
            bp.u(delay_width)
            initial = Fraction(bp.u(initial_width), 90000)
            offset = Fraction(bp.u(initial_width), 90000)
        pt = BitReader(payloads[1])
        if field_info:
            pt.u(7)
        delay = pt.u(delay_width)+1
        pt.u(output_width)
        nominal = initial if i == 0 else anchor + tick*delay
        if starts_period:
            anchor = nominal
        if i and nominal <= previous_nominal:
            raise ValueError('HEVC 名义移除时序逆序')
        previous_nominal = nominal
        earliest = nominal-initial-(0 if starts_period else offset)
        start = max(previous_end, earliest) if i and not cbr else previous_end
        size = sum(n.length_bytes*8 for n in nals)
        end = start + Fraction(size, rate)
        removal = nominal
        if low_delay and end > nominal:
            removal += tick*ceil((end-nominal)/tick)
        if not size or (timing and removal < timing[-1][3]):
            raise ValueError('HEVC AU 大小缺失或实际移除时序逆序')
        timing.append((entry.decode_order, start, end, removal, size))
        previous_end = end
    return rate, capacity, occupancy_rows(timing, rate, capacity, cancel=cancel)
