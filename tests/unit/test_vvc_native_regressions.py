"""原生素材发现的问题：离线、固定答案的最小语法回归。"""
from types import SimpleNamespace

from video_analyzer.syntax.bitreader import BitReader, extract_rbsp
from video_analyzer.syntax.tree import TreeBuilder
from video_analyzer.syntax.vvc.sps import parse_sps, _skip_dpb_params
from video_analyzer.syntax.vvc.slice_header import parse_slice_header, _parse_slice_rpl


def builder(bits):
    padded = bits + '0' * ((-len(bits)) % 8)
    raw = int(padded, 2).to_bytes(len(padded) // 8, 'big')
    rbsp = extract_rbsp(raw)
    reader = BitReader(rbsp.data)
    return reader, TreeBuilder(reader, rbsp, 0)


def test_single_sublayer_dpb_does_not_consume_absent_flag():
    reader, tb = builder('11101010')  # three ue(0), followed by a five-bit sentinel
    with tb.structure('test'):
        _skip_dpb_params(tb, 0)
    assert reader.pos == 3
    assert reader.u(5) == 10
    assert tb.root().find('sps_sublayer_dpb_params_flag') is None


def test_single_sublayer_ctu32_sps_known_answer():
    # SPS payload from ITU CodingToolsSets_A_Tencent_2; no video/network dependency.
    data = bytes.fromhex('000902238000c01a101e25407d11ba23688d8c19a0f318c0550208c102')
    sps = parse_sps(data, 0)
    assert (sps.width, sps.height, sps.bit_depth, sps.ctu_size) == (416, 240, 8, 32)
    assert sps.sps_max_sublayers_minus1 == 0
    assert sps.sps_max_luma_transform_size_64_flag == 0
    assert sps.root.find('sps_max_luma_transform_size_64_flag') is None
    assert sps.sps_joint_cbcr_enabled_flag == 1
    assert sps.sps_alf_enabled_flag == 0


def test_list_one_inherits_sps_selector_and_index():
    reader, tb = builder('1' '10' '01010')
    sps = SimpleNamespace(sps_long_term_ref_pics_flag=0, ref_pic_list_sizes=((1, 2, 3), (4, 5, 6)))
    pps = SimpleNamespace(pps_rpl1_idx_present_flag=0)
    with tb.structure('test'):
        assert _parse_slice_rpl(tb, sps, pps) == (3, 6)
    assert reader.pos == 3
    assert reader.u(5) == 10
    assert tb.root().find('rpl_sps_flag[1]') is None


def test_legacy_type_bucket_does_not_claim_wrong_native_cu_size():
    from video_analyzer.gui.i18n.labels import block_type_label
    from video_analyzer.models.enums import MbType
    assert block_type_label(SimpleNamespace(width=32, height=32, mb_type=MbType.INTRA_16X16)) == '帧内'
    assert block_type_label(SimpleNamespace(width=8, height=16, mb_type=MbType.INTER_16X16)) == '帧间'


def test_b_slice_qp_after_joint_chroma_rpl_and_collocated_index():
    # PH: inter permitted, no intra, PPS0/POC0, temporal MVP, mvd_l1_zero, joint sign.
    # SH: B, SPS RPL index1 inherited by L1, default three active refs,
    # CABAC0, collocated L0/index1, qp_delta=-1, SAO Y/C, dependent quantization.
    bits = ('1' '0' '0' '1' '0' '1' '0000' '1' '1' '1'
            '1' '1' '01' '0' '0' '1' '010' '011' '1' '1' '1')
    padded = bits + '0' * ((-len(bits)) % 8)
    payload = int(padded, 2).to_bytes(len(padded) // 8, 'big')
    sps = SimpleNamespace(sps_log2_max_pic_order_cnt_lsb_minus4=0,
        sps_alf_enabled_flag=0, sps_lmcs_enabled_flag=0,
        sps_explicit_scaling_list_enabled_flag=0, sps_virtual_boundaries_enabled_flag=0,
        sps_partition_constraints_override_enabled_flag=0, sps_temporal_mvp_enabled_flag=1,
        sps_mmvd_enabled_flag=0, sps_bdof_control_present_in_ph_flag=0,
        sps_dmvr_control_present_in_ph_flag=0, sps_prof_control_present_in_ph_flag=0,
        sps_joint_cbcr_enabled_flag=1, sps_idr_rpl_present_flag=0,
        sps_long_term_ref_pics_flag=0, ref_pic_list_sizes=((1, 3, 2), (1, 3, 2)),
        sps_sao_enabled_flag=1, sps_chroma_format_idc=1,
        sps_sign_data_hiding_enabled_flag=0, sps_dep_quant_enabled_flag=1)
    pps = SimpleNamespace(pps_no_pic_partition_flag=1, pps_num_slices=1,
        pps_cu_qp_delta_enabled_flag=0, pps_rpl1_idx_present_flag=0,
        pps_num_ref_idx_default_active_minus1=(3, 3), pps_cabac_init_present_flag=1,
        pps_weighted_pred_flag=0, pps_weighted_bipred_flag=0)
    header = parse_slice_header(payload, 0, nal_type=0, sps=sps, pps=pps)
    assert header.sh_slice_type == 0
    assert header.sh_qp_delta == -1
    assert header.sh_sao_luma_used_flag == header.sh_sao_chroma_used_flag == 1
    assert header.root.find('ph_joint_cbcr_sign_flag').value == 1
    assert header.root.find('sh_collocated_ref_idx').value == 1
