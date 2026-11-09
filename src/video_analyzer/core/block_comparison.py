"""Selected luma-rectangle metrics on already aligned final reconstruction planes."""
from dataclasses import asdict, dataclass
import math
import numpy as np
from video_analyzer.core.reference import PlaneComparison, raw_format


@dataclass(frozen=True)
class BlockPlaneComparison(PlaneComparison):
    rect: tuple[int, int, int, int]


@dataclass(frozen=True)
class BlockComparison:
    frame: int
    requested_luma_rect: tuple[int, int, int, int]
    luma_rect: tuple[int, int, int, int]
    bit_depth: int
    actual_source: str
    reference_source: str
    planes: tuple[BlockPlaneComparison, ...]

    def as_dict(self):
        result = asdict(self)
        result.update(exact=all(p.exact for p in self.planes),
            clipped=self.requested_luma_rect != self.luma_rect,
            note='PSNR 基于最终原始分量；exact 时 psnr_db=null 表示无穷大；首差坐标为原始分量坐标，luma_x/y 为选区内画布落点')
        return result


def compare_block(actual, reference, rect, *, cancel=None):
    """Clip edge blocks, map 400/420/422/444 coverage, and keep scratch bounded to 128 rows.

    The caller owns reference ordering/alignment. This function performs no decoding,
    IO, resampling or inference from quantizers.
    """
    if not actual.ok or not reference.ok:
        raise ValueError('比较双方必须有真实原始样本')
    if raw_format(actual) != raw_format(reference):
        raise ValueError('比较双方尺寸、位深或平面格式不一致')
    if actual.sample_domain != 'reconstruction' or reference.sample_domain != 'reconstruction':
        raise ValueError('块 PSNR 仅用于最终重建采样域')
    if (actual.width <= 0 or actual.height <= 0 or not 1 <= actual.bit_depth <= 16 or
        len(actual.planes) not in (1,3) or actual.planes[0].shape != (actual.height,actual.width)):
        raise ValueError('原始平面或位深无效')
    if len(actual.planes) == 3 and actual.planes[1].shape != actual.planes[2].shape:
        raise ValueError('U/V 平面格式不一致')
    if len(rect) != 4 or any(type(value) is not int for value in rect):
        raise ValueError('块区域必须为整数坐标')
    x,y,width,height = rect
    if x < 0 or y < 0 or width <= 0 or height <= 0 or x >= actual.width or y >= actual.height:
        raise ValueError('块区域不在画面有效范围内')
    right,bottom = min(actual.width,x+width),min(actual.height,y+height)
    clipped = (x,y,right-x,bottom-y)
    peak = (1 << actual.bit_depth)-1
    results = []
    for name,a,b in zip('YUV',actual.planes,reference.planes):
        if a.dtype.kind not in 'ui' or b.dtype.kind not in 'ui' or a.ndim != 2:
            raise ValueError('PSNR 需要整数原始平面')
        ph,pw = a.shape
        sx = 1 if pw == actual.width else 2 if pw == (actual.width+1)//2 else None
        sy = 1 if ph == actual.height else 2 if ph == (actual.height+1)//2 else None
        if sx is None or sy is None or (sx,sy) == (1,2):
            raise ValueError('当前块 PSNR 支持灰度、4:2:0、4:2:2、4:4:4')
        x0,y0 = x//sx,y//sy
        x1,y1 = (right+sx-1)//sx,(bottom+sy-1)//sy
        count = mismatches = 0
        squared_error = 0.
        first = None
        for start in range(y0,y1,128):
            if cancel is not None:
                cancel.raise_if_cancelled()
            aa,bb = a[start:min(start+128,y1),x0:x1],b[start:min(start+128,y1),x0:x1]
            if np.any(aa < 0) or np.any(bb < 0) or np.any(aa > peak) or np.any(bb > peak):
                raise ValueError('样本值超出声明位深')
            delta = np.subtract(bb,aa,dtype=np.float64)
            mismatch = delta != 0
            different = int(np.count_nonzero(mismatch))
            mismatches += different
            count += delta.size
            squared_error += float(np.einsum('ij,ij->',delta,delta,dtype=np.float64))
            if different and first is None:
                row,col = divmod(int(np.argmax(mismatch)),delta.shape[1])
                px,py = x0+col,start+row
                first = dict(x=px,y=py,actual=int(aa[row,col]),reference=int(bb[row,col]),
                    luma_x=max(x,px*sx),luma_y=max(y,py*sy))
        mse = squared_error/count
        results.append(BlockPlaneComparison(component=name,sample_count=count,mismatches=mismatches,
            mse=mse,psnr_db=10*math.log10(peak*peak/mse) if mse else None,
            exact=not mismatches,first_difference=first,rect=(x0,y0,x1-x0,y1-y0)))
    return BlockComparison(actual.decode_order,tuple(rect),clipped,actual.bit_depth,
                           actual.source.value,reference.source.value,tuple(results))
