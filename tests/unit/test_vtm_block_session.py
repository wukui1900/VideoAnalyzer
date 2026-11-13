"""Exercise real pipes, cancellation and frame ownership without a native VTM."""
from pathlib import Path
import sys
from threading import Timer

import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.adapters.vtm import block_session as module
from video_analyzer.adapters.vtm.block_session import BlockSession
from video_analyzer.adapters.vtm.vtmbms import VtmbmsError


@pytest.fixture
def decoder(tmp_path, monkeypatch):
    helper = tmp_path / 'fake_decoder.py'
    helper.write_text('''
import pathlib,sys,time
args=dict(arg[2:].split('=',1) for arg in sys.argv[1:] if arg.startswith('--') and '=' in arg)
trace=pathlib.Path(args['TraceFile'])
number=int(args['VAStopAfterFrame'])
mode=sys.argv[sys.argv.index('-b')+1]
if 'VAIdrSkipFrame' in args and mode != 'no-access':
    start=int(args['VAIdrSkipFrame'])+(1 if mode=='bad-access' else 0)
    print(f'VA_ACCESS version=1 skipped={start} nal_type=8',flush=True)
while True:
    if mode=='stall':time.sleep(20)
    if mode=='eof':sys.exit(1)
    poc=0 if number==0 else 16-number  # deliberately different from ordinals
    marker=number+1 if mode=='bad-marker' else number
    trace.write_text('# VTMBMS Block Statistics\\n# Sequence size: [32x 32]\\n# Block Statistic Type: QP; Integer; [0, 63]\\n'
        +f'BlockStat: POC {poc} @(0,0) [8x8] QP={number+20}\\n'
        +f'VA_COMPLETE version=1 frame={marker} poc={poc}\\n')
    print(f'VA_STOP frame={number} poc={poc} completed={number+1}',flush=True)
    ready=number+1 if mode=='bad-ready' else number
    print(f'VA_BLOCK_READY version=1 frame={ready} poc={poc} completed={number+1}',flush=True)
    line=sys.stdin.readline()
    if not line:break
    number=int(line)
''')
    original = module.subprocess.Popen
    def launch(argv, **kwargs):
        return original([sys.executable, str(helper), *argv[1:]], **kwargs)
    monkeypatch.setattr(module.subprocess, 'Popen', launch)
    return Path('fake-decoder')


def test_incremental_process_reuses_context_and_keeps_only_requested_trace(decoder):
    stream = BlockSession(decoder, 'normal', 'D_BLOCK_STATISTICS_CODED', 0)
    temporary = stream.trace.parent
    try:
        first = stream.get(0)
        pid = stream.process.pid
        assert first[1] == 0 and first[2][0].scalar == 20
        second = stream.get(1)
        assert second[1] == 15 and second[2][0].scalar == 21
        far = stream.get(9)
        assert far[1] == 7 and far[2][0].scalar == 29
        assert stream.process.pid == pid and stream.process.poll() is None
        assert 'QP=20' not in stream.trace.read_text()
        with pytest.raises(VtmbmsError, match='倒退'):
            stream.get(1)
    finally:
        stream.close()
    assert stream.process.poll() is not None and not temporary.exists()
    stream.close()


@pytest.mark.parametrize('mode', ['bad-marker', 'bad-ready', 'eof'])
def test_invalid_or_incomplete_requests_kill_child_and_discard_trace(decoder, mode):
    stream = BlockSession(decoder, mode, 'D_BLOCK_STATISTICS_CODED', 0, timeout=2)
    with pytest.raises(VtmbmsError):
        stream.get(0)
    assert stream.closed and stream.process.poll() is not None
    assert not stream.trace.parent.exists()


def test_cancellation_during_request_retires_process_and_partial_trace(decoder):
    stream = BlockSession(decoder, 'stall', 'D_BLOCK_STATISTICS_CODED', 0)
    token = CancelToken()
    timer = Timer(.1, token.cancel)
    timer.start()
    try:
        with pytest.raises(Cancelled):stream.get(0, cancel=token)
    finally:
        timer.join()
        stream.close()
    assert stream.process.poll() is not None and not stream.trace.parent.exists()


def test_timeout_retires_process(decoder):
    stream = BlockSession(decoder, 'stall', 'D_BLOCK_STATISTICS_CODED', 0, timeout=.1)
    with pytest.raises(VtmbmsError, match='超时'):
        stream.get(0)
    assert stream.closed and stream.process.poll() is not None


@pytest.mark.parametrize('mode',['normal','bad-access','no-access'])
def test_skip_requires_native_source_ordinal_confirmation(decoder,mode):
    stream=BlockSession(decoder,mode,'D_BLOCK_STATISTICS_CODED',0,start_frame=32,timeout=2)
    try:
        if mode=='normal':
            assert stream.get(0)[1]==0
            assert stream.get(1)[1]==15
            assert stream.start_frame==32
        else:
            with pytest.raises(VtmbmsError):stream.get(0)
            assert stream.closed
    finally:stream.close()
