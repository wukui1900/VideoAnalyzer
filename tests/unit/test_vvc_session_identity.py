"""Identity checks must run before cached pixels and all block channels."""
from types import SimpleNamespace as NS
import os

import numpy as np
import pytest

from video_analyzer.core.session import AnalysisSession
from video_analyzer.core.index_builder import StreamIndex
from video_analyzer.models.frame import FrameIndexEntry,VvcPictureIdentity,DecodedFrame
from video_analyzer.models.stream import ElementaryStream,MediaSource,TrackInfo
from video_analyzer.models.blocks import BlockInfoSet
from video_analyzer.models.enums import AvailabilityState,ContainerKind,OverlayKind,SourceKind


@pytest.fixture
def session(tmp_path):
    path=tmp_path/'snapshot.vvc';path.write_bytes(b'snapshot')
    track=TrackInfo(index=0,codec='vvc',width=2,height=2,is_supported=True)
    source=MediaSource(path=path,container=ContainerKind.RAW_ANNEXB,size_bytes=8,tracks=(track,))
    s=AnalysisSession(source=source,track=track,es=ElementaryStream(codec='vvc',data_path=path,size_bytes=8))
    identity=VvcPictureIdentity(status='derived',reason_zh='test',poc=260,poc_lsb=4,max_poc_lsb=256,
        layer_id=0,temporal_id=0,access_point='none',domain=0,decode_order=0,nal_index=0)
    entry=FrameIndexEntry(decode_order=0,display_order=0,poc=260,nal_indices=(0,),byte_offset=0,size_bytes=8,
        picture_identity=identity)
    st=path.stat()
    s.index=StreamIndex(entries=(entry,),source_stamp=(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns))
    yield s
    s.close()


def blocks(poc=260,number=0):
    return BlockInfoSet(frame_decode_order=number,poc=poc,availability=AvailabilityState.AVAILABLE,
                        source=SourceKind.VTM_TRACE)


def provider(s,result):
    calls=[]
    def get(*args,**kwargs):calls.append(True);return result
    s._blocks_provider=NS(get_blocks=get,get_geometry=get,get_chroma_blocks=get,close=lambda:None)
    return calls


def read(s,channel):
    if channel=='coded':return s.blocks(0)
    if channel=='chroma':return s.chroma_blocks(0)
    return s.blocks_for_overlay(0,OverlayKind.GEO_PARTITION if channel=='geometry' else OverlayKind.AFFINE_CONTROL)


@pytest.mark.parametrize('channel',['coded','chroma','geometry','affine'])
@pytest.mark.parametrize('mismatch',['poc','ordinal'])
def test_native_identity_mismatch_is_not_relabelled_as_the_requested_picture(session,channel,mismatch):
    calls=provider(session,blocks(poc=4) if mismatch=='poc' else blocks(number=1))
    result=read(session,channel)
    assert calls and not result.ok and 'POC' in result.unavailable_reason_zh


@pytest.mark.parametrize('channel',['coded','chroma','geometry'])
def test_matching_native_identity_remains_available(session,channel):
    provider(session,blocks())
    assert read(session,channel).ok


def test_stale_source_is_checked_before_cached_frame_and_blocks(session):
    session._frame_cache.put(0,DecodedFrame(decode_order=0,availability=AvailabilityState.AVAILABLE,
        width=2,height=2,bit_depth=8,planes=(np.zeros((2,2),dtype=np.uint8),)))
    session._block_cache.put(0,blocks())
    calls=provider(session,blocks())
    before=session.es.data_path.stat()
    session.es.data_path.write_bytes(b'changed!')
    # Preserve same-size coverage without assuming the filesystem clock ticks
    # between two immediate writes (Windows can retain all observed fields).
    os.utime(session.es.data_path,ns=(before.st_atime_ns,before.st_mtime_ns+1_000_000_000))
    assert session.es.data_path.stat().st_mtime_ns!=before.st_mtime_ns
    assert not session.frame(0).ok and not session.blocks(0).ok
    assert session.cached_frame(0) is None and session.cached_blocks(0) is None and not calls


def test_unknown_identity_blocks_every_native_path_before_providers(session):
    entry=session.index.entries[0]
    unknown=entry.picture_identity.model_copy(update=dict(status='unknown',poc=None,reason_zh='unsupported test'))
    session.index.entries=(entry.model_copy(update=dict(poc=None,display_order=None,picture_identity=unknown)),)
    calls=provider(session,blocks())
    assert not session.frame(0).ok and not session.stage_frame(0,'prediction').ok
    for channel in ('coded','chroma','geometry','affine'):assert not read(session,channel).ok
    assert not calls


def test_bad_cached_native_poc_is_not_used_for_overlay(session):
    session._block_cache.put(0,blocks(poc=4))
    assert not session.blocks(0).ok and not session.cached_blocks(0).ok


def test_wrong_provider_source_cannot_be_accepted_only_by_matching_poc(session):
    provider(session,blocks().model_copy(update={'source':SourceKind.FFMPEG_DECODE}))
    assert not session.blocks(0).ok


def test_changed_vcl_reference_cannot_reuse_cached_identity(session):
    entry=session.index.entries[0]
    session.index.entries=(entry.model_copy(update={'nal_indices':(99,)}),)
    calls=provider(session,blocks())
    assert not session.frame(0).ok and not session.blocks(0).ok and not calls


def test_uncertified_vvc_report_does_not_replace_existing_output(session,tmp_path):
    from video_analyzer.export.json_export import UnsupportedReportError,write_report
    output=tmp_path/'analysis.json';output.write_text('old report')
    with pytest.raises(UnsupportedReportError,match='frames --json'):write_report(session,output)
    assert output.read_text()=='old report' and not list(tmp_path.glob('*.json.tmp'))
