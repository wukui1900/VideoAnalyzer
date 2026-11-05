"""Every stage is verified against original JVET pixels, including B-frame ordering."""
import os
from pathlib import Path

import numpy as np
import pytest

from video_analyzer.core.session import AnalysisSession

ROOT = Path(__file__).resolve().parents[2]
NAMES = ('STILL_B_ERICSSON_1', '8b420_A_Bytedance_2', 'CodingToolsSets_A_Tencent_2',
         'APSALF_A_Qualcomm_2', 'APSLMCS_D_Dolby_1', 'IBC_B_Tencent_2')


@pytest.mark.parametrize('name', NAMES)
def test_native_prediction_residual_and_loop_stages(name, monkeypatch):
    from video_analyzer.adapters.vtm import stages
    from video_analyzer.adapters.vtm.blockdata import available
    path = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', ROOT / 'vendor/vvc-samples')) / name / (name+'.bit')
    if not path.is_file() or not available():
        pytest.skip('可选原生 VVC 样本 / 带分析补丁的 VTM 未准备')
    calls = []
    original = stages.decode_stages
    def decode(*args, **kwargs):
        calls.append(args[1])
        return original(*args, **kwargs)
    monkeypatch.setattr(stages, 'decode_stages', decode)
    session = AnalysisSession.open(path)
    try:
        session.build_index()
        for number in (0, session.frame_count-1):
            residual = session.stage_frame(number, 'residual')
            assert residual.ok, residual.error_zh
            assert residual.sample_domain == 'residual'
            prediction = session.stage_frame(number, 'prediction')
            reconstruction = session.stage_frame(number, 'reconstruction')
            maximum = (1 << residual.bit_depth)-1
            for p, r, target in zip(prediction.planes, residual.planes, reconstruction.planes):
                assert np.array_equal(np.clip(p.astype(np.int32)+r, 0, maximum), target)
                assert not p.flags.writeable and not r.flags.writeable
            final = session.frame(number)
            for stage in ('pre_loop', 'deblocking', 'sao', 'alf'):
                current = session.stage_frame(number, stage)
                assert current.ok, current.error_zh
                assert current.source.value == 'vtm_trace'
            alf = session.stage_frame(number, 'alf')
            assert all(np.array_equal(a, b) for a, b in zip(alf.planes, final.planes))
            snapshot=session.stage_snapshot(number)
            assert snapshot.decode_order==number and snapshot.poc==session.index.entry(number).poc
            for component in snapshot.components:
                for x,y in ((0,0),(snapshot.width//2,snapshot.height//2),(snapshot.width-1,snapshot.height-1)):
                    assert snapshot.sample(component,x,y)['matched']
                a,b,delta=snapshot.view_frames('difference',component,('pre_loop','deblocking'))
                assert np.array_equal(delta.planes[0],b.planes[0].astype(np.int32)-a.planes[0])
        assert calls == [0, session.frame_count-1]  # Stage changes reuse one bounded frame snapshot.
        assert len(session._stage_cache) <= 4
    finally:
        session.clear_caches()
    assert len(session._stage_cache) == 0
