from types import SimpleNamespace as NS

import pytest

from video_analyzer.adapters.vtm.access import IdrAccessPlan
from video_analyzer.models.frame import FrameIndexEntry,VvcPictureIdentity


def index():
    entries=[]; raw=[]
    for number,kind in enumerate((8,0,9,0,8,0,7,2,10)):
        identity=VvcPictureIdentity(status='derived',reason_zh='test',poc=number%4,poc_lsb=number%4,
            max_poc_lsb=16,layer_id=0,temporal_id=0,access_point={8:'idr',7:'idr',9:'cra',10:'gdr'}.get(kind,'none'),
            domain=number//4,decode_order=number,nal_index=number)
        entries.append(FrameIndexEntry(decode_order=number,poc=identity.poc,nal_indices=(number,),
            byte_offset=number*10,size_bytes=10,picture_identity=identity))
        raw.append(NS(index=number,nal_type=kind,nuh_layer_id=0,temporal_id=0))
    return NS(is_light=False,source_stamp=(1,2,90,4,5),entries=tuple(entries),parse_result=NS(raw_nals=raw))


def test_only_idr_n_lp_can_bound_preroll():
    plan=IdrAccessPlan.from_index(index())
    assert plan.anchors==(0,4)
    assert [plan.anchor(n) for n in range(9)]==[0,0,0,0,4,4,4,4,4]


@pytest.mark.parametrize('invalid',['light','stamp','parsed','unknown','poc','ordinal','nal'])
def test_incomplete_or_inconsistent_index_disables_access(invalid):
    value=index()
    if invalid=='light':value.is_light=True
    elif invalid=='stamp':value.source_stamp=None
    elif invalid=='parsed':value.parse_result=None
    else:
        entry=value.entries[3]
        if invalid=='poc':entry=entry.model_copy(update={'poc':999})
        elif invalid=='ordinal':entry=entry.model_copy(update={'decode_order':9})
        elif invalid=='nal':entry=entry.model_copy(update={'nal_indices':(100,)})
        else:entry=entry.model_copy(update={'picture_identity':entry.picture_identity.model_copy(update={'status':'unknown','poc':None})})
        value.entries=(*value.entries[:3],entry,*value.entries[4:])
    assert IdrAccessPlan.from_index(value) is None
