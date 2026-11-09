"""Shared rendering pipeline for Widgets and Quick."""
from video_analyzer.gui.i18n import labels
from video_analyzer.models import palette
from video_analyzer.models.enums import OverlayKind
from video_analyzer.gui.views.overlay_layer import render_overlays


def overlay_result_bytes(result):
    from video_analyzer.models.cache import block_set_sizeof
    image = result[1]
    size = (image.sizeInBytes() if image is not None else 0) + block_set_sizeof(result[3])
    if len(result) > 5 and result[5] is not None:
        size += result[5].nbytes
    return size


def build_overlay_image(session, frame_no, kinds, chroma, opacity, *, include_legends=False, base=None, screen_annotations=False, quantizer_style=None, cancel=None):
    """All worker inputs are snapshots; never read mutable window state."""
    if cancel is not None:
        cancel.raise_if_cancelled()

    # 分量切换：选了色度就整幅按色度树画（双树时两棵树几何不同，
    # 同屏叠会互相遮盖 —— plan 的风险表倾向分量切换而非同屏）
    if base is None:
        base = (session.chroma_blocks(frame_no, cancel=cancel) if chroma
                else session.blocks(frame_no, cancel=cancel))
    if not base.ok:
        return (
            frame_no,
            None,
            f"{labels.MSG['blocks_unavailable']}：{base.unavailable_reason_zh}",
            base,
        )
    from video_analyzer.core.overlay_builder import build_overlay, empty_overlay_reason

    overlays = []
    layer_sources = []
    notes = []
    for k in kinds:
        if cancel is not None:
            cancel.raise_if_cancelled()
        blocks = base
        if not chroma and k in (OverlayKind.GEO_PARTITION, OverlayKind.AFFINE_CONTROL):
            got = session.blocks_for_overlay(frame_no, k, cancel=cancel)
            blocks = got
        overlay = build_overlay(k, blocks, opacity=opacity, quantizer_style=quantizer_style, cancel=cancel)
        overlays.append(overlay)
        layer_sources.append(blocks.source.value)
        title = palette.OVERLAY_LABELS[k]
        if not overlay.ok:
            notes.append(f'{title}：{overlay.unavailable_reason_zh}')
        elif not overlay.primitives:
            notes.append(f'{title}：{empty_overlay_reason(k)}')
    if chroma and not len(base.blocks):
        notes = ['当前帧没有独立色度块数据；可切回亮度树查看共享划分']
    entry = session.require_index().entry(frame_no)
    width, height = session._dimensions(entry) if entry else (0, 0)
    annotations = None
    raster = overlays
    if screen_annotations:
        from video_analyzer.gui.views.block_annotations import BlockAnnotations, partition_paths, qp_cells
        paths = tuple(path for overlay in overlays if overlay.kind == OverlayKind.MB_PARTITION
                      for path in partition_paths(overlay, cancel=cancel))
        cells = qp_cells(base) if OverlayKind.QP_HEATMAP in kinds and opacity > 0 else None
        import numpy as np
        references = [(p.x, p.y, p.width, p.height,
                       p.l0 if p.l0 is not None else -1, p.l1 if p.l1 is not None else -1)
                      for overlay in overlays if overlay.kind == OverlayKind.REFERENCE_INDEX
                      for p in overlay.primitives]
        reference_cells = np.asarray(references, dtype=np.int64).reshape(-1, 6) if references else None
        if reference_cells is not None and cells is not None and len(cells):
            cells = None
            notes.append('QP 与引用数字同时启用时优先显示引用索引；QP 填色保留')
        annotations = BlockAnnotations(paths, cells, reference_cells, opacity)
        raster = [overlay for overlay in overlays if overlay.kind not in
                  (OverlayKind.MB_PARTITION, OverlayKind.REFERENCE_INDEX)]
    image = render_overlays(raster, width or 0, height or 0, cancel=cancel)
    if image is None and annotations is not None and (annotations.paths or annotations.references is not None) and width and height:
        # Keep the raster canvas geometry for a pure vector layer; lines live in
        # one cosmetic graphics item and never scale with the source pixels.
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
    if cancel is not None:
        cancel.raise_if_cancelled()
    result = (frame_no, image, '；'.join(notes), base)
    if include_legends:
        result = (*result, tuple((o.kind, o.legend, o.ok, o.unavailable_reason_zh, bool(o.primitives), source)
                                for o, source in zip(overlays, layer_sources)))
    if screen_annotations:
        return (*result, annotations)
    return result
