"""Read-only VTM loop-filter snapshots, with strict identity and completeness checks."""
from pathlib import Path
import os
import re
import tempfile

import numpy as np

from video_analyzer.adapters.ffmpeg.runner import run
from video_analyzer.adapters.vtm.blockdata import find_decoder
from video_analyzer.models.enums import AvailabilityState, SourceKind
from video_analyzer.models.frame import DecodedFrame

STAGES = ('reconstruction', 'pre_loop', 'deblocking', 'sao', 'alf')
HEADER = re.compile(r'VA_STAGE stage=(\w+) frame=(\d+) poc=(-?\d+) comp=(\d+) w=(\d+) h=(\d+) depth=(\d+)\s*$')
SIGNAL_HEADER = re.compile(r'VA_SIGNAL stage=(prediction|residual) frame=(\d+) poc=(-?\d+) comp=(\d+) x=(\d+) y=(\d+) w=(\d+) h=(\d+) fw=(\d+) fh=(\d+) depth=(\d+)\s*$')
COMPLETE = re.compile(r'VA_COMPLETE version=1 frame=(\d+) poc=(-?\d+)\s*$')
MAX_PIXELS = 4096 * 2160
MAX_TRACE_BYTES = 768 * 1024**2


def parse_snapshots(path, number, poc, *, signals=False, cancel=None, require_complete=False):
    """Hex samples are emitted before any buffer mutation; partial planes are invalid."""
    if Path(path).stat().st_size > MAX_TRACE_BYTES:
        raise ValueError('解码阶段 trace 超过 768 MiB 上限')
    planes, depths, coverage = {}, {}, {}
    completed = False
    with Path(path).open(encoding='ascii') as stream:
        for line in stream:
            if cancel:
                cancel.raise_if_cancelled()
            if not line.strip():
                continue
            if completed:
                raise ValueError('阶段完成标记之后存在额外数据')
            marker = COMPLETE.fullmatch(line)
            if marker:
                if tuple(map(int, marker.groups())) != (number, poc):
                    raise ValueError('阶段完成标记身份不一致')
                completed = True
                continue
            signal_match = SIGNAL_HEADER.fullmatch(line)
            if signal_match:
                stage, frame, actual_poc, comp, x, y, width, height, fw, fh, depth = signal_match.groups()
                frame, actual_poc, comp, x, y, width, height, fw, fh, depth = map(int,
                    (frame, actual_poc, comp, x, y, width, height, fw, fh, depth))
                if (not signals or frame != number or actual_poc != poc or comp not in (0, 1, 2) or
                    not 0 < fw * fh <= MAX_PIXELS or not 0 < width * height <= MAX_PIXELS or
                    not 8 <= depth <= 12 or x >= fw or y >= fh or
                    (stage in depths and depths[stage] != depth)):
                    raise ValueError('预测/残差身份、尺寸或位深无效')
                group = planes.setdefault(stage, {})
                depths[stage] = depth
                key = (stage, comp)
                if comp not in group:
                    group[comp] = np.empty((fh, fw), dtype=np.int16)
                    coverage[key] = np.zeros((fh, fw), dtype=bool)
                plane, mask = group[comp], coverage[key]
                if plane.shape != (fh, fw):
                    raise ValueError('预测/残差平面尺寸变化')
                # Boundary transform blocks may extend into padded decoder storage.
                cw, ch = min(width, fw - x), min(height, fh - y)
                if mask[y:y+ch, x:x+cw].any():
                    raise ValueError('预测/残差块重叠，无法确认唯一数据来源')
                for row in range(height):
                    if cancel:
                        cancel.raise_if_cancelled()
                    values = stream.readline().split()
                    if len(values) != width:
                        raise ValueError('预测/残差平面被截断')
                    values = list(map(int, values))
                    if min(values) < -32768 or max(values) > 32767:
                        raise ValueError('预测/残差值越界')
                    if row < ch:
                        plane[y+row, x:x+cw] = values[:cw]
                mask[y:y+ch, x:x+cw] = True
                continue
            match = HEADER.fullmatch(line)
            if not match:
                raise ValueError('解码阶段 trace 格式不完整；请重新构建 VTM')
            stage, frame, actual_poc, comp, width, height, depth = match.groups()
            frame, actual_poc, comp, width, height, depth = map(int, (frame, actual_poc, comp, width, height, depth))
            if stage not in STAGES or frame != number or actual_poc != poc:
                raise ValueError('解码阶段帧身份与索引不一致')
            if comp not in (0, 1, 2) or not (0 < width * height <= MAX_PIXELS) or not 8 <= depth <= 12:
                raise ValueError('解码阶段平面尺寸或位深不受支持')
            group = planes.setdefault(stage, {})
            if comp in group or (stage in depths and depths[stage] != depth):
                raise ValueError('解码阶段存在重复分量或混合位深')
            depths[stage] = depth
            plane = np.empty((height, width), dtype=np.uint16)
            for row in range(height):
                if cancel:
                    cancel.raise_if_cancelled()
                values = stream.readline().split()
                if len(values) != width:
                    raise ValueError('解码阶段平面被截断')
                values = [int(value, 16) for value in values]
                if min(values) < 0 or max(values) >= 1 << depth:
                    raise ValueError('解码阶段采样值越界')
                plane[row] = values
            plane.flags.writeable = False
            group[comp] = plane
    if require_complete and not completed:
        raise ValueError('缺少目标帧完整完成标记，拒绝使用部分采集结果')
    expected = STAGES + (('prediction', 'residual') if signals else ())
    if set(planes) != set(expected):
        raise ValueError('缺少真实解码阶段数据；请运行 scripts/build_vtm.sh 更新 VTM')
    result = {}
    shape = None
    for stage in expected:
        group = planes[stage]
        if sorted(group) not in ([0], [0, 1, 2]):
            raise ValueError('解码阶段分量不完整')
        arrays = tuple(group[c] for c in sorted(group))
        if stage in ('prediction', 'residual'):
            if any(not coverage[(stage, c)].all() for c in group):
                raise ValueError('该工具组合的预测/残差覆盖不完整，已拒绝显示')
            for plane in arrays:
                plane.flags.writeable = False
        signature = (tuple(p.shape for p in arrays), depths[stage])
        if shape is not None and shape != signature:
            raise ValueError('解码阶段尺寸不一致')
        shape = signature
        h, w = arrays[0].shape
        # Pixel format is filled from the verified final decoder output by the session.
        result[stage] = DecodedFrame(decode_order=number, availability=AvailabilityState.AVAILABLE,
            width=w, height=h, bit_depth=depths[stage], planes=arrays, source=SourceKind.VTM_TRACE,
            sample_domain=stage if stage in ('prediction', 'residual') else 'reconstruction')
    if signals:
        maximum = (1 << result['reconstruction'].bit_depth) - 1
        if any(not np.array_equal(np.clip(p.astype(np.int32) + r, 0, maximum), target)
               for p, r, target in zip(result['prediction'].planes, result['residual'].planes,
                                        result['reconstruction'].planes)):
            raise ValueError('预测 + 残差与重建不一致，该工具组合暂不可用')
    return result


def decode_stages(es_path, number, poc, *, signals=False, cancel=None, decoder=None, diagnostics=None):
    from video_analyzer.adapters.vtm.readiness import supports_stage_stop
    decoder = decoder or find_decoder()
    bounded = supports_stage_stop(decoder, cancel=cancel)
    with tempfile.TemporaryDirectory(prefix='va-stages-') as directory:
        path = Path(directory) / 'stages.txt'
        # va_frame is the native decode ordinal, independent of POC resets or B ordering.
        channels = 'D_VA_STAGE,D_VA_SIGNALS' if signals else 'D_VA_STAGE'
        if bounded:
            channels += ',D_VA_COMPLETE'
        argv = [str(decoder), '-b', str(es_path), '-o', os.devnull,
                f'--TraceFile={path}', f'--TraceRule={channels}:va_frame=={number}']
        if bounded:
            argv.append(f'--VAStopAfterFrame={number}')
        result = run(argv, cancel=cancel, timeout=120)
        snapshots = parse_snapshots(path, number, poc, signals=signals, cancel=cancel, require_complete=bounded)
        endpoint = None
        if bounded:
            stops = re.findall(r'^VA_STOP frame=(\d+) poc=(-?\d+) completed=(\d+)\s*$', result.stdout, re.MULTILINE)
            if len(stops) != 1 or tuple(map(int, stops[0][:2])) != (number, poc):
                raise ValueError('原生停止终点与请求不一致')
            endpoint = dict(frame=number, poc=poc, completed_frames=int(stops[0][2]))
        if cancel:
            cancel.raise_if_cancelled()
        if diagnostics is not None:
            diagnostics.update(bounded=bounded, complete=bounded, endpoint=endpoint)
        return snapshots
