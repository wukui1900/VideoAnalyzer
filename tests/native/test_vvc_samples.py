"""可选官方素材门禁；无下载动作，由 vvc-native profile 要求完整前置。"""
import json
import os
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('check_vvc_samples', ROOT / 'scripts/check_vvc_samples.py')
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
validate_sample = _module.validate_sample
SAMPLES = json.loads((ROOT / 'scripts/data/vvc-samples.json').read_text())['samples']


@pytest.mark.parametrize('sample', SAMPLES, ids=lambda sample: sample['name'])
def test_official_vvc_pixels_syntax_and_block_alignment(sample):
    from video_analyzer.adapters.vtm.blockdata import available
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', ROOT / 'vendor/vvc-samples'))
    if not (root / sample['name'] / (sample['name'] + '.bit')).is_file() or not available():
        pytest.skip('可选原生素材/VTM 未准备；运行 fetch_vvc_samples.py 和 build_vtm.sh')
    result = validate_sample(sample, root)
    assert result['frames'] == sample['expected_frames']
    assert result['cbs_fields_checked'] > 0
    assert result['pixels_match_official']
