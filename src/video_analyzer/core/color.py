"""无 Qt 的显示转换，原始解码平面和数值始终保持不变。"""
from __future__ import annotations

import numpy as np

COMPONENTS = ('YUV', 'Y', 'U', 'V')
MATRICES = ('bt601', 'bt709', 'bt2020', 'yuv-as-rgb', 'yuv-as-bgr')


def _expand(plane, height, width):
    ph, pw = plane.shape
    return np.repeat(np.repeat(plane, (height + ph - 1) // ph, axis=0),
                     (width + pw - 1) // pw, axis=1)[:height, :width]


def frame_to_rgb(frame, *, component='YUV', matrix='bt601', full_range=False):
    """显示分量按完整采样范围归一化；YUV 默认沿用 BT.601 有限范围转换。"""
    if component not in COMPONENTS or matrix not in MATRICES:
        raise ValueError('不支持的分量或色彩转换选项')
    if not frame.ok:
        raise ValueError('解码帧不可用，不能生成显示图像')
    h, w = frame.planes[0].shape
    if getattr(frame, 'sample_domain', '') == 'residual':
        index = 0 if component == 'YUV' else COMPONENTS.index(component) - 1
        if index >= len(frame.planes):
            raise ValueError(f'当前图像没有 {component} 分量')
        plane = _expand(frame.planes[index], h, w).astype(np.float32)
        gray = np.clip(np.rint(128 + plane * (127 / ((1 << frame.bit_depth) - 1))), 0, 255).astype(np.uint8)
        return np.repeat(gray[:, :, None], 3, axis=2)
    shift = max(0, frame.bit_depth - 8)
    if component != 'YUV':
        index = COMPONENTS.index(component) - 1
        if index >= len(frame.planes):
            raise ValueError(f'当前图像没有 {component} 分量')
        plane = _expand(frame.planes[index], h, w).astype(np.int32) >> shift
        gray = np.clip(plane, 0, 255).astype(np.uint8)
        return np.repeat(gray[:, :, None], 3, axis=2)
    y = frame.planes[0].astype(np.int32) >> shift
    if len(frame.planes) < 3:
        gray = np.clip(y, 0, 255).astype(np.uint8)
        return np.repeat(gray[:, :, None], 3, axis=2)
    u = _expand(frame.planes[1], h, w).astype(np.int32) >> shift
    v = _expand(frame.planes[2], h, w).astype(np.int32) >> shift
    if matrix in ('yuv-as-rgb', 'yuv-as-bgr'):
        channels = (y, u, v) if matrix == 'yuv-as-rgb' else (v, u, y)
        return np.clip(np.dstack(channels), 0, 255).astype(np.uint8)
    u, v = u - 128, v - 128
    if matrix == 'bt601' and not full_range:
        # Keep the established integer conversion bit-exact for existing exports.
        c = (y - 16) * 298
        channels = ((c + 409 * v + 128) >> 8,
                    (c - 100 * u - 208 * v + 128) >> 8,
                    (c + 516 * u + 128) >> 8)
    else:
        kr, kb = {'bt601': (.299, .114), 'bt709': (.2126, .0722),
                  'bt2020': (.2627, .0593)}[matrix]
        kg = 1 - kr - kb
        yy, uu, vv = y.astype(np.float32), u.astype(np.float32), v.astype(np.float32)
        if not full_range:
            yy = (yy - 16) * (255 / 219)
            uu *= 255 / 224
            vv *= 255 / 224
        channels = (yy + 2 * (1 - kr) * vv,
                    yy - 2 * kb * (1 - kb) / kg * uu - 2 * kr * (1 - kr) / kg * vv,
                    yy + 2 * (1 - kb) * uu)
    # Clamp before interleaving, avoiding two full-frame int/float RGB scratch arrays.
    return np.dstack([np.clip(channel, 0, 255).astype(np.uint8) for channel in channels])
