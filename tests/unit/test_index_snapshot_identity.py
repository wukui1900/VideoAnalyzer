import os
from types import SimpleNamespace as NS

import pytest

from video_analyzer.core import index_builder as module
from video_analyzer.models.frame import FrameIndexEntry, VvcPictureIdentity
from video_analyzer.models.stream import ElementaryStream


def make_index():
    identity=VvcPictureIdentity(status='derived',reason_zh='test',poc=0,poc_lsb=0,max_poc_lsb=16,
        layer_id=0,temporal_id=0,access_point='idr',domain=0,decode_order=0,nal_index=0)
    return module.StreamIndex(entries=(FrameIndexEntry(decode_order=0,display_order=0,poc=0,
        nal_indices=(0,),byte_offset=0,size_bytes=8,picture_identity=identity),))


@pytest.mark.parametrize('variant',['creation_vs_change','identity_namespace'])
def test_fd_and_path_stat_namespaces_are_not_compared_to_each_other(tmp_path,monkeypatch,variant):
    path=tmp_path/'video.vvc';path.write_bytes(b'snapshot')
    real_fstat=os.fstat
    def legacy_fd_stat(fd):
        stat=real_fstat(fd)
        if variant=='creation_vs_change':
            return NS(st_dev=stat.st_dev,st_ino=stat.st_ino,st_size=stat.st_size,
                st_mtime_ns=stat.st_mtime_ns,st_ctime_ns=stat.st_ctime_ns+1_000_000_000)
        return NS(st_dev=stat.st_dev+1,st_ino=stat.st_ino+10,st_size=stat.st_size,
            st_mtime_ns=stat.st_mtime_ns//100*100,st_ctime_ns=stat.st_ctime_ns//100*100)
    monkeypatch.setattr(module.os,'fstat',legacy_fd_stat)
    monkeypatch.setattr(module,'_build_index_data',lambda *a,**kw:iter([make_index()]))
    index=module.build_index(ElementaryStream(codec='vvc',data_path=path,size_bytes=8))
    assert index.entry(0).picture_identity.status=='derived'
    stat=path.stat()
    assert index.source_stamp==(stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)


@pytest.mark.parametrize('change',['rewrite','replace'])
def test_change_during_indexing_still_rejects_picture_identity(tmp_path,monkeypatch,change):
    path=tmp_path/'video.vvc';path.write_bytes(b'snapshot')
    def parse(*args,**kwargs):
        yield module.IndexProgress(done=0,total=1,stage_zh='test')
        if change=='replace':
            other=tmp_path/'replacement.vvc';other.write_bytes(b'changed!')
            try:os.replace(other,path)
            except PermissionError:
                # Windows can deny replacing a file while it is mapped. This
                # is an OS-protected unchanged input, not a changed snapshot.
                if os.name!='nt':raise
                assert path.read_bytes()==b'snapshot'
        else:
            before=path.stat()
            with path.open('r+b') as writer:
                writer.write(b'changed!');writer.flush();os.fsync(writer.fileno())
            # A sub-tick same-size rewrite need not advance Windows file
            # timestamps. This case tests an observable metadata mutation.
            os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns+1_000_000_000))
            assert path.stat().st_mtime_ns!=before.st_mtime_ns
        yield make_index()
    monkeypatch.setattr(module,'_build_index_data',parse)
    index=module.build_index(ElementaryStream(codec='vvc',data_path=path,size_bytes=8))
    if change=='replace' and path.read_bytes()==b'snapshot':
        assert index.source_stamp is not None and index.entry(0).picture_identity.status=='derived'
    else:
        assert index.source_stamp is None
        assert index.entry(0).picture_identity.status=='unknown' and index.entry(0).poc is None


def test_native_metadata_apis_can_index_an_unmodified_file(tmp_path,monkeypatch):
    path=tmp_path/'video.vvc';path.write_bytes(b'snapshot')
    os.utime(path,ns=(1_000_000_000,2_000_000_000))
    monkeypatch.setattr(module,'_build_index_data',lambda *a,**kw:iter([make_index()]))
    index=module.build_index(ElementaryStream(codec='vvc',data_path=path,size_bytes=8))
    assert index.source_stamp is not None and index.entry(0).picture_identity.status=='derived'
