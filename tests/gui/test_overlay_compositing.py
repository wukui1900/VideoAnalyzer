import pytest
pytest.importorskip('PySide6')
from video_analyzer.gui.views.overlay_layer import render_overlays
from video_analyzer.models.blocks import BlockOverlay, FilledRect, OverlayLegend
from video_analyzer.models.enums import OverlayKind


def layer(color):
    return BlockOverlay(kind=OverlayKind.QP_HEATMAP, frame_decode_order=0,
        opacity=1, legend=OverlayLegend(title_zh='test'), primitives=(
            FilledRect(x=0, y=0, width=2, height=2, rgba=color),))


def test_source_over_matches_analytic_reference(qapp):
    image = render_overlays([layer((255, 0, 0, 128)), layer((0, 0, 255, 128))], 3, 3)
    color = image.pixelColor(0, 0)
    # Straight RGBA: red=85, blue=170, alpha=192 (8-bit rounding).
    assert abs(color.red() - 85) <= 1
    assert abs(color.blue() - 170) <= 1
    assert abs(color.alpha() - 192) <= 1
    assert image.pixelColor(2, 2).alpha() == 0


def test_order_is_observable_and_single_layer_keeps_straight_color(qapp):
    red, blue = layer((255, 0, 0, 128)), layer((0, 0, 255, 128))
    assert render_overlays([red], 2, 2).pixelColor(0, 0).red() == 255
    assert render_overlays([blue, red], 2, 2).pixelColor(0, 0).red() > 160


def test_missing_backend_gives_explanation_instead_of_render_exception():
    from types import SimpleNamespace
    from video_analyzer.gui.rendering import build_overlay_image
    blocks = SimpleNamespace(ok=False, unavailable_reason_zh='missing backend')
    session = SimpleNamespace(blocks=lambda *a, **kw: blocks)
    _, image, reason, observed = build_overlay_image(session, 0, [OverlayKind.QP_HEATMAP], False, 0.6)
    assert image is None
    assert 'missing backend' in reason
    assert observed is blocks


def test_unsupported_layer_explains_failure_and_keeps_valid_layers(qapp):
    from types import SimpleNamespace
    from video_analyzer.gui.rendering import build_overlay_image
    from video_analyzer.models.blocks import BlockInfoSet, BlockInfo
    from video_analyzer.models.enums import AvailabilityState
    base = BlockInfoSet(frame_decode_order=0, availability=AvailabilityState.AVAILABLE,
        blocks=(BlockInfo(x=0, y=0, width=16, height=16),))
    unavailable = BlockInfoSet.unavailable(0, AvailabilityState.UNAVAILABLE_UNSUPPORTED,
                                           '该后端不提供几何划分')
    session = SimpleNamespace(blocks=lambda *a, **kw: base,
        blocks_for_overlay=lambda number, kind, **kw: unavailable if kind == OverlayKind.GEO_PARTITION else base,
        require_index=lambda: SimpleNamespace(entry=lambda number: object()),
        _dimensions=lambda entry: (16, 16))
    _, image, note, _ = build_overlay_image(session, 0,
        [OverlayKind.MB_PARTITION, OverlayKind.GEO_PARTITION], False, 0.6)
    assert image is not None
    assert '不提供几何划分' in note


def test_cached_arrow_pens_preserve_overlapping_alpha_and_style(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from video_analyzer.gui.views.overlay_layer import _draw_arrow
    from video_analyzer.models.blocks import Arrow

    arrows = (
        Arrow(x0=2, y0=2, x1=18, y1=17, rgba=(255, 80, 40, 160)),
        Arrow(x0=18, y0=2, x1=2, y1=17, rgba=(30, 120, 255, 128)),
        Arrow(x0=2, y0=2, x1=18, y1=17, rgba=(255, 80, 40, 160)),
    )
    overlays = [BlockOverlay(kind=OverlayKind.MOTION_VECTOR, frame_decode_order=0,
                            opacity=opacity, legend=OverlayLegend(title_zh='MV'), primitives=arrows)
                for opacity in (0.3, 0.8)]
    actual = render_overlays(overlays, 24, 24)
    reference = QImage(24, 24, QImage.Format.Format_ARGB32_Premultiplied)
    reference.fill(Qt.GlobalColor.transparent)
    painter = QPainter(reference)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for overlay in overlays:
        for arrow in arrows:
            _draw_arrow(painter, arrow, overlay.opacity)
    painter.end()
    assert actual == reference


def test_batched_arrow_strokes_preserve_geometry_and_source_over_alpha(qapp):
    from math import hypot
    from PySide6.QtCore import QLineF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen
    from video_analyzer.models.blocks import Arrow
    arrows = (Arrow(x0=2, y0=2, x1=18, y1=17, rgba=(255, 80, 40, 160)),
              Arrow(x0=18, y0=2, x1=2, y1=17, rgba=(30, 120, 255, 128)),
              Arrow(x0=4, y0=4, x1=4.5, y1=4, rgba=(255, 255, 255, 200)))
    overlay = BlockOverlay(kind=OverlayKind.MOTION_VECTOR, frame_decode_order=0,
        opacity=.6, legend=OverlayLegend(title_zh='MV'), primitives=arrows)
    actual = render_overlays([overlay], 24, 24)
    reference = QImage(24, 24, QImage.Format.Format_ARGB32_Premultiplied)
    reference.fill(Qt.GlobalColor.transparent)
    painter = QPainter(reference)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for arrow in arrows:
        pen = QPen(QColor(*arrow.rgba[:3], int(arrow.rgba[3]*.6)))
        pen.setWidthF(1)
        painter.setPen(pen)
        painter.drawLine(QLineF(arrow.x0, arrow.y0, arrow.x1, arrow.y1))
        dx, dy = arrow.x1-arrow.x0, arrow.y1-arrow.y0
        length = hypot(dx, dy)
        if length >= 1.5:
            ux, uy = dx/length, dy/length
            head = min(arrow.head_size, length*.3)
            for sine in (.5, -.5):
                bx = -ux*.8660254037844386 + uy*sine
                by = -uy*.8660254037844386 - ux*sine
                painter.drawLine(QLineF(arrow.x1, arrow.y1,
                                       arrow.x1+bx*head, arrow.y1+by*head))
    painter.end()
    assert actual == reference


@pytest.mark.parametrize('overlapping', [False, True])
@pytest.mark.parametrize('unique', [False, True])
def test_motion_templates_preserve_geometry_and_overlapping_alpha_order(qapp, overlapping, unique):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from video_analyzer.gui.views.overlay_layer import _draw_arrow
    from video_analyzer.models.blocks import Arrow
    count = 300 if unique else 128
    arrows = [Arrow(x0=index*16+8, y0=8, x1=index*16+11+(index*.25 if unique else 0), y1=6,
                    rgba=(255, 40, 20, 180) if index % 2 else (20, 60, 255, 128))
              for index in range(count)]
    if overlapping:
        arrows[1] = arrows[1].model_copy(update=dict(x0=8, x1=11))
    overlay = BlockOverlay(kind=OverlayKind.MOTION_VECTOR, frame_decode_order=0,
        opacity=.6, legend=OverlayLegend(title_zh='MV'), primitives=tuple(arrows))
    actual = render_overlays([overlay], count*16+100, 24)
    reference = QImage(count*16+100, 24, QImage.Format.Format_ARGB32_Premultiplied)
    reference.fill(Qt.GlobalColor.transparent)
    painter = QPainter(reference)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for arrow in arrows:
        _draw_arrow(painter, arrow, .6)
    painter.end()
    assert actual == reference
