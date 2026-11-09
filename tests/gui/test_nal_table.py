from types import SimpleNamespace
import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QSignalSpy
from video_analyzer.gui.views.nal_table import NalTablePanel, NalTableModel
from video_analyzer.syntax.nal_scanner import RawNal


def raw(index, nal_type, offset, *, codec='h264', tid=0):
    return RawNal(index=index, start_code_offset=offset, start_code_length=4,
        payload_offset=offset+4, payload_length=6, nal_type=nal_type,
        nal_ref_idc=0, forbidden_zero_bit=0, codec=codec,
        header_bytes=1 if codec=='h264' else 2, temporal_id=tid, nuh_layer_id=2, au_index=index)


@pytest.fixture
def panel(qtbot):
    panel = NalTablePanel()
    qtbot.addWidget(panel)
    panel.show()
    items = [raw(0,7,0),raw(1,8,12),raw(2,1,24),raw(3,7,36)]
    store = SimpleNamespace(sps_nal_index={(0,1):0, (0,2):3}, pps_nal_index={(0,1):1})
    panel.set_catalog(raw=items, codec='h264', es_size=50, store=store)
    return panel


def test_filter_and_multiple_selection_exports_only_visible_rows(panel, qtbot):
    spy = QSignalSpy(panel.export_requested)
    select = panel.table.selectionModel()
    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    select.select(panel.proxy.index(3,0), flags)
    select.select(panel.proxy.index(0,0), flags)
    assert len(panel.selected_ranges()) == 2
    qtbot.mouseClick(panel.export_button, Qt.MouseButton.LeftButton)
    assert spy.count() == 1
    assert {r.index for r in spy.at(0)[0]} == {0,3}
    panel.type_filter.setCurrentIndex(panel.type_filter.findData(7))
    assert panel.proxy.rowCount() == 2
    assert not panel.selected_ranges() and not panel.export_button.isEnabled()
    select.select(panel.proxy.index(1,0), flags)
    assert [r.index for r in panel.selected_ranges()] == [3]
    assert panel.model.range_at(0).size == 12  # includes two trailing bytes
    assert panel.model.range_at(3).size == 14


def test_parameter_version_jump_clears_filter_and_selects_definition(panel):
    panel.type_filter.setCurrentIndex(panel.type_filter.findData(1))
    index = next(i for i in range(panel.parameters.count()) if panel.parameters.itemData(i)==3)
    panel.parameters.activated.emit(index)
    assert panel.type_filter.currentData() is None
    assert [r.index for r in panel.selected_ranges()] == [3]
    assert panel.model.data(panel.model.index(3,9)) == 'SPS id=0 v2'
    panel.set_catalog()
    assert panel.model.rowCount() == 0
    assert not panel.export_button.isEnabled()
    assert panel.parameters.count() == 1


@pytest.mark.parametrize('codec,number,label', [('h264',7,'SPS'),('hevc',33,'SPS'),('vvc',15,'SPS')])
def test_codec_metadata_is_scanner_based_not_parsed_length(codec,number,label):
    model = NalTableModel()
    item = raw(0,number,0,codec=codec,tid=2)
    # VVC parsed length has a different historic convention; use scanner metadata.
    parsed = SimpleNamespace(index=0, length_bytes=999, parse_state=SimpleNamespace(value='parsed'))
    model.set_catalog([parsed], [item], codec, 13)
    assert label in model.data(model.index(0,2))
    assert model.data(model.index(0,5)) == '6'
    assert model.data(model.index(0,6)) == '13'
    assert model.data(model.index(0,7)) == ('—' if codec=='h264' else '2')
    assert model.data(model.index(0,8)) == ('—' if codec=='h264' else '2')


def test_selected_nal_gui_export_matches_es_bytes(qtbot, fixture_path, tmp_path, monkeypatch):
    from video_analyzer.gui.main_window import MainWindow
    window = MainWindow()
    qtbot.addWidget(window)
    window.open_file(fixture_path('basic.mp4'))
    qtbot.waitUntil(lambda: window._displayed_frame==0 and not window.runner.busy, timeout=20000)
    try:
        panel = window.syntax.nal_table
        assert panel.model.rowCount() > 3
        window.syntax.tabs.setCurrentWidget(panel)
        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        for row in (2,0): panel.table.selectionModel().select(panel.proxy.index(row,0), flags)
        source = window.session.es.data_path.read_bytes()
        first, third = panel.model.range_at(0), panel.model.range_at(2)
        out = tmp_path/'selected.h264'
        monkeypatch.setattr('video_analyzer.gui.main_window.QFileDialog.getSaveFileName', lambda *args: (str(out),''))
        qtbot.mouseClick(panel.export_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=20000)
        assert out.read_bytes() == source[first.offset:first.offset+first.size] + source[third.offset:third.offset+third.size]
        panel.table.setCurrentIndex(panel.proxy.index(1,0))
        qtbot.waitUntil(lambda: not window.runner.busy, timeout=20000)
        assert window.state.selected_nal == panel.model.raw[1].index
    finally:
        window.close()


def test_nal_tab_separates_global_catalog_from_current_frame_search(qtbot):
    from video_analyzer.gui.views.syntax_tree import SyntaxTreePanel
    panel = SyntaxTreePanel()
    qtbot.addWidget(panel)
    panel.show()
    assert panel.search_header.isVisible()
    panel.tabs.setCurrentWidget(panel.nal_table)
    assert not panel.search_header.isVisible()
    panel.tabs.setCurrentWidget(panel.tree)
    assert panel.search_header.isVisible()
