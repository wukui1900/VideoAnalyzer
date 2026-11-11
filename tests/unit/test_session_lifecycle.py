from threading import Event, Thread
from time import monotonic
import shutil

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.core.lifetime import SessionClosedError, SessionLifetime
from video_analyzer.core.session import AnalysisSession


def test_owned_snapshot_is_reusable_after_cache_clear_but_deleted_on_close(fixture_path):
    source = fixture_path('basic.mp4')
    session = AnalysisSession.open(source)
    path = session.es.data_path
    session.build_index()
    assert session.frame(0).ok
    session.clear_caches()
    assert path.is_file() and not session.closed and session.frame(0).ok
    session.close()
    session.close()
    assert session.closed and not path.parent.exists() and source.is_file()
    for operation in (lambda:session.frame(0), session.build_index, session.clear_caches, session.reserve):
        with pytest.raises(SessionClosedError):operation()


def test_explicit_output_and_other_files_are_preserved_on_exception(fixture_path, tmp_path):
    target = tmp_path/'caller-owned.h264'
    unrelated = tmp_path/'keep.txt'
    unrelated.write_text('caller data')
    with pytest.raises(ValueError):
        with AnalysisSession.open(fixture_path('basic.mp4'), es_out=target) as session:
            assert target.exists()
            raise ValueError('caller failure')
    assert session.closed and target.is_file() and unrelated.read_text() == 'caller data'


@pytest.mark.parametrize('failure', ['extract', 'construct', 'cancel_after_extract'])
def test_failed_open_cleans_only_automatically_created_directory(fixture_path, tmp_path, monkeypatch, failure):
    import tempfile
    import video_analyzer.demux.ffmpeg_demux as demux
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    original = demux.extract_es
    token = CancelToken()
    def extract(*args, **kwargs):
        if failure == 'extract':
            kwargs['out_path'].write_bytes(b'partial')
            raise OSError('extract failed')
        result = original(*args, **kwargs)
        if failure == 'cancel_after_extract':token.cancel()
        return result
    monkeypatch.setattr(demux, 'extract_es', extract)
    if failure == 'construct':
        def broken(self):raise ValueError('construct failed')
        monkeypatch.setattr(AnalysisSession, '__post_init__', broken)
    with pytest.raises((OSError, ValueError, Cancelled)):
        AnalysisSession.open(fixture_path('basic.mp4'), cancel=token)
    assert not list(tmp_path.glob('va_*'))


def test_close_waits_for_current_consumer_and_rejects_new_operations(fixture_path):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    session.build_index()
    path = session.es.data_path
    entered, release, exited = Event(), Event(), Event()
    failures = []
    def consume():
        try:
            with session.lease():
                entered.set()
                assert release.wait(5)
                assert path.is_file() and session.require_index().frame_count == 60
                assert session.es.read_bytes()
        except BaseException as exc:failures.append(exc)
    reader = Thread(target=consume)
    reader.start()
    assert entered.wait(5)
    def close():
        try:session.close()
        except BaseException as exc:failures.append(exc)
        finally:exited.set()
    closer = Thread(target=close)
    closer.start()
    try:
        deadline = monotonic() + 5
        while not session._lifetime.closing and monotonic() < deadline:release.wait(.001)
        assert session._lifetime.closing and not exited.is_set() and path.exists()
        with pytest.raises(SessionClosedError):session.reserve()
    finally:
        release.set()
        reader.join(5)
        closer.join(5)
    assert not reader.is_alive() and not closer.is_alive() and not failures
    assert exited.is_set() and session.closed and not path.exists()


def test_native_close_failure_retires_other_handles_and_can_be_retried(fixture_path):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    path = session.es.data_path
    events = []
    class Pixel:
        attempts = 0
        def close(self):
            assert path.exists()
            events.append('pixel')
            self.attempts += 1
            if self.attempts == 1:raise OSError('handle still busy')
    class Provider:
        def clear_caches(self):events.append('provider_clear')
        def close(self):
            assert path.exists()
            events.append('provider_close')
    session._pixel_decoder = Pixel()
    session._blocks_provider = Provider()
    with pytest.raises(ExceptionGroup):session.close()
    assert path.exists() and not session.closed and 'provider_close' in events
    with pytest.raises(SessionClosedError):session.reserve()
    session.close()
    assert session.closed and not path.exists()


def test_delete_failure_can_be_retried_without_reopening_session(fixture_path, monkeypatch):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    owned = session.es.data_path.parent
    with monkeypatch.context() as context:
        def denied(path, *args, **kwargs):raise PermissionError('Windows-style file lock')
        context.setattr(shutil, 'rmtree', denied)
        with pytest.raises(PermissionError):session.close()
    assert owned.exists() and not session.closed
    session.close()
    assert not owned.exists() and session.closed


def test_replaced_directory_is_never_deleted(fixture_path, tmp_path):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    owned = session.es.data_path.parent
    backup = owned.with_name(owned.name+'-saved')
    owned.rename(backup)
    owned.mkdir()
    foreign = owned/'foreign.txt'
    foreign.write_text('keep')
    try:
        with pytest.raises(RuntimeError, match='身份改变'):session.close()
        assert foreign.read_text() == 'keep'
    finally:
        foreign.unlink()
        owned.rmdir()
        backup.rename(owned)
        session.close()


def test_generator_close_releases_lease_before_session_close(fixture_path):
    session = AnalysisSession.open(fixture_path('basic.mp4'))
    iterator = session.iter_build_index()
    next(iterator)
    with pytest.raises(RuntimeError, match='操作内部'):session.close()
    iterator.close()
    session.close()
    assert session.closed


def test_reservation_cannot_be_reactivated_after_release():
    lifetime = SessionLifetime()
    token = lifetime.reserve()
    token.release()
    lifetime.close(lambda:None)
    with pytest.raises(SessionClosedError):
        with token.activate():pass
