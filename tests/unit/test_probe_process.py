import json
import sys
from pathlib import Path
from unittest.mock import Mock
import pytest
from video_analyzer.adapters import probe_process as module
from video_analyzer.adapters.ffmpeg.runner import CancelToken,Cancelled,RunResult
from video_analyzer.adapters.registry import Availability,Capability,CapabilityStatus,Registry,ToolInfo


def registry():
    return Registry(tools={'ffmpeg':ToolInfo('ffmpeg','C:/中文/ffmpeg.exe','8.0',Availability.AVAILABLE)},
        capabilities={cap:CapabilityStatus(cap,Availability.AVAILABLE if cap is Capability.SYNTAX else Availability.TOOL_MISSING,
            reason_zh='无需依赖' if cap is Capability.SYNTAX else '工具缺失') for cap in Capability})


def test_report_roundtrip_preserves_enum_states_and_chinese():
    original=registry()
    payload=json.loads(json.dumps(module.registry_payload(original)))
    assert module.registry_from_payload(payload)==original
    payload['capabilities'].pop(Capability.SYNTAX.value)
    with pytest.raises(ValueError,match='不完整'):module.registry_from_payload(payload)


def test_parent_cancellation_is_cooperative_then_forced(tmp_path,monkeypatch):
    flag=tmp_path/'cancel';token=CancelToken()
    child=module.FileCancelToken(flag);parent=module._ParentCancel(token,flag)
    assert not child.cancelled and not parent.cancelled
    now=[1.0];monkeypatch.setattr(module.time,'monotonic',lambda:now[0])
    token.cancel()
    assert not parent.cancelled and flag.exists()
    with pytest.raises(Cancelled):child.raise_if_cancelled()
    now[0]=2.1
    assert parent.cancelled


def test_frozen_command_reenters_probe_dispatch_without_qt(monkeypatch):
    monkeypatch.setattr(sys,'frozen',True,raising=False)
    assert module._command()==[sys.executable,'--_probe-capabilities']


def test_private_report_file_handles_windowed_child_stdout(tmp_path,monkeypatch):
    directories=[]
    def run(argv,**kwargs):
        output=Path(argv[argv.index('--output-file')+1]);directories.append(output.parent)
        output.write_text(json.dumps(module.registry_payload(registry())),encoding='utf-8')
        return RunResult(argv=argv,returncode=0,stdout='',stderr='')
    monkeypatch.setattr(module,'run',run)
    assert module.probe_in_subprocess()==registry()
    assert all(not directory.exists() for directory in directories)
    cancel=CancelToken();cancel.cancel()
    with pytest.raises(Cancelled):module.probe_in_subprocess(cancel=cancel)


def test_default_probe_does_not_call_in_process_native_imports(monkeypatch):
    from video_analyzer.adapters import registry as registry_module
    direct=Mock(side_effect=AssertionError('native import in GUI process'))
    monkeypatch.setattr(registry_module,'probe',direct)
    result=module.probe_in_subprocess()
    assert set(result.capabilities)==set(Capability)
    direct.assert_not_called()


def test_cancel_retires_active_tool_before_stopping_probe_child(tmp_path,monkeypatch):
    import time
    from threading import Thread
    psutil=pytest.importorskip('psutil')
    marker=tmp_path/'tool.pid';helper=tmp_path/'probe.py'
    helper.write_text('''import subprocess,sys
from pathlib import Path
from video_analyzer.adapters.ffmpeg.runner import run,Cancelled
from video_analyzer.adapters.probe_process import FileCancelToken
original=subprocess.Popen
def launch(*args,**kwargs):
    process=original(*args,**kwargs)
    Path(sys.argv[1]).write_text(str(process.pid))
    return process
subprocess.Popen=launch
flag=sys.argv[sys.argv.index('--cancel-file')+1]
try:
    run([sys.executable,'-c','import time;time.sleep(30)'],cancel=FileCancelToken(flag))
except Cancelled:
    raise SystemExit(130)
''',encoding='utf-8')
    monkeypatch.setattr(module,'_command',lambda:[sys.executable,str(helper),str(marker)])
    token=CancelToken();errors=[]
    def probe():
        try:module.probe_in_subprocess(cancel=token)
        except Exception as exc:errors.append(exc)
    thread=Thread(target=probe);thread.start();pid=None
    try:
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            try:
                pid=int(marker.read_text());break
            except (FileNotFoundError,ValueError):time.sleep(.02)
        assert pid is not None,'probe tool did not start'
        token.cancel();thread.join(5)
        assert not thread.is_alive()
        assert len(errors)==1 and isinstance(errors[0],Cancelled)
        assert not psutil.pid_exists(pid),'cancellation left a probe tool running'
    finally:
        token.cancel();thread.join(5)
        if pid is not None and psutil.pid_exists(pid):psutil.Process(pid).kill()
