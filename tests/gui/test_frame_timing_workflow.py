from threading import Event

from video_analyzer.core.frame_timing import FrameTimeline
from video_analyzer.gui.main_window import MainWindow


def test_obsolete_worker_is_measured_without_publishing_into_new_request(qtbot,fixture_path,monkeypatch):
    timeline=FrameTimeline()
    window=MainWindow(frame_timing=timeline);qtbot.addWidget(window)
    window._schedule_previews=lambda:None
    window.open_file(fixture_path('basic.mp4'))
    entered=Event();release=Event()
    try:
        qtbot.waitUntil(lambda:window._displayed_frame==0 and not window.runner.busy,timeout=20000)
        original=window.session.frame
        def decode(number,**kwargs):
            if number==1:
                entered.set();assert release.wait(5)
            return original(number,**kwargs)
        monkeypatch.setattr(window.session,'frame',decode)
        window.goto_frame(1)
        qtbot.waitUntil(entered.is_set)
        old=window._active_frame_trace
        window.goto_frame(2)
        release.set()
        qtbot.waitUntil(lambda:window._displayed_frame==2 and not window.runner.busy,timeout=20000)
        row=old.snapshot()
        assert row['status']=='superseded' and 'pixels.published' not in row['events']
        task=next(t for t in row['tasks'] if t['channel']=='frame')
        assert task['outcome']=='cancelled' and task['accepted'] is False
        assert all(task[k] is not None and task[k]>=0 for k in ('queue_ms','work_ms','delivery_ms','apply_ms'))
        current=window._active_frame_trace.snapshot()
        assert current['frame']==2 and 'pixels.published' in current['events']
        assert next(t for t in current['tasks'] if t['channel']=='frame')['worker_thread_id'] != next(s for s in current['spans'] if s['name']=='gui.request_setup')['thread_id']
    finally:
        release.set();window.close()
