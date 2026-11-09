"""CSV keeps native quantizer units and advertises a useful viewer colour range."""
from types import SimpleNamespace

import pytest

from video_analyzer.export.yuview_csv import TYPE_QP, write_csv
from video_analyzer.models.blocks import BlockInfo, BlockInfoSet
from video_analyzer.models.enums import AvailabilityState, QpGranularity, SourceKind
from video_analyzer.models.frame import FrameIndexEntry
from video_analyzer.models.stream import TrackInfo


@pytest.mark.parametrize('codec,source,value,depth,expected_range,name', [
    ('h264', SourceKind.FFMPEG_DECODE, 51, 8, (0, 51), 'QP'),
    ('hevc', SourceKind.LIBDE265, 51, 8, (0, 51), 'QP'),
    ('vvc', SourceKind.VTM_TRACE, 63, 8, (0, 63), 'QP'),
    ('av1', SourceKind.LIBAOM_INSPECT, 200, 10, (0, 255), 'QIndex'),
    ('hevc', SourceKind.LIBDE265, -12, 10, (-12, 51), 'QP'),
])
def test_csv_exports_native_values_and_codec_range(tmp_path, codec, source, value, depth, expected_range, name):
    entry = FrameIndexEntry(decode_order=0, display_order=0, byte_offset=0, size_bytes=1)
    index = SimpleNamespace(entries=[entry], entry=lambda n: entry, is_light=False)
    blocks = BlockInfoSet(frame_decode_order=0, availability=AvailabilityState.AVAILABLE,
        source=source, blocks=(
            BlockInfo(x=0, y=0, width=16, height=16, qp=value, qp_granularity=QpGranularity.BLOCK),
            BlockInfo(x=16, y=0, width=16, height=16, qp=None),
            BlockInfo(x=32, y=0, width=16, height=16, qp=23, qp_granularity=QpGranularity.SLICE)))
    session = SimpleNamespace(require_index=lambda: index, _dimensions=lambda e: (48, 16),
        blocks=lambda n: blocks, track=TrackInfo(index=0, codec=codec, bit_depth=depth))
    lines = write_csv(session, tmp_path/'stats.csv').read_text().splitlines()
    type_index = lines.index(f'%;type;{TYPE_QP};{name};range')
    assert lines[type_index+1] == f'%;defaultRange;{expected_range[0]};{expected_range[1]};heat'
    qp_rows = [line for line in lines if not line.startswith('%') and line.split(';')[5] == str(TYPE_QP)]
    assert qp_rows == [f'0;0;0;16;16;{TYPE_QP};{value}']
