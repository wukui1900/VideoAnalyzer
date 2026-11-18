"""叠加层构造（T089/T090、FR-027/029）。

``BlockInfo[]`` → ``BlockOverlay``（通用图元 + 图例）。
**与具体标准解耦**（跨版本不变量 4）—— 后续标准只需产出 BlockInfo，
本模块不用改。

配色取自 ``models/palette``。
配色放 models 而非 gui，是因为 export/ 也要用它（章程 V.1 单向依赖）。
"""

from __future__ import annotations

import numpy as np
from pydantic import TypeAdapter

from video_analyzer.models import palette
from video_analyzer.models.blocks import (
    Arrow,
    BlockInfo,
    BlockInfoSet,
    BlockOverlay,
    BorderPath,
    ColorMapSpec,
    ControlPoints,
    Dot,
    ReferenceLabel,
    FilledPolygon,
    FilledRect,
    LegendEntry,
    LineSegment,
    OverlayLegend,
    OverlayPrimitive,
)
from video_analyzer.models.enums import MbType, OverlayKind, QpGranularity, SourceKind

MV_MIN_PIXELS = 0.5
"""小于此像素位移的 MV 不画箭头 —— 零矢量画出来是一片噪点。"""

_RECTANGLES = TypeAdapter(list[FilledRect])

_MB_TYPES = list(MbType)
"""`mb_type` 列存的是索引，此表反查 —— 顺序须与 `block_array` 一致。"""


def _columns(blocks: BlockInfoSet, *names: str):
    """按列批量取字段，产出 Python 标量的元组序列。

    热路径优化（v0.6）：叠加层构造只用少数标量字段，
    而 `BlockInfo` 视图要装配全部字段 —— UHD 一帧 32400 块时
    逐块构造实测让耗时涨 37%（200→275ms）。

    没有数组存储时（理论上不该发生）退化为逐块取属性，
    保证行为一致而非报错。
    """
    array = getattr(blocks.blocks, "array", None)
    if array is None:
        return [
            tuple(getattr(b, n) for n in names) for b in blocks.blocks
        ]
    # 可空字段在数组里存哨兵值，须还原成 None ——
    # 不还原会让 QP 热力图给「QP 不可得」的块涂上 -32768 对应的颜色
    from video_analyzer.models.block_array import NULLABLE_FIELDS, NULL_INT

    cols = []
    for n in names:
        raw = array.column(n).tolist()
        if n in NULLABLE_FIELDS:
            raw = [None if v == NULL_INT else v for v in raw]
        cols.append(raw)
    return zip(*cols)


def empty_overlay_reason(kind):
    if kind == OverlayKind.REFERENCE_INDEX:
        return '当前帧无可用引用索引（可能为全帧内或后端未导出）；不从 POC 推测索引'
    if kind == OverlayKind.SIMPLE_MOTION:
        return '当前帧未导出可绘制的帧内类型或 MV；缺失 MV 不按零矢量显示'
    return '当前帧没有可绘制数据（例如零矢量或帧内块）'


def build_overlay(
    kind: OverlayKind, blocks: BlockInfoSet, *, opacity: float = 0.6, quantizer_style=None, cancel=None
) -> BlockOverlay:
    """构造指定类型的叠加层。

    数据不可用时返回带 unavailable 状态的空叠加层 ——
    **不画任何图元**（FR-031、章程 I.1）。
    """
    if not blocks.ok:
        return BlockOverlay(
            kind=kind,
            frame_decode_order=blocks.frame_decode_order,
            primitives=(),
            legend=OverlayLegend(title_zh=palette.OVERLAY_LABELS[kind]),
            availability=blocks.availability,
            unavailable_reason_zh=blocks.unavailable_reason_zh,
            opacity=opacity,
        )

    builder = {
        OverlayKind.MB_TYPE: _build_mb_type,
        OverlayKind.QP_HEATMAP: _build_qp_heatmap,
        OverlayKind.MOTION_VECTOR: _build_motion_vectors,
        OverlayKind.SIMPLE_MOTION: _build_simple_motion,
        OverlayKind.REFERENCE_INDEX: _build_reference_indices,
        OverlayKind.MB_PARTITION: _build_partitions,
        OverlayKind.SLICE_BOUNDARY: _build_slice_boundary,
        OverlayKind.GEO_PARTITION: _build_geo_partition,
        OverlayKind.AFFINE_CONTROL: _build_affine_control,
    }[kind]
    if kind == OverlayKind.QP_HEATMAP:
        primitives, legend = builder(blocks, quantizer_style)
    elif kind in (OverlayKind.MB_TYPE, OverlayKind.REFERENCE_INDEX, OverlayKind.SIMPLE_MOTION):
        primitives, legend = builder(blocks, cancel=cancel)
    else:
        primitives, legend = builder(blocks)

    return BlockOverlay(
        kind=kind,
        frame_decode_order=blocks.frame_decode_order,
        primitives=tuple(primitives),
        legend=legend,
        opacity=opacity,
    )


# ------------------------------------------------------------ 宏块类型


def _build_mb_type(blocks: BlockInfoSet, *, cancel=None):
    payload = []
    seen = set()
    array = blocks.blocks.array
    directions = np.zeros(len(blocks.blocks), dtype=np.uint8)
    owners = array.mv_column("block")
    lists = array.mv_column("list_idx")
    if len(owners):
        np.bitwise_or.at(directions, owners, 1 << lists)
    inter_dir = array.extra_value_column("InterDir") if blocks.source is SourceKind.VTM_TRACE else None
    if inter_dir is not None:
        known = (inter_dir >= 1) & (inter_dir <= 3)
        directions[known] = inter_dir[known]

    for i, (x, y, w, h, kind, skip) in enumerate(_columns(
        blocks, "x", "y", "width", "height", "mb_type", "is_skip"
    )):
        if cancel is not None and i % 256 == 0:
            cancel.raise_if_cancelled()
        mb_type = _MB_TYPES[kind]
        if skip == 1 or mb_type is MbType.SKIP:
            prediction = "skip"
        elif mb_type.is_intra:
            prediction = "intra"
        elif mb_type is MbType.UNKNOWN:
            prediction = "unknown"
        elif blocks.source is SourceKind.LIBAOM_INSPECT and mb_type is MbType.INTER_8X8:
            prediction = "bi"
        elif blocks.source is SourceKind.LIBAOM_INSPECT and mb_type is MbType.INTER_16X16:
            prediction = "uni"
        else:
            prediction = {1: "uni", 2: "uni", 3: "bi"}.get(int(directions[i]), "inter_unknown")
        rgba = palette.PREDICTION_COLORS[prediction][1]
        payload.append(dict(x=x, y=y, width=w, height=h, rgba=rgba))
        seen.add(prediction)

    legend = OverlayLegend(
        title_zh=palette.OVERLAY_LABELS[OverlayKind.MB_TYPE],
        entries=tuple(LegendEntry(label_zh=label, rgba=rgba)
                      for key, (label, rgba) in palette.PREDICTION_COLORS.items() if key in seen),
    )
    return _RECTANGLES.validate_python(payload), legend


# ------------------------------------------------------------ QP 热力图



def _build_qp_heatmap(blocks: BlockInfoSet, style=None):
    payload = []
    rows = [row for row in _columns(blocks, 'x', 'y', 'width', 'height', 'qp') if row[4] is not None]
    values = [row[4] for row in rows]
    minimum, maximum = palette.quantizer_range(blocks.source, values)
    if style is not None and style.locked:
        minimum, maximum = style.minimum, style.maximum
    colors = style.color_options() if style is not None else {}
    # 按列批量取（v0.6，理由见 `_columns`）
    for x, y, w, h, qp in rows:
        payload.append(dict(x=x, y=y, width=w, height=h,
                            rgba=palette.qp_color(qp, minimum=minimum, maximum=maximum, **colors)))

    subtitle = ""
    if values:
        subtitle = f"（实测 {min(values)}–{max(values)}）"
    array = blocks.blocks.array
    if len(rows) and list(QpGranularity).index(QpGranularity.SLICE) in array.column('qp_granularity'):
        subtitle += ' · 含切片级值（非块级测量）'
    if blocks.source == SourceKind.LIBAOM_INSPECT:
        subtitle += ' · AV1 q_index'
    legend = OverlayLegend(
        title_zh=f"{palette.OVERLAY_LABELS[OverlayKind.QP_HEATMAP]}{subtitle}",
        colormap=ColorMapSpec(min_value=minimum, max_value=maximum, **(colors or {"ramp_name": "heat"})),
    )
    return _RECTANGLES.validate_python(payload), legend


# ------------------------------------------------------------ 运动矢量


def _build_motion_vectors(blocks: BlockInfoSet):
    prims: list[OverlayPrimitive] = []
    has_l0 = has_l1 = False
    for b in blocks.blocks:
        for mv in b.motion_vectors:
            dx, dy = mv.pixel_dx, mv.pixel_dy
            if abs(dx) < MV_MIN_PIXELS and abs(dy) < MV_MIN_PIXELS:
                continue
            cx, cy = mv.center
            rgba = palette.MV_L0_COLOR if mv.list_idx == 0 else palette.MV_L1_COLOR
            if mv.list_idx == 0:
                has_l0 = True
            else:
                has_l1 = True
            prims.append(
                Arrow(x0=cx, y0=cy, x1=cx + dx, y1=cy + dy, rgba=rgba)
            )

    entries = []
    if has_l0:
        entries.append(LegendEntry(label_zh="前向 (List0)", rgba=palette.MV_L0_COLOR))
    if has_l1:
        entries.append(LegendEntry(label_zh="后向 (List1)", rgba=palette.MV_L1_COLOR))
    legend = OverlayLegend(
        title_zh=palette.OVERLAY_LABELS[OverlayKind.MOTION_VECTOR],
        entries=tuple(entries),
    )
    return prims, legend


def _build_reference_indices(blocks, *, cancel=None):
    groups = {}
    for number, block in enumerate(blocks.blocks):
        if cancel is not None and number % 128 == 0:
            cancel.raise_if_cancelled()
        if block.mb_type.is_intra:
            continue
        for mv in block.motion_vectors:
            values = groups.setdefault((mv.part_x, mv.part_y, mv.part_w, mv.part_h), [set(), set()])
            values[mv.list_idx].add(mv.ref_idx if mv.ref_idx is not None and mv.ref_idx >= 0 else None)
    primitives = []
    missing = conflicts = 0
    for number, ((x, y, width, height), lists) in enumerate(groups.items()):
        if cancel is not None and number % 256 == 0:
            cancel.raise_if_cancelled()
        indices = [next(iter(values)) if len(values) == 1 else None for values in lists]
        conflicts += sum(len(values) > 1 for values in lists)
        missing += all(value is None for value in indices)
        if any(value is not None for value in indices):
            primitives.append(ReferenceLabel(x=x, y=y, width=width, height=height,
                                             l0=indices[0], l1=indices[1]))
    title = palette.OVERLAY_LABELS[OverlayKind.REFERENCE_INDEX] + ' · 单列表缺失显示 —；双列表均缺失留空'
    if missing or conflicts:
        title += f' · 无可用索引分区 {missing} / 冲突列表 {conflicts}'
    return primitives, OverlayLegend(title_zh=title, entries=(
        LegendEntry(label_zh='L0（橙）', rgba=palette.REF_L0_COLOR),
        LegendEntry(label_zh='L1（紫）', rgba=palette.REF_L1_COLOR)))


def _build_simple_motion(blocks, *, cancel=None):
    primitives = []
    unknown = missing = 0
    for number, block in enumerate(blocks.blocks):
        if cancel is not None and number % 128 == 0:
            cancel.raise_if_cancelled()
        if block.mb_type.is_intra:
            primitives.append(Dot(x=block.x+block.width/2, y=block.y+block.height/2,
                                  rgba=palette.INTRA_DOT_COLOR))
            continue
        if not block.motion_vectors:
            missing += 1
        short = {}
        for mv in block.motion_vectors:
            color = palette.SIMPLE_L0_COLOR if mv.list_idx == 0 else palette.SIMPLE_L1_COLOR
            known = mv.ref_idx is not None and mv.ref_idx >= 0
            unknown += not known
            x, y = mv.center
            dx, dy = mv.pixel_dx, mv.pixel_dy
            if (dx*dx + dy*dy) ** .5 < MV_MIN_PIXELS:
                short.setdefault((x, y), set()).add(mv.list_idx)
            else:
                primitives.append(LineSegment(x0=x, y0=y, x1=x+dx, y1=y+dy,
                    rgba=color, style='dot' if not known else 'dash' if mv.ref_idx > 0 else 'solid'))
        for (x, y), lists in short.items():
            primitives.append(Dot(x=x, y=y,
                rgba=palette.SIMPLE_L0_COLOR if 0 in lists else palette.SIMPLE_L1_COLOR,
                secondary_rgba=palette.SIMPLE_L1_COLOR if len(lists) == 2 else None))
    title = palette.OVERLAY_LABELS[OverlayKind.SIMPLE_MOTION]
    if unknown or missing:
        title += f' · 未导出引用索引 MV {unknown} / 未导出 MV 块 {missing}'
    return primitives, OverlayLegend(title_zh=title, entries=(
        LegendEntry(label_zh='帧内：绿色点', rgba=palette.INTRA_DOT_COLOR),
        LegendEntry(label_zh='L0：紫线 / 点', rgba=palette.SIMPLE_L0_COLOR),
        LegendEntry(label_zh='L1：橙线 / 点；双向短矢量：左右双色点', rgba=palette.SIMPLE_L1_COLOR),
        LegendEntry(label_zh='线型：实线 ref_idx=0；虚线 ref_idx>0；点线 索引未导出（短/零矢量点不编码索引）', rgba=palette.SIMPLE_L1_COLOR)))


# --------------------------------------------- VVC 新图元（v0.4 P7）


def _build_geo_partition(blocks: BlockInfoSet):
    """GPM 的几何划分：两片各自填色 + 划分线。

    本模块仍与标准解耦 —— 读的是 `BlockInfo.geo_partitions`，
    不知道数据来自 VTM。非 GPM 的块自然不产图元
    （其余三个标准的 BlockInfo 该字段恒为空）。
    """
    prims: list[OverlayPrimitive] = []
    n_cu = 0
    has_line = False

    for b in blocks.blocks:
        if not b.geo_partitions:
            continue
        n_cu += 1
        for idx, gp in enumerate(b.geo_partitions):
            if len(gp.polygon) >= 3:
                prims.append(
                    FilledPolygon(
                        points=gp.polygon,
                        rgba=palette.GEO_PARTITION_COLORS[
                            idx % len(palette.GEO_PARTITION_COLORS)
                        ],
                    )
                )
            if gp.has_line:
                has_line = True
                prims.append(
                    LineSegment(
                        x0=gp.line_x0, y0=gp.line_y0,
                        x1=gp.line_x1, y1=gp.line_y1,
                        rgba=palette.GEO_LINE_COLOR,
                        line_width=1.5,
                    )
                )

    entries = [
        LegendEntry(label_zh=f"分区 {i}", rgba=c)
        for i, c in enumerate(palette.GEO_PARTITION_COLORS)
    ] if n_cu else []
    if has_line:
        entries.append(
            LegendEntry(label_zh="划分线", rgba=palette.GEO_LINE_COLOR)
        )

    title = palette.OVERLAY_LABELS[OverlayKind.GEO_PARTITION]
    suffix = f"（{n_cu} 个 CU）" if n_cu else "（本帧无 GPM 块）"
    return prims, OverlayLegend(
        title_zh=f"{title}{suffix}", entries=tuple(entries)
    )


def _build_affine_control(blocks: BlockInfoSet):
    """仿射控制点：从各角点画出该点的 MV。

    控制点顺序是左上、右上、左下（VTM 的写出顺序），故第 i 个点
    的锚位置按此映射。**不画第四角** —— 那个点不是控制点，
    画上去会让用户以为有四个。
    """
    prims: list[OverlayPrimitive] = []
    n_cu = 0

    for b in blocks.blocks:
        if not b.affine_mvs:
            continue
        n_cu += 1
        for am in b.affine_mvs:
            corners = (
                (am.block_x, am.block_y),
                (am.block_x + am.block_w, am.block_y),
                (am.block_x, am.block_y + am.block_h),
            )
            # ControlPoints 的每项是 (x, y, dx, dy)，dx/dy 是**位移**
            # 而非终点 —— 渲染层画 (x,y)→(x+dx,y+dy) 并在 (x,y) 点圆。
            # 一个图元画完三个点，不再叠 Arrow（那会重复画同一条线）。
            prims.append(
                ControlPoints(
                    points=tuple(
                        (
                            cx, cy,
                            round(mvx / palette.MV_SCALE_FACTOR),
                            round(mvy / palette.MV_SCALE_FACTOR),
                        )
                        for (cx, cy), (mvx, mvy) in zip(
                            corners, am.control_points
                        )
                    ),
                    rgba=palette.AFFINE_CONTROL_COLOR,
                )
            )

    entries = (
        [LegendEntry(label_zh="控制点 MV", rgba=palette.AFFINE_CONTROL_COLOR)]
        if n_cu else []
    )
    title = palette.OVERLAY_LABELS[OverlayKind.AFFINE_CONTROL]
    suffix = f"（{n_cu} 个 CU）" if n_cu else "（本帧无仿射块）"
    return prims, OverlayLegend(
        title_zh=f"{title}{suffix}", entries=tuple(entries)
    )


# ------------------------------------------------------------ 划分与切片


def _partition_class(b: BlockInfo) -> int:
    """分区方式分类（用于着色）。"""
    parts = b.partitions or ()
    if not parts:
        mvs = b.motion_vectors
        if len(mvs) <= 1:
            return 0
        return 3
    smallest = min((p.width * p.height) for p in parts)
    if smallest >= 256:
        return 0
    if smallest >= 128:
        return 1
    if smallest >= 64:
        return 3
    return 4


def _build_partitions(blocks: BlockInfoSet):
    prims: list[OverlayPrimitive] = []
    array = getattr(blocks.blocks, 'array', None)
    for index, (x, y, width, height) in enumerate(_columns(blocks, 'x', 'y', 'width', 'height')):
        # 宏块边界
        prims.append(
            BorderPath(
                points=(
                    (x, y),
                    (x + width, y),
                    (x + width, y + height),
                    (x, y + height),
                    (x, y),
                ),
                rgba=palette.PARTITION_BORDER_COLOR,
                line_width=1.0,
            )
        )
        # 子分区边界（若有）
        parts = array.partitions_at(index) if array is not None else blocks.blocks[index].partitions
        for p in parts:
            if (p.x, p.y, p.width, p.height) == (x, y, width, height):
                continue
            prims.append(
                BorderPath(
                    points=(
                        (p.x, p.y),
                        (p.x + p.width, p.y),
                        (p.x + p.width, p.y + p.height),
                        (p.x, p.y + p.height),
                        (p.x, p.y),
                    ),
                    rgba=palette.SUBPARTITION_BORDER_COLOR,
                    line_width=1.0,
                    dashed=True,
                )
            )

    legend = OverlayLegend(
        title_zh=palette.OVERLAY_LABELS[OverlayKind.MB_PARTITION],
        entries=(
            LegendEntry(label_zh="块边界（黑色细线）", rgba=palette.PARTITION_BORDER_COLOR),
            LegendEntry(label_zh="子分区边界（虚线）", rgba=palette.SUBPARTITION_BORDER_COLOR),
        ),
    )
    return prims, legend


def _build_slice_boundary(blocks: BlockInfoSet):
    """切片边界：相邻宏块 slice_index 不同处画线。"""
    prims: list[OverlayPrimitive] = []
    by_pos = {(b.x // 16, b.y // 16): b for b in blocks.blocks}
    seen_slices: set[int] = set()

    for (mx, my), b in by_pos.items():
        if b.slice_index is None:
            continue
        seen_slices.add(b.slice_index)
        left = by_pos.get((mx - 1, my))
        top = by_pos.get((mx, my - 1))
        rgba = palette.SLICE_BOUNDARY_COLORS[
            b.slice_index % len(palette.SLICE_BOUNDARY_COLORS)
        ]
        strong = (rgba[0], rgba[1], rgba[2], 220)
        if left is not None and left.slice_index != b.slice_index:
            prims.append(
                BorderPath(
                    points=((b.x, b.y), (b.x, b.y + b.height)),
                    rgba=strong,
                    line_width=2.0,
                )
            )
        if top is not None and top.slice_index != b.slice_index:
            prims.append(
                BorderPath(
                    points=((b.x, b.y), (b.x + b.width, b.y)),
                    rgba=strong,
                    line_width=2.0,
                )
            )

    legend = OverlayLegend(
        title_zh=f"{palette.OVERLAY_LABELS[OverlayKind.SLICE_BOUNDARY]}"
        f"（{len(seen_slices)} 个切片）",
        entries=tuple(
            LegendEntry(
                label_zh=f"切片 {i}",
                rgba=palette.SLICE_BOUNDARY_COLORS[
                    i % len(palette.SLICE_BOUNDARY_COLORS)
                ],
            )
            for i in sorted(seen_slices)
        ),
    )
    return prims, legend
