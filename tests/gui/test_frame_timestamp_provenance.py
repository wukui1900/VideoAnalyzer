from PySide6.QtCore import Qt
from video_analyzer.gui.views.frame_table import FrameTableModel
from video_analyzer.models.frame import FrameIndexEntry
from video_analyzer.export.json_export import _frame_entry


def test_legacy_frame_numbers_are_retained_but_not_displayed_as_verified_time():
    row = FrameIndexEntry(decode_order=0,byte_offset=0,size_bytes=10,pts=0,dts=-7200)
    assert row.pts is None and row.dts is None
    assert row.legacy_timestamp_claim.pts == 0 and row.legacy_timestamp_claim.dts == -7200
    model = FrameTableModel();model.set_entries([row])
    assert model.data(model.index(0,8)) == '—' and model.data(model.index(0,9)) == '—'
    assert '未验证' in model.data(model.index(0,8),Qt.ItemDataRole.ToolTipRole)
    exported = _frame_entry(row)
    assert exported['pts'] is None and exported['legacy_timestamp_claim'] == {'pts':0,'dts':-7200}


def test_explicit_verified_time_can_be_presented_with_its_basis():
    row = FrameIndexEntry(decode_order=0,byte_offset=0,size_bytes=10,pts=0,dts=-7200,
        timestamp_status='verified',timestamp_reason_zh='测试提供的显式关联证据')
    model = FrameTableModel();model.set_entries([row])
    assert model.data(model.index(0,8)) == 0 and model.data(model.index(0,9)) == -7200
    assert model.data(model.index(0,9),Qt.ItemDataRole.ToolTipRole) == row.timestamp_reason_zh


def test_real_verified_time_tooltip_shows_source_clock_and_packet(fixture_path):
    from video_analyzer.core.session import AnalysisSession
    with AnalysisSession.open(fixture_path('basic.mp4')) as session:
        session.build_index()
        row=session.index.entries[0]
        model=FrameTableModel();model.set_entries([row])
        assert model.data(model.index(0,8))==row.pts==0
        tooltip=model.data(model.index(0,8),Qt.ItemDataRole.ToolTipRole)
        assert row.timestamp_association.time_base in tooltip and '原始包 0' in tooltip
