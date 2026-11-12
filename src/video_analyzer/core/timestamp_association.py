"""Conservative packet/AU/picture timing: full progressive H.264 only.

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
    if es.codec != 'h264':
        result.default = unknown('该编码尚未验证包/AU/图像时间关联')
        return result
    if light:
        result.default = unknown('轻量索引未解析完整图像标识；需完整索引核验帧时间')
        return result
    if lineage.status != 'recorded' or ts.records is None:
        return result
    if (lineage.provider != 'pyav' or ts.provider != 'pyav' or
            ts.record_unit != 'container_packet' or lineage.transform != 'h264_mp4toannexb' or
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
                nal.truncated or nal.forbidden_zero_bit or nal.nal_type not in (1, 5, 6, 7, 8, 9, 10, 11, 12)):
            bad.add(au)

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
