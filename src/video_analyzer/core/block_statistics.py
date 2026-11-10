"""Current-frame distributions from actual block records, not frame byte estimates."""
from collections import defaultdict
import math
from video_analyzer.models.block_array import NULL_INT
from video_analyzer.models.enums import MbType, QpGranularity


def _union_area(rectangles, cancel):
    """Exact rectangle union with compressed coordinates; no frame-sized bitmap."""
    if not rectangles:
        return 0
    coordinates=set()
    for i,(_,y,_,h) in enumerate(rectangles):
        if cancel is not None and i%256==0:cancel.raise_if_cancelled()
        coordinates.update((y,y+h))
    ys=sorted(coordinates)
    indices={value:i for i,value in enumerate(ys)}
    events=[]
    for i,(x,y,w,h) in enumerate(rectangles):
        if cancel is not None and i%256==0:cancel.raise_if_cancelled()
        events.extend(((x,1,indices[y],indices[y+h]),(x+w,-1,indices[y],indices[y+h])))
    events.sort()
    n=len(ys)-1
    cover=[0]*(4*n+4); length=[0]*(4*n+4)
    def update(node,left,right,start,end,delta):
        if start <= left and right <= end:cover[node]+=delta
        else:
            mid=(left+right)//2
            if start < mid:update(node*2,left,mid,start,end,delta)
            if end > mid:update(node*2+1,mid,right,start,end,delta)
        length[node]=(ys[right]-ys[left] if cover[node] else
                      0 if right-left==1 else length[node*2]+length[node*2+1])
    area=0; previous=events[0][0]
    for i,(x,delta,start,end) in enumerate(events):
        if cancel is not None and i%256==0:cancel.raise_if_cancelled()
        area+=(x-previous)*length[1]
        update(1,0,n,start,end,delta)
        previous=x
    return area


def compute_block_statistics(blocks,width,height,*,codec,slice_qp=None,cancel=None):
    if cancel is not None:cancel.raise_if_cancelled()
    if not blocks.ok:raise ValueError(blocks.unavailable_reason_zh or '当前帧块数据不可用')
    if type(width) is not int or type(height) is not int or width<=0 or height<=0:
        raise ValueError('当前画布尺寸无效')
    if codec not in ('h264','hevc','vvc','av1'):raise ValueError('当前编码的量化单位未定义')
    if slice_qp is not None and (type(slice_qp) not in (int,float) or not math.isfinite(slice_qp)):
        raise ValueError('帧头量化值无效')
    groups={name:defaultdict(lambda:[0,0]) for name in ('prediction','block_type','size','quantizer','motion')}
    def add(group,key,area):
        groups[group][key][0]+=1;groups[group][key][1]+=area
    array=blocks.blocks.array
    names=('x','y','width','height','mb_type','qp','qp_granularity')
    columns=[array.column(name) for name in names]
    kinds=list(MbType); granularities=list(QpGranularity)
    rectangles=[]; qp_rectangles=[]
    visible_owners=set()
    visible=outside=clipped=qp_count=0
    area_sum=qp_area=qp_sum=qp_area_sum=0
    missing=slice_count=unqualified=0
    for i,row in enumerate(zip(*columns)):
        if cancel is not None and i%256==0:cancel.raise_if_cancelled()
        x,y,w,h,kind,qp,granularity=map(int,row)
        right,bottom=min(width,x+w),min(height,y+h)
        if x<0 or y<0 or w<=0 or h<=0:raise ValueError('块记录几何无效')
        if x>=width or y>=height:
            outside+=1;continue
        cw,ch=right-x,bottom-y
        area=cw*ch
        visible_owners.add(i)
        visible+=1;clipped+=(cw!=w or ch!=h);area_sum+=area
        rectangle=(x,y,cw,ch);rectangles.append(rectangle)
        mb=kinds[kind]
        family=('intra' if mb.is_intra else 'skip' if mb is MbType.SKIP else
                'direct' if mb is MbType.DIRECT else 'inter' if mb.value.startswith('inter_') else 'unknown')
        add('prediction',family,area);add('block_type',mb.value,area);add('size',f'{w}×{h}',area)
        gran=granularities[granularity]
        if qp==NULL_INT:
            missing+=1;key='缺失'
        elif gran is QpGranularity.BLOCK:
            qp_count+=1;qp_sum+=qp;qp_area+=area;qp_area_sum+=qp*area
            qp_rectangles.append(rectangle);key=qp
        elif gran is QpGranularity.SLICE:
            slice_count+=1;key='Slice 级（不纳入块均值）'
        else:
            unqualified+=1;key='未确认块级粒度（不纳入均值）'
        add('quantizer',key,area)
    motion_count=motion_area=0
    owners_with_mv=set()
    mv_columns=[array.mv_column(name) for name in ('block','part_x','part_y','part_w','part_h','list_idx','mv_x','mv_y')]
    for i,row in enumerate(zip(*mv_columns)):
        if cancel is not None and i%256==0:cancel.raise_if_cancelled()
        owner,x,y,w,h,list_idx,dx,dy=map(int,row)
        if owner not in visible_owners:continue
        area=max(0,min(width,x+w)-max(0,x))*max(0,min(height,y+h)-max(0,y))
        if not area:continue
        length=math.hypot(dx,dy)/4
        bucket='零' if length==0 else '(0,1)' if length<1 else '[1,4)' if length<4 else '[4,16)' if length<16 else '[16,+∞)'
        add('motion',f'L{list_idx} · {bucket} px',area)
        owners_with_mv.add(owner)
        motion_count+=1;motion_area+=area
    union=_union_area(rectangles,cancel)
    qp_union=_union_area(qp_rectangles,cancel)
    output={}
    for name,bins in groups.items():
        count_denominator=motion_count if name=='motion' else visible
        area_denominator=motion_area if name=='motion' else area_sum
        output[name]=[dict(value=key,count=count,area=area,
            count_percent=100*count/count_denominator if count_denominator else None,
            area_percent=100*area/area_denominator if area_denominator else None)
            for key,(count,area) in sorted(bins.items(),key=lambda pair:(-pair[1][0],str(pair[0])))]
    return dict(schema_version='1.0',report_type='frame_block_statistics',frame=blocks.frame_decode_order,
        scope='current_frame_luma_records',source=blocks.source.value,codec=codec,
        width=width,height=height,quantizer_unit='QIndex' if codec=='av1' else 'QP',
        header_quantizer=slice_qp,received_records=len(blocks.blocks),visible_records=visible,
        outside_records=outside,clipped_records=clipped,frame_area=width*height,
        record_area=area_sum,covered_area=union,coverage_percent=100*union/(width*height),
        overlapping_records=area_sum>union,complete_geometry_coverage=union==width*height,
        quantizer=dict(valid_block_records=qp_count,missing_records=missing,slice_records=slice_count,
            unqualified_records=unqualified,count_coverage_percent=100*qp_count/visible if visible else None,
            area_coverage_percent=100*qp_union/(width*height),
            record_mean=qp_sum/qp_count if qp_count else None,
            area_mean=qp_area_sum/qp_area if qp_area and area_sum==union else None),
        records_without_mv=visible-len(owners_with_mv),motion_records=motion_count,motion_record_area=motion_area,groups=output,
        notes=['面积占比以记录累计面积为分母，重叠会重复计数；画面覆盖率使用几何并集',
               '块均值仅使用实际 BLOCK 粒度；Slice 级和缺失值不补零',
               'MV 面积按分区记录累计，双向列表会重复计数；缺失 MV 不按零矢量统计',
               'block_type 为适配器分类枚举，含旧标准尺寸命名；真实尺寸以 size 组为准',
               '几何覆盖完整不证明字段采集完整；MV 仅统计已导出的分区向量，不包含完整仿射/GPM 详情',
               '当前帧结果不代表全流统计；未采集 bits，未提供比特归一化'])


def format_statistics_summary(report):
    q=report['quantizer']; unit=report['quantizer_unit']
    value=lambda n:'不可用' if n is None else f'{n:.4f}'
    return (f"D{report['frame']} · {report['source']} · 当前帧亮度树记录 {report['visible_records']}/{report['received_records']}\n"
        f"画面覆盖 {report['coverage_percent']:.2f}% · 重叠 {'有' if report['overlapping_records'] else '无'} · 边缘裁剪 {report['clipped_records']}\n"
        f"实际块 {unit}：记录均值 {value(q['record_mean'])} / 面积均值 {value(q['area_mean'])}\n"
        f"有效块级量化值 {q['valid_block_records']} · Slice级 {q['slice_records']} · 未确认粒度 {q['unqualified_records']} · 缺失 {q['missing_records']} · 量化面积覆盖 {q['area_coverage_percent']:.2f}%\n"
        f"帧头/Slice {unit} {value(report['header_quantizer'])}（独立口径，非块均值） · MV记录 {report['motion_records']} · 无MV记录块 {report['records_without_mv']}（含帧内/未导出）")
