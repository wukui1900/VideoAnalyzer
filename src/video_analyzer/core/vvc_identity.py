"""Bounded VVC picture identity: one layer, one embedded-PH slice per picture.

POC arithmetic follows VTM-23.14 VLCReader::parseSliceHeader and
DecLib::xUpdatePreviousTid0POC. This is not a complete DPB/output-order model.
"""
from dataclasses import dataclass

from video_analyzer.models.enums import ParseState
from video_analyzer.models.frame import VvcPictureIdentity


def access_point(nal_type):
    return 'idr' if nal_type in (7, 8) else 'cra' if nal_type == 9 else 'gdr' if nal_type == 10 else 'none'


@dataclass
class VvcPocState:
    previous_tid0: int | None = None

    def derive(self, header, bits, nal_type, temporal_id):
        if not 4 <= bits <= 16 or not 0 <= temporal_id <= 6:
            raise ValueError('POC 位宽或时间层无效')
        maximum = 1 << bits
        lsb = header.ph_pic_order_cnt_lsb
        if not 0 <= lsb < maximum:
            raise ValueError('POC LSB 超出已声明值域')
        explicit = header.ph_poc_msb_present_flag
        if explicit and (header.ph_poc_msb_cycle_val is None or header.ph_poc_msb_cycle_val < 0):
            raise ValueError('显式 POC MSB 缺失或无效')
        if nal_type in (7, 8):
            self.previous_tid0 = 0
            msb = header.ph_poc_msb_cycle_val * maximum if explicit else 0
        else:
            if self.previous_tid0 is None:
                if nal_type == 10 and lsb == 0 and header.ph_recovery_poc_cnt == 0:
                    self.previous_tid0 = 0
                else:
                    raise ValueError('缺少已核对的 IDR/GDR 零恢复起点，不能猜测 POC MSB')
            previous_lsb = self.previous_tid0 & (maximum-1)
            msb = self.previous_tid0 - previous_lsb
            if explicit:
                msb = header.ph_poc_msb_cycle_val * maximum
            elif lsb < previous_lsb and previous_lsb-lsb >= maximum//2:
                msb += maximum
            elif lsb > previous_lsb and lsb-previous_lsb > maximum//2:
                msb -= maximum
        poc = msb + lsb
        if temporal_id == 0 and nal_type not in (2, 3) and not header.ph_non_ref_pic_flag:
            self.previous_tid0 = poc
        return poc


def resolve_vvc_identities(parsed, *, light=False, cancel=None):
    by_au = parsed.slices_by_au()
    aus = sorted(au for au in by_au if au >= 0)
    raw = {n.index:n for n in parsed.raw_nals}
    nals = {n.index:n for n in parsed.nals}
    raw_vcl = [n for n in parsed.raw_nals if n.is_vcl]
    reason = ''
    if light:
        reason = '显式轻量索引未建立 VVC 完整图像身份'
    elif any(n.forbidden_zero_bit or n.truncated or not 0 <= n.temporal_id <= 6 for n in parsed.raw_nals):
        reason = 'VVC NAL 头部无效或截断，不能沿用旧参数集推导身份'
    elif any(n.nuh_layer_id != 0 for n in parsed.raw_nals):
        reason = 'VVC 多层身份尚未覆盖，不能用 layer 0 的 POC 排序'
    elif any(n.nal_type in (12,14,19) for n in parsed.raw_nals):
        reason = '未解析的 OPI/VPS/独立 PH 可能改变图像归属'
    elif raw_vcl and any(n.nal_type in (21,22) and n.index < raw_vcl[-1].index for n in parsed.raw_nals):
        reason = 'VVC 跨 EOS/EOB 序列的输出身份尚未覆盖'
    elif ({n.index for n in raw_vcl} != {s.nal_index for s in parsed.slices} or
          len(raw_vcl) != len(aus) or any(len(by_au[au]) != 1 for au in aus)):
        reason = 'VVC VCL 不完整或不是单 slice 图像，原生序号无法核对'
    identities = {}
    state = VvcPocState()
    domain = -1
    seen = set()
    geometry = None
    previous_bits = None
    last_access = None
    for number, au in enumerate(aus):
        if cancel is not None and number % 32 == 0:
            cancel.raise_if_cancelled()
        s = by_au[au][0]
        h, rn, nal = s.header, raw.get(s.nal_index), nals.get(s.nal_index)
        try:
            if reason:
                raise ValueError(reason)
            sps = parsed.store.sps_versions.get(s.sps_key)
            pps = parsed.store.pps_versions.get(s.pps_key)
            if (rn is None or nal is None or nal.parse_state != ParseState.PARSED or nal.issues or
                    rn.truncated or rn.forbidden_zero_bit or s.nal_type not in (0,1,2,3,7,8,9,10)):
                raise ValueError('VVC 头部失败、截断或 NAL 类型不在核验范围')
            if (sps is None or pps is None or h.sh_picture_header_in_slice_header_flag != 1 or
                    h.ph_pic_parameter_set_id != pps.pps_pic_parameter_set_id or
                    pps.pps_seq_parameter_set_id != sps.sps_seq_parameter_set_id):
                raise ValueError('VVC PH/PPS/SPS 引用不一致')
            if (sps.ptl is None or not sps.ptl.ptl_frame_only_constraint_flag or sps.ptl.ptl_multilayer_enabled_flag or
                    sps.sps_video_parameter_set_id != 0 or sps.sps_subpic_info_present_flag or
                    not pps.pps_no_pic_partition_flag or pps.pps_num_slices != 1 or pps.pps_mixed_nalu_types_in_pic_flag):
                raise ValueError('VVC 场、多层、子图像或多 slice/混合 NAL 尚未建立身份')
            size = (sps.width, sps.height, sps.bit_depth)
            if (pps.pps_pic_width_in_luma_samples != sps.width or pps.pps_pic_height_in_luma_samples != sps.height or
                    sps.root.get_int('sps_conformance_window_flag') or pps.root.get_int('pps_conformance_window_flag') or
                    pps.root.get_int('pps_scaling_window_explicit_signalling_flag') or
                    (geometry is not None and geometry != size)):
                raise ValueError('VVC 裁剪、缩放或动态格式的输出身份尚未覆盖')
            geometry = size
            if ((s.nal_type in (7,8,9) and (not h.ph_gdr_or_irap_pic_flag or h.ph_gdr_pic_flag or h.sh_slice_type != 2)) or
                    (s.nal_type == 10 and (not h.ph_gdr_or_irap_pic_flag or not h.ph_gdr_pic_flag)) or
                    (h.ph_gdr_pic_flag and (not h.ph_gdr_or_irap_pic_flag or not sps.sps_gdr_enabled_flag)) or
                    (s.nal_type in (7,8) and h.ph_non_ref_pic_flag) or not 0 <= h.sh_slice_type <= 2):
                raise ValueError('VVC 访问点类型与 PH/slice 标志矛盾')
            if s.nal_type in (7,8,9,10):
                last_access = s.nal_type
            if (s.nal_type == 2 and last_access not in (7,9) or
                    s.nal_type == 3 and last_access != 9):
                raise ValueError('VVC 前导图像与访问点类型不一致或尚未覆盖')
            if (h.ph_gdr_pic_flag and h.ph_recovery_poc_cnt != 0 or
                    number > 0 and h.root.get_int('sh_no_output_of_prior_pics_flag') == 1):
                raise ValueError('VVC 恢复区间或丢弃先前输出的映射尚未覆盖')
            bits = sps.sps_log2_max_pic_order_cnt_lsb_minus4+4
            if previous_bits is not None and previous_bits != bits and s.nal_type not in (7,8):
                raise ValueError('非 IDR 处 POC 位宽改变，不能延用先前 MSB')
            if not 0 <= rn.temporal_id <= sps.sps_max_sublayers_minus1:
                raise ValueError('VVC 时间层超出 SPS 声明')
            if s.nal_type in (7,8,9,10) and rn.temporal_id != 0:
                raise ValueError('VVC 访问点时间层无效')
            poc = state.derive(h,bits,s.nal_type,rn.temporal_id)
            if domain < 0 or s.nal_type in (7,8):
                domain += 1
                seen.clear()
            if poc in seen:
                raise ValueError('同一 IDR 作用域出现重复完整 POC，拒绝稳定排序猜配')
            seen.add(poc)
            previous_bits = bits
            identities[au] = VvcPictureIdentity(status='derived',
                reason_zh='单层内嵌 PH；按 PrevTid0 和显式 MSB 推导完整 POC，原生结果仍须逐次核对',
                poc=poc,poc_lsb=h.ph_pic_order_cnt_lsb,max_poc_lsb=1<<bits,layer_id=rn.nuh_layer_id,
                temporal_id=rn.temporal_id,access_point=access_point(s.nal_type),domain=domain,
                decode_order=number,nal_index=s.nal_index)
        except ValueError as exc:
            reason = str(exc)
            break
    # A skipped/unknown picture can shift every output ordinal. Keep syntax
    # browsing, but never compress the remaining pictures into a display map.
    if reason:
        identities = {au:VvcPictureIdentity(status='unknown',reason_zh=reason,
            poc_lsb=by_au[au][0].header.ph_pic_order_cnt_lsb,
            access_point=access_point(by_au[au][0].nal_type),decode_order=i,
            nal_index=by_au[au][0].nal_index) for i,au in enumerate(aus)}
    return identities
