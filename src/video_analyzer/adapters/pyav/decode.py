"""像素解码（PyAV 实现）。

替代 ``ffmpeg -vf select -f rawvideo`` 子进程。

会话持有 SequentialDecoder 以继续前向解码，缓存未命中的后退请求从头预滚。
裸流时间戳不能作为可靠访问点，因此此处尚未实现快速随机 seek。
独立 decode_range 兼容接口仍为一次性解码并在结束时关闭容器。
"""

from __future__ import annotations

from pathlib import Path
import re

import numpy as np

from video_analyzer.models.enums import AvailabilityState, SourceKind
from video_analyzer.models.frame import DecodedFrame

_SUPPORTED_FORMATS = {
    "yuv420p": 3,
    "yuv422p": 3,
    "yuv444p": 3,
    "gray": 1,
    "yuv420p10le": 3,
    "yuv422p10le": 3,
}

for _base in ('gray', 'yuv420p', 'yuv422p', 'yuv444p'):
    for _depth in (9, 10, 12, 14, 16):
        _SUPPORTED_FORMATS[f'{_base}{_depth}le'] = 1 if _base == 'gray' else 3


def supported_pixel_formats() -> frozenset[str]:
    return frozenset(_SUPPORTED_FORMATS)


def _planes_from_frame(frame, pix_fmt: str) -> tuple[np.ndarray, ...]:
    """从 PyAV VideoFrame 取各平面。

    ``to_ndarray`` 对 planar YUV 返回竖直堆叠的单数组，需按平面几何切开。
    直接读 frame.planes 更可靠 —— 但要处理 line stride 对齐。
    """
    arrays = []
    depth = 2 if pix_fmt.endswith("le") else 1
    dtype = np.uint16 if depth == 2 else np.uint8

    for i, plane in enumerate(frame.planes):
        buf = np.frombuffer(bytes(plane), dtype=np.uint8)
        h = plane.height
        stride = plane.line_size
        # 去掉行尾填充（stride 可能大于实际宽度）
        rows = buf[: h * stride].reshape(h, stride)
        width_bytes = plane.width * depth
        trimmed = rows[:, :width_bytes]
        if depth == 2:
            arrays.append(
                np.ascontiguousarray(trimmed).view(dtype).reshape(h, plane.width)
            )
        else:
            arrays.append(np.ascontiguousarray(trimmed))
    return tuple(arrays)


class SequentialDecoder:
    """One native decoder per session, forward continuation and safe rewind.

    Ordinals retain the existing backend's decoded-output ordering. Backward
    misses reopen and pre-roll from the beginning: ES timestamps are not a
    reliable random-access index. The session serializes calls and owns close().
    """
    def __init__(self, es_path: Path):
        self.path = Path(es_path)
        self._container = None
        self._frames = None
        self.position = 0

    @property
    def closed(self):
        return self._container is None

    def close(self):
        if self._container is not None:
            self._container.close()
        self._container = None
        self._frames = None
        self.position = 0

    def decode_range(self, *, start_frame, count, width, height,
                     pix_fmt='yuv420p', cancel=None):
        from video_analyzer.adapters.ffmpeg.runner import Cancelled
        if start_frame < 0 or count < 0:
            raise ValueError('start_frame and count must be nonnegative')
        if cancel is not None:
            cancel.raise_if_cancelled()
        if pix_fmt not in _SUPPORTED_FORMATS:
            return [DecodedFrame.failed(start_frame + i, f'暂不支持的像素格式：{pix_fmt}',
                    state=AvailabilityState.UNAVAILABLE_UNSUPPORTED) for i in range(count)]
        if not count:
            return []
        result = []
        error = '解码输出不完整（可能是流尾或损坏帧）'
        try:
            if start_frame < self.position:
                self.close()
            if self._container is None:
                import av
                self._container = av.open(str(self.path))
                stream = self._container.streams.video[0]
                stream.thread_type = 'AUTO'
                self._frames = iter(self._container.decode(stream))
            end = start_frame + count
            while self.position < end:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                native = next(self._frames)
                number = self.position
                self.position += 1
                if number >= start_frame:
                    result.append(_to_decoded(native, number, width, height, pix_fmt))
        except StopIteration:
            pass
        except Cancelled:
            self.close()
            raise
        except Exception as exc:
            self.close()
            error = f'解码失败：{exc}'
        while len(result) < count:
            result.append(DecodedFrame.failed(start_frame + len(result), error))
        return result


def decode_range(es_path: Path, *, start_frame: int, count: int,
                 width: int, height: int, pix_fmt: str = 'yuv420p', cancel=None):
    """Stateless compatibility API; sessions use SequentialDecoder directly."""
    decoder = SequentialDecoder(es_path)
    try:
        return decoder.decode_range(start_frame=start_frame, count=count,
            width=width, height=height, pix_fmt=pix_fmt, cancel=cancel)
    finally:
        decoder.close()


def _to_decoded(
    frame, decode_order: int, width: int, height: int, pix_fmt: str
) -> DecodedFrame:
    """VideoFrame → DecodedFrame。"""
    # 若解码出的格式与预期不同（如 SPS 声明 4:2:0 但实际 4:2:2），
    # 按实际格式记录 —— 不谎报（章程 I）
    actual_fmt = frame.format.name
    if actual_fmt not in _SUPPORTED_FORMATS:
        try:
            frame = frame.reformat(format=pix_fmt)
            actual_fmt = pix_fmt
        except Exception:  # noqa: BLE001
            return DecodedFrame.failed(
                decode_order,
                f"无法转换像素格式 {actual_fmt} → {pix_fmt}",
                state=AvailabilityState.UNAVAILABLE_UNSUPPORTED,
            )

    planes = _planes_from_frame(frame, actual_fmt)
    depth = int(re.search(r"(\d+)le$", actual_fmt).group(1)) if actual_fmt.endswith("le") else 8
    return DecodedFrame(
        decode_order=decode_order,
        availability=AvailabilityState.AVAILABLE,
        width=frame.width or width,
        height=frame.height or height,
        bit_depth=depth,
        pixel_format=actual_fmt,
        planes=planes,
        source=SourceKind.FFMPEG_DECODE,
    )
