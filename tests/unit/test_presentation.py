from video_analyzer.core.presentation import PresentationController


def test_out_of_order_and_same_frame_reconfiguration():
    controller = PresentationController()
    old = controller.issue('overlay')
    frame = controller.issue('frame')
    new = controller.issue('overlay')
    assert not controller.accepts(old)
    assert controller.accepts(new)
    assert controller.accepts(frame)
    controller.reset()
    assert not controller.accepts(frame)
    assert not controller.accepts(new)


def test_open_failure_can_preserve_current_frame_ownership():
    controller = PresentationController()
    frame = controller.issue('frame')
    controller.issue('open')
    assert controller.accepts(frame)
