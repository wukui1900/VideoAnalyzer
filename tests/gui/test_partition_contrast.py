"""Contrast across backgrounds without widening small coding-block borders."""
import numpy as np
import pytest

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter

from video_analyzer.core.overlay_builder import build_overlay
from video_analyzer.gui.views.block_annotations import BlockAnnotations,paint_block_annotations,partition_paths
from video_analyzer.gui.views.overlay_layer import render_overlays
from video_analyzer.models.blocks import BlockInfo,BlockInfoSet,BlockOverlay,BorderPath,OverlayLegend
from video_analyzer.models.enums import AvailabilityState,OverlayKind
from video_analyzer.models import palette


def data():
    return BlockInfoSet(frame_decode_order=0,availability=AvailabilityState.AVAILABLE,
        blocks=(BlockInfo(x=0,y=0,width=16,height=64),BlockInfo(x=16,y=0,width=16,height=64)))


def render(opacity=.6,scale=1,background=None,dpr=1):
    image=QImage(512,512,QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent if background is None else background)
    overlay=build_overlay(OverlayKind.MB_PARTITION,data(),opacity=opacity)
    painter=QPainter(image);painter.scale(scale,scale)
    paint_block_annotations(painter,BlockAnnotations(partition_paths(overlay)),QRectF(0,0,32,64))
    painter.end()
    return image


@pytest.mark.parametrize('scale',[.5,1,2,8])
@pytest.mark.parametrize('opacity',[0,.3,.6,1])
def test_two_tones_have_no_gaps_halo_or_double_alpha(qapp,scale,opacity):
    image=render(opacity,scale)
    for y in range(2,round(60*scale)):
        row=[image.pixelColor(x,y).alpha() for x in range(round(16*scale)-2,round(16*scale)+3)]
        assert sum(a>0 for a in row)==int(opacity>0)
        assert max(row)==round(255*opacity)
    if opacity:
        colours={image.pixelColor(round(16*scale),y).getRgb()[:3] for y in range(2,round(60*scale))}
        assert any(g>100 and b>100 for r,g,b in colours)
        assert any(max(r,g,b)<40 for r,g,b in colours)


@pytest.mark.parametrize('background',[0,128,255])
def test_default_opacity_stays_visible_on_dark_mid_and_bright_picture(qapp,background):
    from PySide6.QtGui import QColor
    image=render(background=QColor(background,background,background))
    contrast=[max(abs(c-background) for c in image.pixelColor(16,y).getRgb()[:3]) for y in range(2,62)]
    assert max(contrast)>=70
    assert np.mean(contrast)>=50
    assert image.pixelColor(17,12)==QColor(background,background,background)


@pytest.mark.parametrize('scale',[1,2,8])
def test_dense_four_pixel_blocks_keep_their_interior_clear(qapp,scale):
    blocks=BlockInfoSet(frame_decode_order=0,availability=AvailabilityState.AVAILABLE,
        blocks=tuple(BlockInfo(x=x,y=y,width=4,height=4) for y in range(0,24,4) for x in range(0,24,4)))
    overlay=build_overlay(OverlayKind.MB_PARTITION,blocks)
    image=QImage(256,256,QImage.Format.Format_ARGB32_Premultiplied);image.fill(Qt.GlobalColor.transparent)
    painter=QPainter(image);painter.scale(scale,scale)
    paint_block_annotations(painter,BlockAnnotations(partition_paths(overlay)),QRectF(0,0,24,24));painter.end()
    assert all(image.pixelColor((x+2)*scale,(y+2)*scale).alpha()==0
               for y in range(0,24,4) for x in range(0,24,4))


def test_subpartitions_keep_visible_gaps_and_two_contrasting_colours(qapp):
    overlay=BlockOverlay(kind=OverlayKind.MB_PARTITION,frame_decode_order=0,opacity=.6,
        legend=OverlayLegend(title_zh='test'),primitives=(BorderPath(points=((16,0),(16,64)),
            rgba=palette.SUBPARTITION_BORDER_COLOR,dashed=True),))
    image=render_overlays([overlay],32,64)
    pixels=[image.pixelColor(16,y) for y in range(1,63)]
    assert {p.alpha() for p in pixels}=={0,153}
    assert any(p.red()>200 for p in pixels if p.alpha())
    assert any(p.red()<40 for p in pixels if p.alpha())


def test_native_pixel_export_uses_the_same_contrast_pattern(qapp):
    from video_analyzer.export.png_export import compose
    from video_analyzer.models.frame import DecodedFrame
    frame=DecodedFrame(decode_order=0,width=32,height=64,bit_depth=8,pixel_format='gray',
        availability=AvailabilityState.AVAILABLE,planes=(np.full((64,32),128,dtype=np.uint8),))
    overlay=build_overlay(OverlayKind.MB_PARTITION,data(),opacity=1)
    rgb=compose(frame,[overlay])
    for y in range(1,63):
        expected=palette.PARTITION_BORDER_COLOR if y%8<6 else palette.PARTITION_DARK_COLOR
        assert tuple(rgb[y,16])==expected[:3]
    assert np.array_equal(rgb[12,17],rgb[12,18])


@pytest.mark.parametrize('dpr',[1,1.25,1.5,2])
@pytest.mark.parametrize('scale',[.5,1,2,8])
def test_hidpi_does_not_widen_or_fade_cosmetic_boundaries(qapp,dpr,scale):
    image=render(scale=scale,dpr=dpr)
    x=round(16*scale*dpr)
    for y in range(2,min(image.height()-2,round(60*scale*dpr))):
        alpha=[image.pixelColor(col,y).alpha() for col in range(x-3,x+4)]
        assert sum(a>0 for a in alpha)==1
        assert max(alpha)==153


@pytest.mark.parametrize('zoom',[.5,1,2,8])
def test_widgets_and_quick_use_identical_borders_after_fractional_pan(qapp,zoom):
    from PySide6.QtCore import QObject,Signal
    from PySide6.QtWidgets import QStyleOptionGraphicsItem
    from video_analyzer.gui.quick.annotations import AnnotationCanvas
    from video_analyzer.gui.views.block_annotations import BlockAnnotationItem
    class Bridge(QObject):
        annotationsChanged=Signal()
        labelBudget=0
    bridge=Bridge()
    bridge.annotations=BlockAnnotations(partition_paths(build_overlay(OverlayKind.MB_PARTITION,data())))
    canvas=AnnotationCanvas();canvas.set_bridge(bridge);canvas.setWidth(128);canvas.setHeight(128)
    canvas.set_zoom(zoom);canvas.set_offset_x(-3.25);canvas.set_offset_y(-5.5)
    item=BlockAnnotationItem();item.set_annotations(bridge.annotations,32,64)
    option=QStyleOptionGraphicsItem();option.exposedRect=QRectF(3.25/zoom,5.5/zoom,128/zoom,128/zoom)
    images=[]
    for quick in (False,True):
        image=QImage(128,128,QImage.Format.Format_ARGB32_Premultiplied);image.fill(Qt.GlobalColor.transparent)
        painter=QPainter(image)
        if quick:canvas.paint(painter)
        else:
            painter.translate(-3.25,-5.5);painter.scale(zoom,zoom);item.paint(painter,option)
        painter.end();images.append(image)
    try:
        assert images[0]==images[1]
    finally:
        # A standalone Quick item has no QML parent to own its C++ lifetime.
        # Disconnect before destroying it; do not leave a Python/Qt signal
        # reference cycle for a later unrelated test's garbage collection.
        from shiboken6 import delete
        canvas.set_bridge(None)
        delete(canvas)
        delete(bridge)
