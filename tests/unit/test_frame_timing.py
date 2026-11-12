from video_analyzer.core.frame_timing import FrameTimeline


class Clock:
    def __init__(self):self.value = 0
    def __call__(self):return self.value
    def advance(self, ms):self.value += round(ms*1e6)


def test_queue_execution_delivery_and_apply_have_distinct_boundaries():
    clock = Clock()
    trace = FrameTimeline(clock=clock).begin(3, session=10)
    task = trace.task('blocks')
    clock.advance(5);task.started()
    clock.advance(10);task.ended('finished')
    clock.advance(3);task.delivered(True)
    clock.advance(2);task.applied()
    row = trace.snapshot()['tasks'][0]
    assert [row[k] for k in ('queue_ms','work_ms','delivery_ms','apply_ms')] == [5,10,3,2]
    assert row['accepted'] and row['outcome']=='finished'


def test_evicted_or_superseded_request_cannot_modify_current_request():
    timeline = FrameTimeline(max_requests=2)
    old = timeline.begin(1)
    timeline.begin(2)
    current = timeline.begin(3)
    old.mark('pixels.published')
    old.task('frame').delivered(False)
    assert [(r['frame'],r['status']) for r in timeline.snapshot()] == [(2,'superseded'),(3,'pending')]
    assert not current.snapshot()['events'] and not current.snapshot()['tasks']


def test_trace_is_bounded_and_snapshots_detach_nested_details():
    trace = FrameTimeline().begin(0)
    profile = {'native':{'decoded_frames':1}}
    trace.detail('native_blocks',profile)
    profile['native']['decoded_frames'] = 100
    for _ in range(100):trace.task('overlay')
    snapshot = trace.snapshot()
    assert len(snapshot['tasks'])==64 and snapshot['dropped']==36
    assert snapshot['details']['native_blocks']['native']['decoded_frames']==1
    snapshot['details']['native_blocks']['native']['decoded_frames']=99
    assert trace.snapshot()['details']['native_blocks']['native']['decoded_frames']==1
