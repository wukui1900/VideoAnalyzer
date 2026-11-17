"""VVC coded raster and the supported, origin-preserving output window.

Conformance offsets use chroma-dependent units, not CTU or byte units.
An equal-sized PPS inherits the SPS window (VTM-23.14 VLCReader).
Left/top cropping, resampling and changing geometry need coordinate mapping
that is deliberately not inferred here.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class VvcGeometry:
    coded_width: int
    coded_height: int
    width: int
    height: int
    bit_depth: int
    chroma_format: int

    @property
    def cropped(self):
        return (self.width, self.height) != (self.coded_width, self.coded_height)

    def crop_native_frame(self, frame):
        """Trim already-validated native stages; never resize or shift samples."""
        import numpy as np
        if (frame.width, frame.height, frame.bit_depth) != (
                self.coded_width, self.coded_height, self.bit_depth):
            raise ValueError('VVC 阶段编码尺寸/位深与参数集不一致')
        factors = [(1, 1)]
        if self.chroma_format:
            factors += [({1: 2, 2: 2, 3: 1}[self.chroma_format],
                         2 if self.chroma_format == 1 else 1)] * 2
        if len(frame.planes) != len(factors):
            raise ValueError('VVC 阶段分量数与参数集不一致')
        planes = []
        for plane, (sx, sy) in zip(frame.planes, factors):
            if plane.shape != ((self.coded_height+sy-1)//sy, (self.coded_width+sx-1)//sx):
                raise ValueError('VVC 阶段平面尺寸与编码画布不一致')
            # Copies avoid retaining the padded native allocation in the cache.
            planes.append(np.array(plane[:(self.height+sy-1)//sy,
                                         :(self.width+sx-1)//sx], copy=True, order='C'))
        return frame.model_copy(update=dict(width=self.width, height=self.height, planes=tuple(planes)))


def resolve_vvc_geometry(sps, pps):
    """Return only a fully specified, fixed, top-left-origin output geometry."""
    width, height = pps.pps_pic_width_in_luma_samples, pps.pps_pic_height_in_luma_samples
    if (width, height) != (sps.width, sps.height):
        raise ValueError('VVC PPS 图像尺寸与 SPS 最大尺寸不同，缩放/分辨率映射尚未覆盖')
    chroma = sps.sps_chroma_format_idc
    if chroma not in (0, 1, 2, 3) or width <= 0 or height <= 0:
        raise ValueError('VVC 图像尺寸或色度格式无效')
    # For equal dimensions the PPS flag shall be zero and inherits the SPS.
    if pps.root.get_int('pps_conformance_window_flag') != 0:
        raise ValueError('VVC 相同尺寸 PPS 必须继承 SPS 裁剪窗口，不能另行声明')
    if pps.root.get_int('pps_scaling_window_explicit_signalling_flag') != 0:
        raise ValueError('VVC 显式缩放窗口的输出映射尚未覆盖')
    flag = sps.root.get_int('sps_conformance_window_flag')
    if flag not in (0, 1):
        raise ValueError('VVC 裁剪窗口标志缺失或无效')
    offsets = [0, 0, 0, 0]
    if flag:
        offsets = [sps.root.get_int(f'sps_conf_win_{side}_offset')
                   for side in ('left', 'right', 'top', 'bottom')]
        if any(type(value) is not int or value < 0 for value in offsets):
            raise ValueError('VVC 裁剪窗口偏移缺失或无效')
    left, right, top, bottom = offsets
    if left or top:
        raise ValueError('VVC 左侧/顶部裁剪需要块坐标平移，目前仅支持固定右侧/底部裁剪')
    sx, sy = (2 if chroma in (1, 2) else 1), (2 if chroma == 1 else 1)
    output_width, output_height = width-right*sx, height-bottom*sy
    if output_width <= 0 or output_height <= 0:
        raise ValueError('VVC 裁剪窗口超出编码画布')
    return VvcGeometry(width, height, output_width, output_height, sps.bit_depth, chroma)
