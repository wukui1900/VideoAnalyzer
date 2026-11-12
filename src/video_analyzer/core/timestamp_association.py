"""Conservative packet/AU/picture timing: full progressive H.264 and bounded single-layer HEVC.

Never match by frame count, POC, PTS ordering, or container/ES offset equality.
The hash is computed from the same mapped bytes used by the parser.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256

from video_analyzer.models.enums import ParseState
from video_analyzer.models.frame import FrameTimestampAssociation


@dataclass(frozen=True, slots=True)
class FrameTime:
    pts: int | None = None
    dts: int | None = None
    timestamp_status: str = 'unverified'
    timestamp_reason_zh: str = ''
    timestamp_association: FrameTimestampAssociation | None = None

    def fields(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


@dataclass
class FrameTimes:
    default: FrameTime
    by_au: dict[int, FrameTime] = field(default_factory=dict)

    def for_au(self, au):
        return self.by_au.get(au, self.default)


def resolve_frame_times(es, data, parsed, *, light, cancel=None):
    ts, lineage = es.timestamps, es.extraction_lineage

    def unknown(reason):
        return FrameTime(timestamp_status='unverified' if ts.availability.ok else 'unavailable',
                         timestamp_reason_zh=reason)

    result = FrameTimes(unknown(ts.frame_reason_zh))
    if es.codec not in ('h264', 'hevc'):
        result.default = unknown('该编码尚未验证包/AU/图像时间关联')
        return result
    if light:
        result.default = unknown('轻量索引未解析完整图像标识；需完整索引核验帧时间')
        return result
    if lineage.status != 'recorded' or ts.records is None:
        return result
    if (lineage.provider != 'pyav' or ts.provider != 'pyav' or
            ts.record_unit != 'container_packet' or lineage.transform != {'h264': 'h264_mp4toannexb', 'hevc': 'hevc_mp4toannexb'}[es.codec] or
            lineage.stream_index != es.origin_track or ts.stream_index != es.origin_track or
            es.origin_track is None):
        result.default = unknown('抽取证据的提供者、变换或轨道不一致')
        return result
    if len(data) != es.size_bytes or len(data) != lineage.es_size_bytes:
        result.default = unknown('ES 大小与抽取证据不一致')
        return result
    # Recheck structure even for model_copy()/constructed instances. No record
    # from a previous provider or a partially recorded transform may slip in.
    position = 0
    payloads = (r.ordinal for r in ts.records if r.size_bytes is not None and r.size_bytes > 0)
    for i, span in enumerate(lineage.spans):
        if cancel is not None and i % 256 == 0:
            cancel.raise_if_cancelled()
        if (span.es_offset != position or span.size_bytes <= 0 or
                span.packet_ordinal != next(payloads, None) or
                not 0 <= span.packet_ordinal < len(ts.records) or
                ts.records[span.packet_ordinal].ordinal != span.packet_ordinal or
                ts.records[span.packet_ordinal].kind != 'packet'):
            result.default = unknown('包/ES 范围缺失、重叠或原始记录不一致')
            return result
        position += span.size_bytes
    if position != len(data) or next(payloads, None) is not None:
        result.default = unknown('包/ES 范围未覆盖全部载荷和输出')
        return result
    digest = sha256()
    for start in range(0, len(data), 1024*1024):
        if cancel is not None:
            cancel.raise_if_cancelled()
        digest.update(data[start:start+1024*1024])
    if cancel is not None:
        cancel.raise_if_cancelled()
    if digest.hexdigest() != lineage.es_sha256:
        result.default = unknown('ES 内容摘要与抽取快照不一致；拒绝发布帧时间')
        return result
    if ts.time_base is None or ts.time_base <= 0:
        result.default = unknown('原始时间基未知，不能发布确定帧时间')
        return result

    if es.codec == 'hevc' and any(n.nuh_layer_id != 0 for n in parsed.raw_nals):
        result.default = unknown('HEVC 多层图像的时间关联尚未验证')
        return result
    allowed_nals = ({1, 5, 6, 7, 8, 9, 10, 11, 12} if es.codec == 'h264' else
                    set(range(10)) | set(range(16, 22)) | set(range(32, 41)))

    # Associate every NAL (including AU prefixes) by byte containment. Including
    # all NALs prevents silently selecting one timestamp from a split AU.
    au_packets, packet_aus, bad = {}, {}, set()
    raw_by_au = {}
    p = 0
    for i, nal in enumerate(parsed.raw_nals):
        if cancel is not None and i % 256 == 0:
            cancel.raise_if_cancelled()
        au = nal.au_index
        raw_by_au.setdefault(au, []).append(nal)
        start, end = nal.start_code_offset, nal.payload_offset + nal.payload_length
        while p < len(lineage.spans) and lineage.spans[p].es_offset + lineage.spans[p].size_bytes <= start:
            p += 1
        q = p
        touched = []
        while q < len(lineage.spans) and lineage.spans[q].es_offset < end:
            span = lineage.spans[q]
            touched.append(span.packet_ordinal)
            packet_aus.setdefault(span.packet_ordinal, set()).add(au)
            q += 1
        au_packets.setdefault(au, set()).update(touched)
        if (len(touched) != 1 or p >= len(lineage.spans) or
                start < lineage.spans[p].es_offset or end > lineage.spans[p].es_offset + lineage.spans[p].size_bytes or
                nal.truncated or nal.forbidden_zero_bit or nal.nal_type not in allowed_nals or (es.codec == 'hevc' and not 0 <= nal.temporal_id <= 6)):
            bad.add(au)

    if es.codec == 'hevc':
        return _resolve_hevc_times(es, parsed, result, unknown, raw_by_au,
                                   au_packets, packet_aus, bad, cancel)

    slices_by_au = parsed.slices_by_au()
    nals_by_index = {n.index: n for n in parsed.nals}
    identities = {}
    spans_by_packet = {s.packet_ordinal: s for s in lineage.spans}
    for i, (au, slices) in enumerate(sorted(slices_by_au.items())):
        if cancel is not None and i % 32 == 0:
            cancel.raise_if_cancelled()
        reason = ''
        identity = None
        first_mb = []
        for s in slices:
            sps = parsed.store.sps_versions.get(s.sps_key)
            pps = parsed.store.pps_versions.get(s.pps_key)
            h = s.header
            nal = nals_by_index.get(s.nal_index)
            if (sps is None or pps is None or nal is None or nal.parse_state != ParseState.PARSED):
                reason = 'slice 或参数集头部未完整解析'
                break
            if (not 0 <= h.slice_type_raw <= 9 or
                    (s.nal_type == 5 and (h.slice_type_raw % 5 not in (2, 4) or h.frame_num != 0 or
                     h.idr_pic_id is None or not 0 <= h.idr_pic_id <= 65535 or nal.nal_ref_idc == 0))):
                reason = 'slice 类型或 IDR 图像头部字段无效'
                break
            if (sps.profile_idc not in (66, 77, 100, 110, 122, 244, 44) or
                    sps.frame_mbs_only_flag != 1 or sps.separate_colour_plane_flag or h.field_pic_flag or
                    pps.num_slice_groups != 1 or pps.redundant_pic_cnt_present_flag):
                reason = '当前仅验证普通渐进图像；场、分组、冗余或扩展结构保持未知'
                break
            key = (s.sps_key, s.pps_key, h.frame_num, h.field_pic_flag, h.bottom_field_flag,
                   nal.nal_ref_idc == 0, h.pic_order_cnt_lsb, h.delta_pic_order_cnt_bottom,
                   h.delta_pic_order_cnt, s.nal_type == 5, h.idr_pic_id)
            if identity is not None and identity != key:
                reason = '同一访问单元的 slice 图像标识不一致'
            identity = key
            first_mb.append(h.first_mb_in_slice)
            if not 0 <= h.first_mb_in_slice < sps.mb_count:
                reason = 'slice 起始宏块超出图像范围'
        identities[au] = identity
        raw = raw_by_au.get(au, ())
        vcl = [n for n in raw if n.is_vcl]
        if ({n.index for n in vcl} != {s.nal_index for s in slices} or
                any(nals_by_index.get(n.index) is None or nals_by_index[n.index].parse_state != ParseState.PARSED
                    for n in raw if n.nal_type in (7, 8))):
            reason = 'VCL 或参数集头部存在缺失/失败，不能确认完整图像'
        if not first_mb or first_mb[0] != 0 or first_mb != sorted(set(first_mb)):
            reason = reason or 'slice 起点缺失、重复或乱序，不能确认图像边界'
        packets = au_packets.get(au, set())
        if au in bad or len(packets) != 1:
            reason = reason or '访问单元跨越多个包或包含不支持的 NAL 边界'
        elif len(packet_aus[next(iter(packets))]) != 1:
            reason = reason or '一个原始包包含多个访问单元，时间归属不唯一'
        if reason:
            result.by_au[au] = unknown(reason)
            continue
        ordinal = next(iter(packets))
        row, span = ts.records[ordinal], spans_by_packet[ordinal]
        association = FrameTimestampAssociation(stream_index=es.origin_track, packet_ordinal=ordinal,
            time_base=str(ts.time_base), es_sha256=lineage.es_sha256, es_size_bytes=len(data),
            packet_es_offset=span.es_offset, packet_es_size_bytes=span.size_bytes, au_index=au,
            nal_indices=tuple(s.nal_index for s in slices), sps_ref=slices[0].sps_key, pps_ref=slices[0].pps_key)
        known = row.pts is not None or row.dts is not None
        result.by_au[au] = FrameTime(row.pts, row.dts, 'verified' if known else 'unavailable',
            '已核对 ES 摘要、包/AU 边界和渐进编码图像标识；时间为原始 ticks，不代表解码输出序号' if known else
            '包/AU/图像关联已核对，但原始包没有 PTS/DTS', association)

    # The simplified AU splitter may split repeated first_mb==0 slices of one
    # picture into adjacent AUs. Full picture identity must independently change.
    previous_au, previous_identity = None, None
    for i, (au, identity) in enumerate(sorted(identities.items())):
        if cancel is not None and i % 256 == 0:
            cancel.raise_if_cancelled()
        if identity is not None and identity == previous_identity:
            for duplicate in (previous_au, au):
                result.by_au[duplicate] = unknown('相邻访问单元图像标识重复；不能确认独立图像')
        previous_au, previous_identity = au, identity
    return result


def _hevc_parameter_scope(sps, pps, vps):
    """No inference from absent progressive flags or unparsed extensions."""
    if (sps.general_profile_idc not in (1, 2, 3) or vps.general_profile_idc not in (1, 2, 3) or
            sps.chroma_format_idc != 1 or sps.separate_colour_plane_flag or
            sps.bit_depth_luma not in (8, 10) or sps.bit_depth_chroma not in (8, 10) or
            not 4 <= sps.log2_max_pic_order_cnt_lsb <= 16 or
            sps.width <= 0 or sps.height <= 0 or sps.ctb_size not in (16, 32, 64)):
        return False
    for root in (sps.root, vps.root):
        if (root.get_int('general_profile_space') != 0 or
                root.get_int('general_progressive_source_flag') != 1 or
                root.get_int('general_interlaced_source_flag') != 0 or
                root.get_int('general_frame_only_constraint_flag') != 1):
            return False
    return (vps.vps_max_layers == 1 and vps.root.get_int('vps_max_layer_id') == 0 and
            vps.root.get_int('vps_num_layer_sets_minus1') == 0 and vps.root.get_int('vps_extension_flag') == 0 and
            1 <= sps.sps_max_sub_layers <= vps.vps_max_sub_layers <= 7 and
            sps.root.get_int('sps_extension_present_flag') == 0 and
            pps.root.get_int('pps_extension_present_flag') == 0 and
            sps.root.get_int('field_seq_flag') in (None, 0) and
            sps.root.get_int('frame_field_info_present_flag') in (None, 0) and
            not pps.dependent_slice_segments_enabled_flag and not pps.tiles_enabled_flag and
            not pps.slice_segment_header_extension_present_flag and pps.num_extra_slice_header_bits == 0)


def _resolve_hevc_times(es, parsed, result, unknown, raw_by_au, au_packets, packet_aus, bad, cancel):
    ts, lineage = es.timestamps, es.extraction_lineage
    nals = {n.index: n for n in parsed.nals}
    raw_nals = {n.index: n for n in parsed.raw_nals}
    spans = {s.packet_ordinal: s for s in lineage.spans}
    # VPS activation is not captured by ParsedSlice. Admit only a unique,
    # completely parsed version per ID, already seen before the picture.
    vps_keys = {}
    for key in parsed.store.vps_versions:
        vps_keys.setdefault(key[0], []).append(key)
    identities = {}
    for i, (au, slices) in enumerate(sorted(parsed.slices_by_au().items())):
        if cancel is not None and i % 32 == 0:
            cancel.raise_if_cancelled()
        reason = ''
        identity = None
        addresses, first_flags = [], []
        vps_ref = None
        for s in slices:
            h = s.header
            sps, pps = parsed.store.sps_versions.get(s.sps_key), parsed.store.pps_versions.get(s.pps_key)
            nal, raw = nals.get(s.nal_index), raw_nals.get(s.nal_index)
            if sps is None or pps is None or nal is None or raw is None or nal.parse_state != ParseState.PARSED:
                reason = 'HEVC slice 或参数集头部未完整解析'
                break
            keys = vps_keys.get(sps.sps_video_parameter_set_id, ())
            if len(keys) != 1:
                reason = 'HEVC VPS 缺失或重定义，当前无法确认激活版本'
                break
            candidate = keys[0]
            vps = parsed.store.vps_versions[candidate]
            vps_index = parsed.store.vps_nal_index.get(candidate)
            bindings = ((vps_index, 32), (parsed.store.sps_nal_index.get(s.sps_key), 33),
                        (parsed.store.pps_nal_index.get(s.pps_key), 34))
            if (any(index is None or index >= s.nal_index or index not in nals or
                    nals[index].nal_type != kind or nals[index].parse_state != ParseState.PARSED
                    for index, kind in bindings) or
                    vps.vps_video_parameter_set_id != candidate[0] or
                    sps.sps_seq_parameter_set_id != s.sps_key[0] or
                    pps.pps_pic_parameter_set_id != s.pps_key[0] or pps.pps_seq_parameter_set_id != s.sps_key[0] or
                    not _hevc_parameter_scope(sps, pps, vps)):
                reason = '当前仅验证已解析 VPS 的单层渐进 Main/Main10 图像；依赖 slice、Tile、场或扩展结构未知'
                break
            if (h.dependent_slice_segment_flag or s.nal_type != raw.nal_type or h.slice_type_raw not in (0, 1, 2) or
                    h.slice_pic_parameter_set_id != s.pps_key[0] or
                    not 0 <= raw.temporal_id < sps.sps_max_sub_layers or
                    (s.nal_type in range(16, 22) and (h.slice_type_raw != 2 or raw.temporal_id != 0)) or
                    (s.nal_type in (19, 20) and h.slice_pic_order_cnt_lsb is not None) or
                    (s.nal_type not in (19, 20) and (h.slice_pic_order_cnt_lsb is None or
                     not 0 <= h.slice_pic_order_cnt_lsb < 1 << sps.log2_max_pic_order_cnt_lsb))):
                reason = 'HEVC slice 类型、时间层或图像头字段无效'
                break
            output_flag = h.root.get_int('pic_output_flag') if pps.output_flag_present_flag else 1
            prior_flag = h.root.get_int('no_output_of_prior_pics_flag') if s.nal_type in range(16, 22) else None
            if output_flag not in (0, 1) or (s.nal_type in range(16, 22) and prior_flag not in (0, 1)):
                reason = 'HEVC 图像输出标志未完整解析'
                break
            key = (s.sps_key, s.pps_key, candidate, raw.nuh_layer_id, raw.temporal_id,
                   s.nal_type, h.slice_pic_order_cnt_lsb, output_flag, prior_flag)
            if identity is not None and identity != key:
                reason = 'HEVC 同一 AU 的独立 slice 图像标识不一致'
            identity, vps_ref = key, candidate
            addresses.append(h.slice_segment_address)
            first_flags.append(h.first_slice_segment_in_pic_flag)
            if not 0 <= h.slice_segment_address < sps.ctb_width * sps.ctb_height:
                reason = 'HEVC slice 地址超出图像范围'
        identities[au] = identity
        raw = raw_by_au.get(au, ())
        if ({n.index for n in raw if n.is_vcl} != {s.nal_index for s in slices} or
                any(n.index not in nals or nals[n.index].parse_state != ParseState.PARSED
                    for n in raw if n.nal_type in (32, 33, 34))):
            reason = 'HEVC VCL 或参数集头部存在缺失/失败'
        if (not addresses or addresses[0] != 0 or addresses != sorted(set(addresses)) or
                first_flags != [1] + [0] * (len(first_flags)-1)):
            reason = reason or 'HEVC first_slice 标志或独立 slice 地址缺失、重复或乱序'
        packets = au_packets.get(au, set())
        if au in bad or len(packets) != 1:
            reason = reason or 'HEVC 访问单元跨越多个包或含不支持的 NAL 边界'
        elif len(packet_aus[next(iter(packets))]) != 1:
            reason = reason or 'HEVC 一个原始包包含多个访问单元，时间归属不唯一'
        if reason:
            result.by_au[au] = unknown(reason)
            continue
        ordinal = next(iter(packets))
        row, span = ts.records[ordinal], spans[ordinal]
        association = FrameTimestampAssociation(
            verification_contract='hevc-full-single-layer-progressive-v1', vps_ref=vps_ref,
            stream_index=es.origin_track, packet_ordinal=ordinal, time_base=str(ts.time_base),
            es_sha256=lineage.es_sha256, es_size_bytes=lineage.es_size_bytes,
            packet_es_offset=span.es_offset, packet_es_size_bytes=span.size_bytes, au_index=au,
            nal_indices=tuple(s.nal_index for s in slices), sps_ref=slices[0].sps_key, pps_ref=slices[0].pps_key)
        known = row.pts is not None or row.dts is not None
        result.by_au[au] = FrameTime(row.pts, row.dts, 'verified' if known else 'unavailable',
            '已核对 ES 摘要、包/AU、VPS 和单层渐进 HEVC 图像标识；原始 ticks 不代表解码输出序号' if known else
            'HEVC 编码图像关联已核对，但原始包没有 PTS/DTS', association)
    previous_au, previous_identity = None, None
    for i, (au, identity) in enumerate(sorted(identities.items())):
        if cancel is not None and i % 256 == 0:
            cancel.raise_if_cancelled()
        # Repeated IDRs legally have the same inferred POC. For other pictures,
        # do not attempt to disambiguate duplicates using an LSB or PTS alone.
        if identity is not None and identity[5] not in (19, 20) and identity == previous_identity:
            for duplicate in (previous_au, au):
                result.by_au[duplicate] = unknown('HEVC 相邻非 IDR 图像标识重复；时间归属保持未知')
        previous_au, previous_identity = au, identity
    return result
