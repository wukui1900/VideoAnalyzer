"""AV1 Annex E smoothing buffer for a single signaled operating point."""
from fractions import Fraction
from itertools import chain
from math import ceil

from video_analyzer.adapters.ffmpeg.av1_references import matched_frame_headers, refresh_mask
from video_analyzer.syntax.cpb import occupancy_rows

# AV1 Annex A.3 MainMbps and HighMbps by seq_level_idx.
_LEVEL_MBPS = {
    0: (Fraction(3, 2), 0), 1: (3, 0), 4: (6, 0), 5: (10, 0),
    8: (12, 30), 9: (20, 50), 12: (30, 100), 13: (40, 160),
    14: (60, 240), 15: (60, 240), 16: (60, 240), 17: (100, 480),
    18: (160, 800), 19: (160, 800),
}


_DECODE_RATE = {
    0: 5529600, 1: 10454400, 4: 24969600, 5: 39938400,
    8: 77856768, 9: 155713536, 12: 273715200, 13: 547430400,
    14: 1094860800, 15: 1176502272, 16: 1176502272,
    17: 2189721600, 18: 4379443200, 19: 4706009088,
}


def _rate(sequence):
    root = sequence.root
    if sequence.operating_points_cnt != 1 or root.get_int('operating_point_idc[0]') != 0:
        raise ValueError('AV1 平滑缓冲目前需要单 operating point 且不筛除图层')
    level = root.get_int('seq_level_idx[0]')
    rates = _LEVEL_MBPS.get(level)
    tier = root.get_int('seq_tier[0]') or 0
    if not rates or tier not in (0, 1) or not rates[tier]:
        raise ValueError('AV1 level/tier 不提供可确认的缓冲容量')
    return int(rates[tier] * (sequence.seq_profile+1) * 1000000), level


def _resource_mode(records, sequence, *, cancel):
    root = sequence.root
    rate, level = _rate(sequence)
    units = root.get_int('num_units_in_display_tick')
    scale = root.get_int('time_scale')
    delay = root.get_int('initial_display_delay_minus_1[0]')
    ticks = root.get_int('num_ticks_per_picture_minus_1')
    if (root.get_int('equal_picture_interval') != 1 or not units or not scale or ticks is None
            or delay is None or sequence.frame_id_numbers_present_flag):
        raise ValueError('AV1 资源可用模式需要固定显示间隔、显式初始显示延迟及无 frame_id 失效规则')
    display_tick = Fraction(units * (ticks+1), scale)
    initial = Fraction(70000, 90000)
    time = initial
    first_presentation = None
    slots = [None]*8
    player = {}
    types = {}
    hints = {}
    shown = 0
    pending_bits = 0
    previous_end = Fraction(0)
    timing = []
    for entry, frame, active_sequence, header in records:
        cancel.raise_if_cancelled()
        if (active_sequence is not sequence and
                active_sequence.root.leaf_rbsp_triples() != sequence.root.leaf_rbsp_triples()):
            raise ValueError('AV1 资源模型参数切换尚未支持')
        if not timing and not (frame.is_key and frame.show_frame):
            raise ValueError('AV1 资源模型需要显示关键帧起点')
        pending_bits += entry.size_bytes*8
        if frame.show_existing_frame:
            picture = slots[frame.frame_to_show_map_idx]
            if picture is None:
                raise ValueError('AV1 重显槽位不可确认')
            if types[picture] == 0:
                slots = [picture]*8
        else:
            refs = {slot for slot in slots if slot is not None}
            if first_presentation is not None:
                player = {p: j for p, j in player.items() if first_presentation + display_tick*j > time}
            removal = time
            if len(refs | player.keys()) >= 10:
                releasable = [j for p, j in player.items() if p not in refs]
                if first_presentation is None or not releasable:
                    raise ValueError('AV1 解码资源模型无可用帧缓冲')
                removal = max(time, first_presentation + display_tick*min(releasable))
                player = {p: j for p, j in player.items() if first_presentation + display_tick*j > removal}
            width, height = active_sequence.max_frame_width, active_sequence.max_frame_height
            if frame.frame_type_raw in (0, 2) and header.get('frame_size_override_flag'):
                width = header.get('frame_width_minus_1', -1)+1
                height = header.get('frame_height_minus_1', -1)+1
            if width <= 0 or height <= 0 or pending_bits <= 0:
                raise ValueError('AV1 解码资源模型缺少帧尺寸或 DFG 大小')
            time = removal + Fraction(width*height, _DECODE_RATE[level])
            for slot, prior in enumerate(slots):
                hint = header.get(f'ref_order_hint[{slot}]')
                if prior is not None and hint is not None and hints[prior] != hint:
                    slots[slot] = None
            picture = entry.decode_order
            types[picture] = frame.frame_type_raw
            hints[picture] = header.get('order_hint')
            mask = refresh_mask(frame, header)
            slots = [picture if mask & (1 << slot) else prior for slot, prior in enumerate(slots)]
            live = {slot for slot in slots if slot is not None}
            types = {p: t for p, t in types.items() if p in live}
            hints = {p: h for p, h in hints.items() if p in live}
            if first_presentation is None and len(live | player.keys()) >= delay+1:
                first_presentation = time
            # In resource availability mode Annex E fixes encoder + decoder delays at 1 second.
            start = max(previous_end, removal-1) if timing else Fraction(0)
            end = start + Fraction(pending_bits, rate)
            timing.append((entry.decode_order, start, end, removal, pending_bits))
            previous_end, pending_bits = end, 0
        if frame.show_existing_frame or frame.show_frame:
            player[picture] = shown
            shown += 1
    return rate, rate, occupancy_rows(timing, rate, rate, cancel=cancel)


def analyze_cpb(session, *, cancel):
    if session.index is None or not session.index.entries:
        raise ValueError('AV1 缓冲分析需要完整索引')
    iterator = matched_frame_headers(session, len(session.index.entries)-1, cancel=cancel)
    first = next(iterator, None)
    if first is None:
        raise ValueError('AV1 没有可分析的源帧头')
    records = chain((first,), iterator)
    sequence = first[2]
    if sequence.root.get_int('decoder_model_info_present_flag') == 0:
        return _resource_mode(records, sequence, cancel=cancel)
    params = None
    previous_end = Fraction(0)
    pending_bits = 0
    timing = []
    for entry, frame, sequence, header in records:
        root = sequence.root
        if params is None:
            if root.get_int('decoder_model_present_for_this_op[0]') != 1:
                raise ValueError('AV1 平滑缓冲需要显式解码调度信令')
            rate, _ = _rate(sequence)
            decoder_delay = root.get_int('decoder_buffer_delay')
            encoder_delay = root.get_int('encoder_buffer_delay')
            units = root.get_int('num_units_in_decoding_tick')
            scale = root.get_int('time_scale')
            low_delay = root.get_int('low_delay_mode_flag') == 1
            if decoder_delay is None or encoder_delay is None or not units or not scale:
                raise ValueError('AV1 level/tier 或解码调度参数不完整')
            tick = Fraction(units, scale)
            initial = Fraction(decoder_delay, 90000)
            delay_window = Fraction(decoder_delay+encoder_delay, 90000)
            params = sequence
        if sequence.root != params.root and sequence.root.leaf_rbsp_triples() != params.root.leaf_rbsp_triples():
            raise ValueError('AV1 解码模型参数切换尚未支持')
        pending_bits += entry.size_bytes*8
        if frame.show_existing_frame:
            continue
        delay = header.get('buffer_removal_time[0]')
        if delay is None or pending_bits <= 0:
            raise ValueError('AV1 DFG 缺少 buffer_removal_time 或字节量')
        if not timing and not (frame.is_key and frame.show_frame):
            raise ValueError('AV1 解码调度需要显示关键帧起点')
        nominal = anchor + delay*tick if timing else initial
        if timing and nominal <= previous_nominal:
            raise ValueError('AV1 调度移除时间逆序或发生未解析的回绕')
        previous_nominal = nominal
        if frame.is_key and frame.show_frame:
            anchor = nominal
        start = max(previous_end, nominal-delay_window) if timing else Fraction(0)
        end = start + Fraction(pending_bits, rate)
        removal = ceil(end/tick)*tick if low_delay and end > nominal else nominal
        if timing and removal < timing[-1][3]:
            raise ValueError('AV1 实际移除时间逆序')
        timing.append((entry.decode_order, start, end, removal, pending_bits))
        previous_end, pending_bits = end, 0
    if not timing:
        raise ValueError('AV1 没有可分析的可解码帧组')
    return rate, rate, occupancy_rows(timing, rate, rate, cancel=cancel)
