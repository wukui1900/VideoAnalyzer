"""Compatibility with FFmpeg 9, which removed the old vsync option."""
from video_analyzer.adapters.ffmpeg import decode
from video_analyzer.adapters.ffmpeg.runner import ExternalToolError


def test_decode_keeps_output_order_with_supported_passthrough_option(monkeypatch):
    def ffmpeg9(argv, **kwargs):
        if '-vsync' in argv:
            raise ExternalToolError('ffmpeg 解码失败', argv=argv, returncode=8,
                stderr="Unrecognized option 'vsync'.\nError splitting the argument list: Option not found")
        assert argv[argv.index('-fps_mode')+1] == 'passthrough'
        assert 'between(n' in argv[argv.index('-vf')+1]
        # Two 4x4 gray pictures, with no duplication or dropped output.
        return bytes([17])*16 + bytes([91])*16
    monkeypatch.setattr(decode, '_run_binary', ffmpeg9)
    frames = decode.decode_range('sample.266', start_frame=1, count=2,
                                 width=4, height=4, pix_fmt='gray')
    assert all(frame.ok for frame in frames)
    assert [frame.decode_order for frame in frames] == [1, 2]
    assert [frame.pixel_yuv(0, 0)[0] for frame in frames] == [17, 91]


def test_decode_failure_preserves_external_diagnostic(monkeypatch):
    def failed(argv, **kwargs):
        raise ExternalToolError('ffmpeg 解码失败', argv=argv, returncode=8,
            stderr="Unrecognized option 'old-option'.\nError splitting the argument list: Option not found")
    monkeypatch.setattr(decode, '_run_binary', failed)
    frame = decode.decode_range('sample.266', start_frame=0, count=1,
                                width=4, height=4, pix_fmt='gray')[0]
    assert not frame.ok
    assert 'old-option' in frame.error_zh and '退出码 8' in frame.error_zh
