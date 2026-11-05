import json
import os
from pathlib import Path
import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from video_analyzer.core.syntax_search import search_syntax
from video_analyzer.gui.main_window import MainWindow
from video_analyzer.gui.views.syntax_tree import SyntaxTreeModel
from video_analyzer.models.enums import ParseState,SourceKind
from video_analyzer.models.frame import FrameIndexEntry
from video_analyzer.models.syntax import NalUnit,SyntaxNode


@pytest.fixture
def native(qtbot):
    from video_analyzer.adapters.vtm.blockdata import available
    root=Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES',Path(__file__).resolve().parents[2]/'vendor/vvc-samples'))
    path=root/'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not path.is_file() or not available():
        pytest.skip('官方 VVC 素材 / VTM 未准备')
    w=MainWindow()
    qtbot.addWidget(w)
    w.show()
    w.open_file(path)
    wait(qtbot,w)
    yield w
    w.close()


def wait(qtbot,w):
    qtbot.waitUntil(lambda:not w.runner.busy and w._displayed_frame==w.state.current_frame and
        not w.syntax._search_timer.isActive(),timeout=30000)


def search(qtbot,w,query):
    w.syntax.search.setText(query)
    qtbot.keyClick(w.syntax.search,Qt.Key.Key_Return)
    wait(qtbot,w)


def test_native_current_au_search_locates_tree_bits_and_copies_real_field_metadata(native,qtbot):
    w=native
    w.resize(1366,768)
    w.apply_layout_preset('browse')
    w.syntax_dock.hide()
    w.activateWindow()
    qtbot.keyClick(w,Qt.Key.Key_F,Qt.KeyboardModifier.ControlModifier)
    assert not w.syntax_dock.isHidden()
    search(qtbot,w,'sps_seq_parameter_set_id')
    assert len(w.syntax.hits)==1
    assert (w.width(),w.height())==(1366,768)
    hit=w.syntax.hits[0]
    row=w.syntax.tree.currentIndex().internalPointer()
    assert row.node.name==hit.name and row.nal_index==hit.nal_index
    assert w.hex_panel._context.bit_offset==hit.bit_offset
    assert len(w.hex_panel._context.data)<=256
    assert w.state.selected_nal==hit.nal_index
    w.syntax.copy.click()
    report=json.loads(QApplication.clipboard().text())
    assert report['name']==hit.name and report['file']==w.session.source.path.name
    assert report['child_path']==list(hit.path) and report['coordinate_system']=='es-absolute-bits'
    # Re-activating a single hit restores its bytes after manual hex paging.
    w._show_byte_window(256)
    wait(qtbot,w)
    qtbot.keyClick(w,Qt.Key.Key_F3)
    wait(qtbot,w)
    assert w.hex_panel._context.bit_offset==hit.bit_offset


def test_frame_scope_keeps_query_but_drops_other_au_hits_and_preserves_same_frame_context(native,qtbot):
    w=native
    search(qtbot,w,'sps_seq_parameter_set_id')
    context=w.hex_panel._context
    w.component_control.setCurrentText('Y')
    wait(qtbot,w)
    assert w.hex_panel._context is context
    w.goto_frame(3)
    assert not w.syntax.hits and not w.syntax.copy.isEnabled()
    wait(qtbot,w)
    assert not w.syntax.hits and '0 个匹配' in w.syntax.search_status.text()
    assert 'D3 / S1 / POC 1' in w.syntax.scope_label.text()
    assert {n.au_index for n in w.syntax.scope_nals}=={3}
    w.goto_frame(0)
    wait(qtbot,w)
    assert len(w.syntax.hits)==1


def test_sparse_au_numbers_follow_indexed_slice_associations_and_duplicate_paths(qtbot):
    def field(value):
        return SyntaxNode(name='same_field',value=value,bit_offset=80+value,bit_length=1)
    root=SyntaxNode(name='root',bit_offset=0,bit_length=100,children=[field(0),field(1)])
    nal=NalUnit(index=9,au_index=42,nal_type=1,nal_ref_idc=1,byte_offset=0,payload_offset=1,
        length_bytes=20,parse_state=ParseState.PARSED,syntax_root=root)
    model=SyntaxTreeModel()
    model.set_nals([nal])
    scope=model.frame_nals((9,))
    assert scope==(nal,)
    hits=search_syntax(scope,'same_field').hits
    assert [model.index_for_hit(h).internalPointer().node.value for h in hits]==[0,1]
    assert all(model.index_for_hit(h).parent().internalPointer().nal_index==9 for h in hits)
    assert not model.frame_nals((123,))


def test_many_slices_scan_each_associated_au_once(qtbot):
    root=SyntaxNode(name='root',bit_offset=0,bit_length=1)
    nals=[NalUnit(index=i,au_index=7,nal_type=1,nal_ref_idc=1,byte_offset=0,payload_offset=1,
        length_bytes=1,syntax_root=root) for i in range(1000)]
    class CountedGroup(list):
        scans=0
        def __iter__(self):
            self.scans+=1
            return super().__iter__()
    model=SyntaxTreeModel()
    model.set_nals(nals)
    counted=CountedGroup(nals)
    model.by_au[7]=counted
    assert len(model.frame_nals(tuple(range(1000))))==1000
    assert counted.scans==1


def test_manual_tree_selection_updates_or_disables_the_copied_search_field(native,qtbot):
    w=native
    search(qtbot,w,'sps')
    other=search_syntax(w.syntax.scope_nals,'pps_pic_parameter_set_id').hits[0]
    w.syntax.tree.setCurrentIndex(w.syntax.model.index_for_hit(other))
    wait(qtbot,w)
    assert not w.syntax.copy.isEnabled() and w.syntax.breadcrumb.isHidden()
    assert w.hex_panel._context.bit_offset==other.bit_offset
    match=w.syntax.hits[1]
    w.syntax.tree.setCurrentIndex(w.syntax.model.index_for_hit(match))
    wait(qtbot,w)
    w.syntax.copy_hit()
    report=json.loads(QApplication.clipboard().text())
    assert report['name']==match.name and report['child_path']==list(match.path)
    w.syntax.tree.setCurrentIndex(w.syntax.model.index_for_hit(other))
    w.syntax.find_next(-1)
    wait(qtbot,w)
    assert w.syntax._current_hit==len(w.syntax.hits)-1


def test_derived_and_zero_width_results_clear_old_hex_without_reading_fake_ranges(native,qtbot):
    w=native
    nodes=[SyntaxNode(name='derived_test',value=3,bit_offset=0,bit_length=1,source=SourceKind.DERIVED),
           SyntaxNode(name='zero_test',value=0,bit_offset=8,bit_length=0)]
    nal=w.syntax.scope_nals[0].model_copy(update={'syntax_root':SyntaxNode(name='root',bit_offset=0,bit_length=2,children=nodes)})
    w.syntax.set_nals([nal])
    entry=FrameIndexEntry(decode_order=0,byte_offset=0,size_bytes=10,nal_indices=(nal.index,))
    w.syntax.set_frame_scope(entry,123,file_name='synthetic-range-test')
    search(qtbot,w,'derived_test')
    assert not w.syntax.hits[0].as_dict()['locatable']
    assert w.hex_panel._context is None and '不对应直接' in w.hex_panel.summary.text()
    search(qtbot,w,'zero_test')
    assert w.hex_panel._context is None and '不对应直接' in w.hex_panel.summary.text()


def test_late_search_cannot_replace_a_new_query_or_source(native,qtbot,monkeypatch):
    import video_analyzer.gui.syntax_search as module
    w=native
    original=module.search_syntax
    entered,release=threading.Event(),threading.Event()
    old_result=original(w.syntax.scope_nals,'sps_seq_parameter_set_id')
    recorded=[]
    submit=w.runner.submit
    def record(worker,**kwargs):
        if kwargs.get('key')=='syntax_search':
            recorded.append(worker)
        submit(worker,**kwargs)
    def slow(nals,query,**kwargs):
        if query=='delayed_test':
            entered.set()
            assert release.wait(30)
            return old_result
        return original(nals,query,**kwargs)
    monkeypatch.setattr(module,'search_syntax',slow)
    monkeypatch.setattr(w.runner,'submit',record)
    try:
        w.syntax.search.setText('delayed_test')
        qtbot.keyClick(w.syntax.search,Qt.Key.Key_Return)
        qtbot.waitUntil(entered.is_set,timeout=5000)
        old=recorded[-1]
        w.syntax.search.setText('no_match_test')
        qtbot.keyClick(w.syntax.search,Qt.Key.Key_Return)
        qtbot.waitUntil(lambda:'0 个匹配' in w.syntax.search_status.text(),timeout=5000)
        old.signals.finished.emit(old_result)
        assert not w.syntax.hits
        source=w.session.source.path.parent.parent/'8b420_A_Bytedance_2/8b420_A_Bytedance_2.bit'
        w.open_file(source)
        qtbot.waitUntil(lambda:w.session.source.path==source and '0 个匹配' in w.syntax.search_status.text(),timeout=20000)
        old.signals.finished.emit(old_result)
        assert not w.syntax.hits
    finally:
        release.set()
    wait(qtbot,w)


def test_light_mode_requires_explicit_upgrade_and_then_repeats_the_query(native,qtbot):
    from dataclasses import replace
    w=native
    w.session.index=replace(w.session.index,is_light=True)
    w.goto_frame(0)
    wait(qtbot,w)
    assert not w.syntax.search.isEnabled() and not w.syntax.prepare.isHidden()
    w.syntax.search.setText('sps_seq_parameter_set_id')
    w.syntax.prepare.click()
    wait(qtbot,w)
    assert not w.session.index.is_light and w.syntax.search.isEnabled()
    assert len(w.syntax.hits)==1


def test_playback_suspends_search_and_ctrl_f_resumes_it_without_native_stage_capture(native,qtbot,monkeypatch):
    w=native
    callbacks=[]
    monkeypatch.setattr(w.playback,'_sleep_then',lambda delay,callback:callbacks.append(callback))
    search(qtbot,w,'sps_seq_parameter_set_id')
    w.playback.play()
    assert not w.syntax.hits and '播放中暂停' in w.syntax.search_status.text()
    assert not w.syntax._search_timer.isActive()
    w._focus_syntax_search()
    wait(qtbot,w)
    assert not w.playback.state.playing and w.syntax.hits
    assert w.session._stage_metrics['captures']==0
