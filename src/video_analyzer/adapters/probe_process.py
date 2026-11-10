"""Isolate startup DLL imports from the GUI's interpreter/GIL.

The child has no Qt dependency. A cancellation file lets the active tool retire
its subprocess before the parent force-stops an unresponsive native import.
"""
from dataclasses import asdict
import json
from pathlib import Path
import sys
import tempfile
import time

from video_analyzer.adapters.ffmpeg.runner import Cancelled, CancelToken, run
from video_analyzer.adapters.registry import Availability, Capability, CapabilityStatus, Registry, ToolInfo
from video_analyzer.adapters.ffmpeg.version import FfmpegVersion


def registry_payload(registry):
    return dict(version=2, tools={key:asdict(value) for key,value in registry.tools.items()},
                capabilities={key.value:asdict(value) for key,value in registry.capabilities.items()})


def registry_from_payload(payload):
    try:
        if type(payload) is not dict or type(payload.get('version')) is not int or payload['version'] not in (1,2):
            raise ValueError('不支持的能力报告版本')
        if set(payload['capabilities'])!={cap.value for cap in Capability}:
            raise ValueError('能力报告不完整')
        tools={}
        for key,row in payload['tools'].items():
            if row['name']!=key:raise ValueError('工具身份不匹配')
            details=row.get('version_details')
            features=row.get('verified_features',())
            if not isinstance(features,(tuple,list)) or any(not isinstance(value,str) for value in features):
                raise ValueError('构建能力元数据无效')
            tools[key]=ToolInfo(**{**row,'availability':Availability(row['availability']),
                'version_details':FfmpegVersion.from_contract(details) if details is not None else None,
                'verified_features':tuple(features)})
        caps={}
        for key,row in payload['capabilities'].items():
            cap=Capability(key)
            if row['capability']!=key:raise ValueError('能力身份不匹配')
            caps[cap]=CapabilityStatus(**{**row,'capability':cap,'availability':Availability(row['availability'])})
        return Registry(tools=tools,capabilities=caps)
    except (KeyError,TypeError,ValueError,AttributeError) as exc:
        raise ValueError(f'后台能力检查报告无效：{exc}') from exc


class FileCancelToken(CancelToken):
    def __init__(self,path):
        super().__init__();self.path=Path(path)

    @property
    def cancelled(self):
        return super().cancelled or self.path.exists()

    def raise_if_cancelled(self):
        if self.cancelled:raise Cancelled()


class _ParentCancel:
    def __init__(self,token,path):
        self.token,self.path=token,path
        self.signalled_at=None

    def raise_if_cancelled(self):
        if self.token is not None:self.token.raise_if_cancelled()

    @property
    def cancelled(self):
        if self.token is None or not self.token.cancelled:return False
        if self.signalled_at is None:
            self.path.touch()
            self.signalled_at=time.monotonic()
        return time.monotonic()-self.signalled_at>=1


def _command():
    if getattr(sys,'frozen',False):
        return [sys.executable,'--_probe-capabilities']
    return [sys.executable,'-m','video_analyzer.adapters.probe_process']


def probe_in_subprocess(*,cancel=None):
    if cancel is not None:cancel.raise_if_cancelled()
    with tempfile.TemporaryDirectory(prefix='va-capability-') as directory:
        flag=Path(directory)/'cancel'
        output=Path(directory)/'report.json'
        result=run([*_command(),'--cancel-file',str(flag),'--output-file',str(output)],cancel=_ParentCancel(cancel,flag),
                   timeout=75,check=False)
        if cancel is not None:cancel.raise_if_cancelled()
        if result.returncode!=0:
            raise RuntimeError(f'后台能力检查进程退出（{result.returncode}）：{result.stderr[-1000:]}')
        with output.open('rb') as stream:raw=stream.read(1024*1024+1)
        if len(raw)>1024*1024:raise ValueError('后台能力报告超过 1 MiB')
        return registry_from_payload(json.loads(raw))


def main(argv=None):
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--cancel-file',required=True)
    parser.add_argument('--output-file',required=True)
    args=parser.parse_args(argv)
    from video_analyzer.adapters.registry import probe
    try:
        registry=probe(cancel=FileCancelToken(args.cancel_file))
    except Cancelled:
        return 130
    # Frozen windowed executables can have sys.stdout=None. Use a private file,
    # which also avoids Windows parent/child console code-page mismatches.
    Path(args.output_file).write_text(json.dumps(registry_payload(registry),ensure_ascii=True),encoding='utf-8')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
