"""当前帧 PNG 导出（T110、FR-039）。

导出解码图 + 叠加层的合成结果。

**不依赖 Qt** —— 用 numpy 合成后经 PNG 编码写出，
这样 CLI（无 GUI 环境）也能导出（章程 V.1）。
"""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import numpy as np

from video_analyzer.core.lifetime import session_operation
from video_analyzer.models.blocks import Arrow, BlockOverlay, BorderPath, FilledRect, LineSegment, Dot, ReferenceLabel
from video_analyzer.models import palette
from video_analyzer.models.frame import DecodedFrame
from video_analyzer.models.enums import OverlayKind


def frame_to_rgb(frame: DecodedFrame) -> np.ndarray:
    """导出与默认画面共用 BT.601 有限范围转换，不依赖 Qt。"""
    from video_analyzer.core.color import frame_to_rgb as convert
    if not frame.planes:
        return np.zeros((1, 1, 3), dtype=np.uint8)
    return convert(frame)


def compose(
    frame: DecodedFrame, overlays: list[BlockOverlay] | None = None,
    *, component='YUV', matrix='bt601', full_range=False,
) -> np.ndarray:
    """合成帧与叠加层，返回 RGB 数组。"""
    from video_analyzer.core.color import frame_to_rgb as convert
    rgb = convert(frame, component=component, matrix=matrix, full_range=full_range).copy()
    if not overlays:
        return rgb

    h, w = rgb.shape[:2]
    for overlay in overlays:
        if not overlay.ok:
            continue
        if overlay.kind == OverlayKind.MB_PARTITION:
            from video_analyzer.core.partition_geometry import partition_edges
            for (rgba, opacity, dashed), edges in partition_edges(overlay):
                for (x0, y0), (x1, y1) in edges:
                    _draw_line(rgb, x0, y0, x1, y1, rgba, opacity, w, h,
                               style='partition_dash' if dashed else 'partition')
            continue
        for prim in overlay.primitives:
            if isinstance(prim, FilledRect):
                _blend_rect(rgb, prim, overlay.opacity, w, h)
            elif isinstance(prim, Arrow):
                _draw_line(
                    rgb, prim.x0, prim.y0, prim.x1, prim.y1,
                    prim.rgba, overlay.opacity, w, h,
                )
            elif isinstance(prim, LineSegment):
                _draw_line(rgb, prim.x0, prim.y0, prim.x1, prim.y1, prim.rgba,
                           overlay.opacity, w, h, style=prim.style)
            elif isinstance(prim, Dot):
                _draw_dot(rgb, prim, overlay.opacity, w, h)
            elif isinstance(prim, ReferenceLabel):
                _draw_reference(rgb, prim, overlay.opacity, w, h)
            elif isinstance(prim, BorderPath):
                pts = prim.points
                for i in range(len(pts) - 1):
                    _draw_line(
                        rgb, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                        prim.rgba, overlay.opacity, w, h,
                    )
    return rgb


def _blend_rect(rgb, rect: FilledRect, opacity: float, w: int, h: int) -> None:
    x0, y0 = max(0, rect.x), max(0, rect.y)
    x1 = min(w, rect.x + rect.width)
    y1 = min(h, rect.y + rect.height)
    if x1 <= x0 or y1 <= y0:
        return
    r, g, b, a = rect.rgba
    alpha = (a / 255.0) * opacity
    if alpha <= 0:
        return
    region = rgb[y0:y1, x0:x1].astype(np.float32)
    src = np.array([r, g, b], dtype=np.float32)
    rgb[y0:y1, x0:x1] = np.clip(
        src * alpha + region * (1 - alpha), 0, 255
    ).astype(np.uint8)


def _draw_line(rgb, x0, y0, x1, y1, rgba, opacity, w, h, *, style="solid") -> None:
    """画线（简易 DDA）。CLI 导出用，不追求抗锯齿。"""
    r, g, b, a = rgba
    alpha = (a / 255.0) * opacity
    steps = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    if steps <= 0:
        return
    xs = np.linspace(x0, x1, steps).astype(np.int32)
    ys = np.linspace(y0, y1, steps).astype(np.int32)
    valid = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    if style == 'dash':
        valid &= np.arange(steps) % 6 < 4
    elif style == 'dot':
        valid &= np.arange(steps) % 3 == 0
    elif style in ('partition', 'partition_dash'):
        bright, dark, gap = palette.partition_stroke_pattern(style == 'partition_dash')
        phase = np.arange(steps) % (bright+dark+gap)
        valid &= phase < bright+dark
    xs, ys = xs[valid], ys[valid]
    if not len(xs):
        return
    src = np.array([r, g, b], dtype=np.float32)
    if style in ('partition', 'partition_dash'):
        src = np.where((phase[valid] < bright)[:, None], src,
                       np.array(palette.PARTITION_DARK_COLOR[:3], dtype=np.float32))
    old = rgb[ys, xs].astype(np.float32)
    rgb[ys, xs] = np.clip(src * alpha + old * (1 - alpha), 0, 255).astype(np.uint8)


def _draw_dot(rgb, dot, opacity, w, h):
    import math
    x0, x1 = max(0, math.floor(dot.x-dot.radius)), min(w, math.ceil(dot.x+dot.radius)+1)
    y0, y1 = max(0, math.floor(dot.y-dot.radius)), min(h, math.ceil(dot.y+dot.radius)+1)
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    mask = (xx-dot.x)**2 + (yy-dot.y)**2 <= dot.radius**2
    region = rgb[y0:y1, x0:x1]
    for color, half in ((dot.rgba, xx <= dot.x if dot.secondary_rgba else mask),
                        (dot.secondary_rgba, xx > dot.x)):
        if color is None:
            continue
        selected = mask & half
        alpha = color[3] / 255 * opacity
        region[selected] = np.clip(np.array(color[:3])*alpha + region[selected]*(1-alpha), 0, 255).astype(np.uint8)


# Tiny native-pixel glyphs keep PNG exports independent of Qt/font availability.
_GLYPHS = dict(zip('0123456789-/', (
    ('111','101','101','101','111'), ('010','110','010','010','111'),
    ('111','001','111','100','111'), ('111','001','111','001','111'),
    ('101','101','111','001','001'), ('111','100','111','001','111'),
    ('111','100','111','101','111'), ('111','001','010','010','010'),
    ('111','101','111','101','111'), ('111','101','111','001','111'),
    ('000','000','111','000','000'), ('001','001','010','100','100'))))


def _draw_reference(rgb, label, opacity, w, h):
    tokens = ((str(label.l0) if label.l0 is not None else '-', palette.REF_L0_COLOR),
              ('/', (255,255,255,255)),
              (str(label.l1) if label.l1 is not None else '-', palette.REF_L1_COLOR))
    width = sum(len(text) for text, _ in tokens)*4-1
    if label.width < width+2 or label.height < 7:
        return
    x = label.x + (label.width-width)//2
    y = label.y + (label.height-5)//2
    _blend_rect(rgb, FilledRect(x=x-1, y=y-1, width=width+2, height=7,
                               rgba=(12,18,26,195)), opacity, w, h)
    for text, color in tokens:
        for char in text:
            for row, bits in enumerate(_GLYPHS[char]):
                for col, bit in enumerate(bits):
                    px, py = x+col, y+row
                    if bit == '1' and 0 <= px < w and 0 <= py < h:
                        alpha = color[3]/255*opacity
                        rgb[py,px] = np.clip(np.array(color[:3])*alpha + rgb[py,px]*(1-alpha), 0, 255).astype(np.uint8)
            x += 4


def write_png(rgb: np.ndarray, out_path: Path, *, metadata=None) -> Path:
    """写 PNG。自己实现编码以避免引入 Pillow 依赖。"""
    h, w = rgb.shape[:2]
    raw = bytearray()
    for y in range(h):
        raw.append(0)  # filter type 0 (None)
        raw.extend(rgb[y].tobytes())

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)  # 8-bit RGB
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + (chunk(b"tEXt", b"VideoAnalyzer\x00" + json.dumps(metadata, ensure_ascii=True).encode("ascii")) if metadata is not None else b"")
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(png)
    return out_path


def export_frame_png(
    frame: DecodedFrame,
    out_path: Path,
    overlays: list[BlockOverlay] | None = None,
    *, component='YUV', matrix='bt601', full_range=False, metadata=None,
) -> Path:
    """导出单帧（含叠加层）为 PNG。"""
    if not frame.ok:
        raise ValueError(f"该帧不可用：{frame.error_zh}")
    return write_png(compose(frame, overlays, component=component, matrix=matrix,
                             full_range=full_range), out_path, metadata=metadata)


@session_operation
def export_session_frame_png(session, frame_no, out_path, *, kinds=(),
                             chroma=False, opacity=0.6, component='YUV',
                             matrix='bt601', full_range=False, stage='final', quantizer_style=None, cancel=None):
    """后台导出入口：所有视图选项均为调用时快照，使用正确的几何/色度通道。"""
    from video_analyzer.core.overlay_builder import build_overlay

    if cancel is not None:
        cancel.raise_if_cancelled()
    frame = (session.frame(frame_no, cancel=cancel) if stage == 'final' else
             session.stage_frame(frame_no, stage, cancel=cancel))
    if not frame.ok:
        raise ValueError(f"该帧不可用：{frame.error_zh}")
    overlays = []
    for kind in kinds:
        if cancel is not None:
            cancel.raise_if_cancelled()
        blocks = (session.chroma_blocks(frame_no, cancel=cancel) if chroma else
                  session.blocks_for_overlay(frame_no, kind, cancel=cancel))
        overlay = build_overlay(kind, blocks, opacity=opacity, quantizer_style=quantizer_style, cancel=cancel)
        if not overlay.ok:
            raise ValueError(f"所选叠加层不可用：{overlay.unavailable_reason_zh}")
        overlays.append(overlay)
    if cancel is not None:
        cancel.raise_if_cancelled()
    metadata = None
    if quantizer_style is not None:
        metadata = dict(version=1, decode_order=frame_no, stage=stage,
                        component=component, matrix=matrix, full_range=full_range,
                        quantizer_style=quantizer_style.to_dict(),
                        legends=[o.legend.model_dump(mode='json') for o in overlays])
    return export_frame_png(frame, out_path, overlays, component=component,
                            matrix=matrix, full_range=full_range, metadata=metadata)
