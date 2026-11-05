"""Shared rendering pipeline for Widgets and Quick."""
from video_analyzer.gui.i18n import labels
from video_analyzer.models import palette
from video_analyzer.models.enums import OverlayKind
from video_analyzer.gui.views.overlay_layer import render_overlays


def build_overlay_image(session, frame_no, kinds, chroma, opacity, *, include_legends=False, base=None, cancel=None):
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
    from video_analyzer.core.overlay_builder import build_overlay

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
        overlay = build_overlay(k, blocks, opacity=opacity)
        overlays.append(overlay)
        layer_sources.append(blocks.source.value)
        title = palette.OVERLAY_LABELS[k]
        if not overlay.ok:
            notes.append(f'{title}：{overlay.unavailable_reason_zh}')
        elif not overlay.primitives:
            notes.append(f'{title}：当前帧未导出可绘制数据（可能为零矢量或帧内块）')
    if chroma and not len(base.blocks):
        notes = ['当前帧没有独立色度块数据；可切回亮度树查看共享划分']
    entry = session.require_index().entry(frame_no)
    width, height = session._dimensions(entry) if entry else (0, 0)
    image = render_overlays(overlays, width or 0, height or 0)
    if cancel is not None:
        cancel.raise_if_cancelled()
    result = (frame_no, image, '；'.join(notes), base)
    if include_legends:
        return (*result, tuple((o.kind, o.legend, o.ok, o.unavailable_reason_zh, bool(o.primitives), source)
                              for o, source in zip(overlays, layer_sources)))
    return result
