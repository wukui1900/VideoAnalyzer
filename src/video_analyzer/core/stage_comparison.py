"""Exact sample explanations from verified native snapshots; no Qt or decoder work."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

import numpy as np

from video_analyzer.core.stages import STAGE_LABELS
from video_analyzer.models.enums import AvailabilityState, SourceKind
from video_analyzer.models.frame import DecodedFrame

LOOP_STAGES = ('reconstruction', 'pre_loop', 'deblocking', 'sao', 'alf')
PAIRS = tuple(zip(LOOP_STAGES, LOOP_STAGES[1:]))
PAIR_LABELS = ('逆 LMCS 前 → 环路输入', '环路输入 → 去块后', '去块后 → SAO 后', 'SAO 后 → ALF 后')


@dataclass(frozen=True)
class StageSnapshot:
    decode_order: int
    poc: int
    display_order: int | None
    frames: Mapping[str, DecodedFrame]

    def __post_init__(self):
        frames = dict(self.frames)
        if not set(LOOP_STAGES) <= frames.keys() or not set(frames) <= set(STAGE_LABELS)-{'final'}:
            raise ValueError('阶段集合不完整或含未知阶段')
        if ('prediction' in frames) != ('residual' in frames):
            raise ValueError('预测与残差必须同时存在')
        template = frames['reconstruction']
        shape = tuple(p.shape for p in template.planes)
        for frame in frames.values():
            if (not frame.ok or frame.decode_order != self.decode_order or
                    frame.source is not SourceKind.VTM_TRACE or
                    (frame.width, frame.height, frame.bit_depth) != (template.width, template.height, template.bit_depth) or
                    tuple(p.shape for p in frame.planes) != shape or len(shape) not in (1,3) or
                    any(p.ndim != 2 or p.flags.writeable or p.dtype.kind not in 'iu' for p in frame.planes)):
                raise ValueError('对照阶段的帧身份、尺寸、来源或只读平面不一致')
        if shape[0] != (template.height, template.width):
            raise ValueError('亮度平面与帧尺寸不一致')
        object.__setattr__(self, 'frames', MappingProxyType(frames))

    @property
    def width(self):
        return self.frames['reconstruction'].width

    @property
    def height(self):
        return self.frames['reconstruction'].height

    @property
    def bit_depth(self):
        return self.frames['reconstruction'].bit_depth

    @property
    def has_signals(self):
        return 'prediction' in self.frames

    @property
    def components(self):
        return ('Y',) if len(self.frames['reconstruction'].planes) == 1 else ('Y','U','V')

    def plane(self, stage, component):
        if component not in self.components:
            raise ValueError(f'当前帧没有 {component} 分量')
        if stage not in self.frames:
            raise ValueError('当前采集没有预测/残差，需重新获取重建算式数据')
        return self.frames[stage].planes['YUV'.index(component)]

    def component_point(self, component, x, y):
        if type(x) is not int or type(y) is not int or not (0 <= x < self.width and 0 <= y < self.height):
            raise ValueError('亮度坐标超出当前帧')
        ph, pw = self.plane('reconstruction',component).shape
        return x * pw // self.width, y * ph // self.height

    def luma_point(self, component, x, y):
        ph, pw = self.plane('reconstruction',component).shape
        if type(x) is not int or type(y) is not int or not (0 <= x < pw and 0 <= y < ph):
            raise ValueError('分量坐标超出当前平面')
        return (x*self.width+pw-1)//pw, (y*self.height+ph-1)//ph

    def component_rect(self, component, rect=None):
        if rect is None:
            ph, pw = self.plane('reconstruction',component).shape
            return 0,0,pw,ph
        if len(rect) != 4 or any(type(v) is not int for v in rect) or rect[2] <= 0 or rect[3] <= 0:
            raise ValueError('区域必须包含正整数宽高')
        x,y,w,h = rect
        x0,y0 = self.component_point(component,x,y)
        x1,y1 = self.component_point(component,x+w-1,y+h-1)
        return x0,y0,x1-x0+1,y1-y0+1

    def luma_rect(self, component, rect):
        if len(rect)!=4 or any(type(v) is not int for v in rect) or rect[2]<=0 or rect[3]<=0:
            raise ValueError('区域必须包含正整数宽高')
        x,y,w,h=rect
        x0,y0=self.luma_point(component,x,y)
        self.luma_point(component,x+w-1,y+h-1)
        ph,pw=self.plane('reconstruction',component).shape
        x1,y1=min(self.width,((x+w)*self.width+pw-1)//pw),min(self.height,((y+h)*self.height+ph-1)//ph)
        return x0,y0,x1-x0,y1-y0

    def sample(self, component, x, y):
        cx,cy = self.component_point(component,x,y)
        values = {stage:int(self.plane(stage,component)[cy,cx]) for stage in self.frames}
        result = dict(decode_order=self.decode_order, display_order=self.display_order, poc=self.poc,
            component=component, luma_position=(x,y), component_position=(cx,cy), bit_depth=self.bit_depth,
            stages=values)
        if self.has_signals:
            total = values['prediction']+values['residual']
            clipped = min(max(total,0),(1<<self.bit_depth)-1)
            result.update(total=total, clipped=clipped, clip_adjustment=clipped-total,
                          matched=clipped==values['reconstruction'])
        return result

    def view_frames(self, mode, component, pair=PAIRS[0], *, cancel=None):
        if mode == 'reconstruction':
            if not self.has_signals:
                raise ValueError('重建算式需要真实预测和残差数据')
            stages = ('prediction','residual','reconstruction')
        elif mode == 'difference' and tuple(pair) in PAIRS:
            stages = tuple(pair)
        else:
            raise ValueError('只支持已定义的相邻阶段对照')
        result = []
        for stage in stages:
            plane = self.plane(stage,component)
            h,w = plane.shape
            result.append(DecodedFrame(decode_order=self.decode_order, availability=AvailabilityState.AVAILABLE,
                width=w,height=h,bit_depth=self.bit_depth,pixel_format='gray',planes=(plane,),
                sample_domain=stage if stage in ('prediction','residual') else 'reconstruction', source=SourceKind.VTM_TRACE))
        if mode == 'difference':
            before,after = (frame.planes[0] for frame in result)
            delta = np.empty(before.shape, dtype=np.int32)
            for y in range(0,before.shape[0],128):
                if cancel:
                    cancel.raise_if_cancelled()
                delta[y:y+128] = after[y:y+128].astype(np.int32)-before[y:y+128]
            delta.flags.writeable=False
            result.append(result[-1].model_copy(update={'planes':(delta,),
                'source':SourceKind.DERIVED,'sample_domain':'stage_difference'}))
        return tuple(result)


def delta_statistics(delta, rect=None, *, cancel=None):
    h,w = delta.shape
    x,y,rw,rh = rect if rect is not None else (0,0,w,h)
    if min(x,y) < 0 or min(rw,rh) <= 0 or x+rw > w or y+rh > h:
        raise ValueError('差分区域超出平面')
    changed,total,absolute = 0,0,0
    minimum,maximum = None,None
    for start in range(y,y+rh,128):
        if cancel:
            cancel.raise_if_cancelled()
        part = delta[start:min(start+128,y+rh),x:x+rw]
        changed += int(np.count_nonzero(part))
        total += int(np.sum(part,dtype=np.int64))
        absolute += int(np.sum(np.abs(part.astype(np.int64)),dtype=np.int64))
        low,high = int(part.min()),int(part.max())
        minimum = low if minimum is None else min(minimum,low)
        maximum = high if maximum is None else max(maximum,high)
    count=rw*rh
    return dict(rect=(x,y,rw,rh),count=count,changed=changed,minimum=minimum,maximum=maximum,
                mean=total/count,mean_absolute=absolute/count)


def preview_rgb(frame, *, gain=1, cancel=None):
    """Native component grid; gain only affects signed previews, never raw data."""
    if not frame.ok or len(frame.planes) != 1 or gain not in (1,4,16,64):
        raise ValueError('阶段预览参数无效')
    plane=frame.planes[0]
    rgb=np.empty((*plane.shape,3),dtype=np.uint8)
    for y in range(0,plane.shape[0],128):
        if cancel:
            cancel.raise_if_cancelled()
        part=plane[y:y+128]
        if frame.sample_domain in ('residual','stage_difference'):
            gray=np.clip(np.rint(128+part.astype(np.float64)*gain*127/((1<<frame.bit_depth)-1)),0,255).astype(np.uint8)
        else:
            gray=np.clip(part.astype(np.int32)>>max(0,frame.bit_depth-8),0,255).astype(np.uint8)
        rgb[y:y+128]=gray[:,:,None]
    return rgb
