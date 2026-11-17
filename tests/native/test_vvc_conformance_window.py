"""Derived crop metadata fixture: original VCL bytes stay unchanged."""
import os
from pathlib import Path

import numpy as np
import pytest

from video_analyzer.adapters.vtm import blockdata,readiness
from video_analyzer.core.session import AnalysisSession
from video_analyzer.syntax.bitreader import extract_rbsp
from video_analyzer.syntax.nal_scanner import scan
from video_analyzer.syntax.vvc.sps import parse_sps

ROOT=Path(__file__).resolve().parents[2]


def cropped_stream(data,right=4,bottom=4):
    def ue(value):
        bits=bin(value+1)[2:]
        return '0'*(len(bits)-1)+bits
    def escape(payload):
        result=bytearray();zeros=0
        for value in payload:
            if zeros>=2 and value<=3:result.append(3);zeros=0
            result.append(value);zeros=zeros+1 if value==0 else 0
        return bytes(result)
    nals=scan(data,codec='vvc');chunks=[data[:nals[0].start_code_offset]];changed=0
    for i,nal in enumerate(nals):
        end=nals[i+1].start_code_offset if i+1<len(nals) else len(data)
        if nal.nal_type!=15:
            chunks.append(data[nal.start_code_offset:end]);continue
        payload=data[nal.payload_offset+2:nal.payload_offset+nal.payload_length]
        sps=parse_sps(payload,(nal.payload_offset+2)*8)
        node=sps.root.find('sps_conformance_window_flag')
        assert node.value==0
        bits=''.join(f'{b:08b}' for b in extract_rbsp(payload).data).rstrip('0')
        at=node.rbsp_bit_offset
        assert bits[at]=='0'
        bits=bits[:at]+'1'+ue(0)+ue(right)+ue(0)+ue(bottom)+bits[at+1:]
        bits+='0'*((-len(bits))%8)
        rbsp=int(bits,2).to_bytes(len(bits)//8,'big')
        chunks.append(data[nal.start_code_offset:nal.payload_offset+2]+escape(rbsp));changed+=1
    assert changed
    result=b''.join(chunks)
    def vcl_bytes(source):
        return [source[n.payload_offset:n.payload_offset+n.payload_length] for n in scan(source,codec='vvc') if n.is_vcl]
    assert vcl_bytes(result)==vcl_bytes(data)
    return result


@pytest.fixture(params=[(2,0),(4,4)],ids=['right-four-pixels','right-bottom-eight-pixels'])
def crop_pair(tmp_path,request):
    folder=Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES',ROOT/'vendor/vvc-samples'))
    original=folder/'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not original.is_file() or not blockdata.available():pytest.skip('Official VVC sample and VTM required')
    right,bottom=request.param
    target=tmp_path/'fixed-crop.266';target.write_bytes(cropped_stream(original.read_bytes(),right,bottom))
    return original,target,416-right*2,240-bottom*2


def test_crop_pixels_blocks_and_native_stages_share_one_visible_origin(crop_pair):
    original,cropped,width,height=crop_pair
    baseline=AnalysisSession.open(original);session=AnalysisSession.open(cropped)
    try:
        baseline.build_index();session.build_index()
        assert all(e.picture_identity.status=='derived' for e in session.index.entries)
        for number in (0,1,4):
            before=baseline.frame(number);actual=session.frame(number)
            assert before.ok and actual.ok,actual.error_zh
            assert (actual.width,actual.height)==(width,height)
            assert np.array_equal(actual.planes[0],before.planes[0][:height,:width])
            assert all(np.array_equal(actual.planes[i],before.planes[i][:height//2,:width//2]) for i in (1,2))
            blocks=session.blocks(number);reference=baseline.blocks(number)
            assert blocks.ok and blocks.poc==reference.poc==session.entry(number).poc
            assert blocks.blocks==reference.blocks  # native coding block sizes/coordinates retained
            assert blocks.block_at(100,100)==reference.block_at(100,100)
        if not readiness.supports_stage_stop(blockdata.find_decoder()):pytest.fail('Stage-capable VTM required')
        for name in ('prediction','residual','reconstruction','pre_loop','deblocking','sao','alf'):
            stage=session.stage_frame(0,name)
            assert stage.ok,stage.error_zh
            assert (stage.width,stage.height)==(width,height)
        prediction=session.stage_frame(0,'prediction').planes[0].astype(np.int32)
        residual=session.stage_frame(0,'residual').planes[0].astype(np.int32)
        reconstruction=session.stage_frame(0,'reconstruction').planes[0]
        assert np.array_equal(np.clip(prediction+residual,0,1023),reconstruction)
        assert np.array_equal(session.stage_frame(0,'alf').planes[0],session.frame(0).planes[0])
        session.clear_caches()
        assert session.stage_frame(0,'prediction').ok
        assert session._stage_last['origin']=='disk'
    finally:session.close();baseline.close()


def test_cropped_gui_can_open_select_overlay_and_pick_block(crop_pair,qtbot,monkeypatch):
    from video_analyzer.gui.main_window import MainWindow
    from video_analyzer.models.enums import OverlayKind
    monkeypatch.setattr('video_analyzer.gui.startup.start_capability_probe',lambda *a,**kw:None)
    width,height=crop_pair[2:]
    window=MainWindow();qtbot.addWidget(window);window.show()
    try:
        window.open_file(crop_pair[1])
        qtbot.waitUntil(lambda:window._displayed_frame==0,timeout=30000)
        window.overlay_actions[OverlayKind.QP_HEATMAP].setChecked(True)
        window._on_block_clicked(100,100)
        qtbot.waitUntil(lambda:not window.runner.busy,timeout=30000)
        assert window.session.cached_frame(0).width==width
        assert window.session.cached_blocks(0).ok
        assert not window.picture._overlay_item.pixmap().isNull()
        assert window.picture._overlay_item.pixmap().height()==height
        assert window.picture._overlay_item.pixmap().width()==width
        assert window.blocks_panel.rowCount()>0
    finally:window.close()


def test_uncropped_decoder_output_cannot_be_cached_as_visible_picture(crop_pair,monkeypatch):
    from types import SimpleNamespace as NS
    from video_analyzer.models.frame import DecodedFrame
    from video_analyzer.models.enums import AvailabilityState
    session=AnalysisSession.open(crop_pair[1])
    try:
        session.build_index()
        wrong=DecodedFrame(decode_order=0,width=416,height=240,bit_depth=10,
            availability=AvailabilityState.AVAILABLE,planes=(np.zeros((240,416),dtype=np.uint16),))
        monkeypatch.setattr('video_analyzer.adapters.backend.create_pixel_decoder',
            lambda path:NS(position=0,decode_range=lambda **kwargs:[wrong],close=lambda:None))
        result=session.frame(0)
        assert not result.ok and '显示窗口' in result.error_zh
        assert not session.cached_frame(0).ok
    finally:session.close()


def test_ffmpeg_subprocess_uses_visible_plane_sizes(crop_pair):
    from video_analyzer.adapters.ffmpeg.decode import decode_range
    session=AnalysisSession.open(crop_pair[1])
    try:
        session.build_index();expected=session.frame(0)
        assert expected.ok,expected.error_zh
        frames=decode_range(crop_pair[1],start_frame=0,count=1,
            width=expected.width,height=expected.height,pix_fmt=expected.pixel_format)
        assert frames[0].ok,frames[0].error_zh
        assert all(np.array_equal(a,b) for a,b in zip(expected.planes,frames[0].planes))
    finally:session.close()
