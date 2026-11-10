from threading import Thread,Event
import pytest
from video_analyzer.core.timing import TimingRecorder


def test_nested_wall_spans_have_exclusive_times_and_running_state():
    now=[0]
    recorder=TimingRecorder(clock=lambda:now[0])
    with recorder.span('parent'):
        now[0]=1_000_000
        with recorder.span('child'):now[0]=4_000_000
        running=recorder.snapshot()
        assert running['spans'][0]['state']=='running'
        assert running['spans'][0]['exclusive_ms']==1
        now[0]=5_000_000
    parent,child=recorder.snapshot()['spans']
    assert parent['inclusive_ms']==5 and parent['exclusive_ms']==2
    assert child['inclusive_ms']==3 and child['parent_id']==parent['span_id']


def test_parallel_thread_spans_are_roots_and_cannot_be_summed_as_children():
    recorder=TimingRecorder();entered=Event();release=Event()
    def background():
        with recorder.span('background'):entered.set();assert release.wait(5)
    with recorder.span('gui'):
        thread=Thread(target=background);thread.start()
        try:assert entered.wait(2)
        finally:release.set();thread.join(2)
    gui,background=recorder.snapshot()['spans']
    assert background['parent_id'] is None
    assert gui['thread_id']!=background['thread_id']


def test_failed_spans_rethrow_and_do_not_corrupt_next_parent():
    recorder=TimingRecorder()
    with pytest.raises(ValueError):
        with recorder.span('failed'):raise ValueError('expected')
    with recorder.span('next'):pass
    first,second=recorder.snapshot()['spans']
    assert first['state']=='failed' and first['error_type']=='ValueError'
    assert second['parent_id'] is None
