import pytest
from video_analyzer.adapters.vtm.stages import parse_snapshots


@pytest.mark.parametrize('text, message', [
    ('VA_STAGE stage=alf frame=1 poc=0 comp=0 w=2 h=2 depth=8\n', '身份'),
    ('VA_STAGE stage=alf frame=0 poc=0 comp=0 w=2 h=2 depth=8\n00\n', '截断'),
    ('VA_STAGE stage=alf frame=0 poc=0 comp=0 w=999999 h=999999 depth=8\n', '尺寸'),
    ('VA_STAGE stage=alf frame=0 poc=0 comp=0 w=1 h=1 depth=8\nffff\n', '越界'),
    ('', '缺少'),
])
def test_incomplete_wrong_identity_or_unbounded_stage_data_is_rejected(tmp_path, text, message):
    path = tmp_path / 'trace.txt'
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        parse_snapshots(path, 0, 0)
