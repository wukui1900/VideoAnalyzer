"""Replay AV1 reference slots using FFmpeg CBS frame-header evidence."""
from dataclasses import dataclass
import re
from tempfile import TemporaryFile

from video_analyzer.adapters.ffmpeg.runner import run


@dataclass(frozen=True)
class SlotPicture:
    decode_order: int
    order_hint: int | None

_LINE = re.compile(r'^\[trace_headers @ [^\]]+\]\s*(.*)$')
_FIELD = re.compile(r'^\d+\s+(\w+(?:\[\d+\])?)\s+[01]+\s+=\s+(-?\d+)$')
_NAMES = {'obu_type', 'obu_size', 'show_existing_frame', 'frame_to_show_map_idx',
          'frame_type', 'show_frame', 'refresh_frame_flags', 'order_hint',
          'frame_size_override_flag', 'frame_width_minus_1', 'frame_height_minus_1',
          'frame_refs_short_signaling', 'frame_id_numbers_present_flag'}


def _headers(trace):
    obu = {}
    frame = None
    for line in trace:
        match = _LINE.match(line)
        if match is None:
            continue
        text = match[1].rstrip()
        if text == 'OBU header':
            if frame is not None and obu.get('obu_type') in (3, 6):
                yield obu, frame
            obu, frame = {}, None
        elif text == 'Frame Header':
            frame = {}
        elif match := _FIELD.fullmatch(text):
            name = match[1]
            if name in _NAMES or name.startswith(('ref_frame_idx[', 'ref_order_hint[', 'buffer_removal_time[')):
                (obu if frame is None else frame)[name] = int(match[2])
    if frame is not None and obu.get('obu_type') in (3, 6):
        yield obu, frame


def matched_frame_headers(session, target, *, cancel):
    index = session.index
    parsed = index.parse_result
    if parsed is None or not 0 <= target < len(index.entries):
        raise ValueError('AV1 参考槽位需要完整帧索引')
    frame_by_nal = {frame.obu_index: frame for frame in parsed.frames}
    raw = {obu.index: obu for obu in parsed.raw_obus}
    if any(o.truncated or o.spatial_id for o in raw.values()):
        raise ValueError('AV1 参考槽位暂需完整的单空间层 OBU 输入')
    ffmpeg = session.config.tools.ffmpeg or 'ffmpeg'
    argv = [ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'info', '-f', 'obu', '-i',
            str(session.es.data_path), '-map', '0:v:0', '-c', 'copy', '-bsf:v',
            'trace_headers', '-frames:v', str(target+1), '-f', 'null', '-']
    with TemporaryFile(mode='w+t', encoding='utf-8', errors='replace') as trace:
        result = run(argv, cancel=cancel, check=False, stderr_target=trace)
        if result.returncode:
            raise ValueError('FFmpeg 无法完成 AV1 帧头跟踪，请检查 trace_headers 支持和源 OBU')
        trace.seek(0)
        records = _headers(trace)
        for entry in index.entries[:target+1]:
            cancel.raise_if_cancelled()
            identity = entry.nal_indices[0] if len(entry.nal_indices) == 1 else None
            frame, obu = frame_by_nal.get(identity), raw.get(identity)
            recorded = next(records, None)
            if recorded is None or frame is None or obu is None:
                raise ValueError('AV1 跟踪与 OBU 索引缺少一对一关联')
            traced, header = recorded
            existing = bool(header.get('show_existing_frame'))
            if (traced.get('obu_type') != obu.obu_type or traced.get('obu_size') != obu.payload_size
                    or existing != frame.show_existing_frame
                    or (existing and header.get('frame_to_show_map_idx') != frame.frame_to_show_map_idx)
                    or (not existing and (header.get('frame_type', 0) != frame.frame_type_raw
                                          or header.get('show_frame', 1) != frame.show_frame))):
                raise ValueError('AV1 FFmpeg 跟踪与源 OBU 的帧身份不一致')
            sequence = parsed.sequence_headers[frame.sequence_header_index]
            yield entry, frame, sequence, header


def refresh_mask(frame, header):
    mask = 255 if (frame.is_key and frame.show_frame) or frame.frame_type_raw == 3 else header.get('refresh_frame_flags')
    if mask is None or not 0 <= mask <= 255:
        raise ValueError('AV1 槽位刷新掩码不可确认')
    return mask


def reference_inventory(session, target, *, cancel):
    slots = [None]*8
    last_sequence = None
    refs = []
    for entry, frame, sequence, header in matched_frame_headers(session, target, cancel=cancel):
        existing = frame.show_existing_frame
        if sequence.frame_id_numbers_present_flag:
            raise ValueError('AV1 frame_id 参考失效规则尚未接入')
        if frame.sequence_header_index != last_sequence and not (frame.is_key and frame.show_frame):
            raise ValueError('AV1 槽位域缺少显示关键帧起点')
        last_sequence = frame.sequence_header_index
        refs = []
        n = entry.decode_order
        if existing:
            slot = frame.frame_to_show_map_idx
            saved = slots[slot]
            if saved is None:
                raise ValueError('AV1 显示了未确认的参考槽位')
            refs.append((saved[0], f'重显槽位 {slot}'))
            if saved[1] == 0:
                slots = [saved]*8
        else:
            for slot in range(8):
                hint = header.get(f'ref_order_hint[{slot}]')
                if hint is not None and slots[slot] is not None and slots[slot][0].order_hint != hint:
                    slots[slot] = None
            for ref, label in enumerate(('LAST', 'LAST2', 'LAST3', 'GOLDEN', 'BWDREF', 'ALTREF2', 'ALTREF')):
                slot = header.get(f'ref_frame_idx[{ref}]')
                if slot is not None and 0 <= slot < 8 and slots[slot] is not None:
                    refs.append((slots[slot][0], f'{label} → 槽位 {slot}'))
            refresh = refresh_mask(frame, header)
            picture = SlotPicture(n, header.get('order_hint'))
            for slot in range(8):
                if refresh & (1 << slot):
                    slots[slot] = picture, frame.frame_type_raw
    rows = [(saved[0], f'槽位 {slot}') for slot, saved in enumerate(slots) if saved is not None]
    return rows + refs
