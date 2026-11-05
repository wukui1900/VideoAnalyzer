"""真实 YUV 参考比较；单帧有界读取，保留高位深样本，指标由样本直接计算。"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import math
import numpy as np

from video_analyzer.models.enums import SourceKind


def raw_format(frame):
    return frame.width, frame.height, frame.bit_depth, tuple(p.shape for p in frame.planes)


def read_reference_frame(path: Path, template, number: int, *, layout='planar', cancel=None):
    if not template.ok or number < 0:
        raise ValueError('参考帧序号或解码帧不可用；请检查帧偏移')
    if layout not in ('planar', 'nv12'):
        raise ValueError('仅支持 planar 或 NV12 原始参考文件')
    if layout == 'nv12' and (template.bit_depth != 8 or len(template.planes) != 3
            or template.planes[1].shape != ((template.height + 1) // 2, (template.width + 1) // 2)):
        raise ValueError('NV12 仅适用于 8 位 4:2:0；高位深请使用小端 planar')
    dtype = np.dtype('u1' if template.bit_depth <= 8 else '<u2')
    sizes = [int(plane.size) for plane in template.planes]
    frame_bytes = sum(sizes) * dtype.itemsize
    if cancel is not None:
        cancel.raise_if_cancelled()
    with Path(path).open('rb') as stream:
        stream.seek(0, 2)
        size = stream.tell()
        if not frame_bytes or size % frame_bytes:
            raise ValueError('参考 YUV 文件不含完整帧，或尺寸/位深/布局不匹配')
        if number >= size // frame_bytes:
            raise ValueError(f'参考帧 {number} 超出文件范围（共 {size // frame_bytes} 帧）')
        stream.seek(number * frame_bytes)
        data = stream.read(frame_bytes)
    if len(data) != frame_bytes:
        raise ValueError('参考文件读取过程中发生变化或截断')
    if cancel is not None:
        cancel.raise_if_cancelled()
    values = np.frombuffer(data, dtype=dtype)
    if template.bit_depth > 8 and np.any(values > (1 << template.bit_depth) - 1):
        raise ValueError('参考样本超出声明位深；本入口要求低位对齐，不支持归一化到 16 位的样本')
    if layout == 'nv12':
        y = values[:sizes[0]].reshape(template.planes[0].shape)
        uv = values[sizes[0]:].reshape(*template.planes[1].shape, 2)
        planes = (y, uv[:, :, 0], uv[:, :, 1])
    else:
        planes = []
        offset = 0
        for plane, size in zip(template.planes, sizes):
            planes.append(values[offset:offset + size].reshape(plane.shape))
            offset += size
        planes = tuple(planes)
    return template.model_copy(update={'planes': planes, 'source': SourceKind.INTERNAL})


@dataclass(frozen=True)
class PlaneComparison:
    component: str
    sample_count: int
    mismatches: int
    mse: float
    psnr_db: float | None
    exact: bool
    first_difference: dict | None


def compare_frames(actual, reference):
    if not actual.ok or not reference.ok:
        raise ValueError('比较双方必须有真实解码/参考样本')
    if actual.bit_depth != reference.bit_depth or len(actual.planes) != len(reference.planes):
        raise ValueError('比较双方的位深或平面数量不一致')
    results = []
    peak = (1 << actual.bit_depth) - 1
    for name, a, b in zip(('Y', 'U', 'V'), actual.planes, reference.planes):
        if a.shape != b.shape:
            raise ValueError('比较双方的平面尺寸不一致')
        delta = np.subtract(b, a, dtype=np.float64)
        mismatch = delta != 0
        count = int(np.count_nonzero(mismatch))
        # Dot reduction avoids allocating a second full UHD float64 plane.
        mse = float(np.einsum('ij,ij->', delta, delta, dtype=np.float64) / delta.size)
        first = None
        if count:
            index = int(np.argmax(mismatch))
            y, x = divmod(index, a.shape[1])
            first = dict(x=x, y=y, actual=int(a[y, x]), reference=int(b[y, x]))
        results.append(PlaneComparison(name, a.size, count, mse,
                       10 * math.log10(peak * peak / mse) if mse else None,
                       not count, first))
    return results


def comparison_dict(actual, reference):
    planes = compare_frames(actual, reference)
    return dict(frame=actual.decode_order, exact=all(p.exact for p in planes),
                source=SourceKind.INTERNAL.value, actual_source=actual.source.value,
                reference_source=reference.source.value, bit_depth=actual.bit_depth,
                planes=[asdict(p) for p in planes],
                note='exact 时 psnr_db=null 表示无穷大；坐标使用所对应的原始分量采样网格')


def difference_rgb(actual, reference, *, component='Y', gain=4):
    from video_analyzer.core.color import _expand
    if component not in ('Y', 'U', 'V') or not 1 <= gain <= 64:
        raise ValueError('差分分量或增益无效')
    index = ('Y', 'U', 'V').index(component)
    if index >= len(actual.planes) or index >= len(reference.planes):
        raise ValueError('所选差分分量不可用')
    a, b = actual.planes[index], reference.planes[index]
    if a.shape != b.shape or actual.bit_depth != reference.bit_depth:
        raise ValueError('差分双方格式不匹配')
    delta = np.subtract(b, a, dtype=np.float32)
    gray = np.clip(128 + delta * gain * 255 / ((1 << actual.bit_depth) - 1), 0, 255).astype(np.uint8)
    gray = _expand(gray, actual.height, actual.width)
    return np.repeat(gray[:, :, None], 3, axis=2)


def compare_session_frame(session, path, frame_no, *, layout='planar', order='display', offset=0,
                           expected_format=None, cancel=None):
    if order not in ('display', 'decode'):
        raise ValueError('参考顺序必须为 display 或 decode')
    actual = session.frame(frame_no, cancel=cancel)
    if not actual.ok:
        raise ValueError(actual.error_zh or '解码帧不可用')
    if expected_format is not None and raw_format(actual) != expected_format:
        raise ValueError('码流格式中途改变，无法按同一固定格式参考文件对齐')
    entry = session.require_index().entry(frame_no)
    number = frame_no if order == 'decode' else entry.display_order if entry is not None else None
    if number is None:
        raise ValueError('无法确定显示顺序，请先完成完整分析或明确选择解码顺序')
    reference = read_reference_frame(Path(path), actual, number - offset, layout=layout, cancel=cancel)
    result = comparison_dict(actual, reference)
    result.update(reference=str(path), reference_frame=number - offset, order=order, layout=layout)
    return actual, reference, result
