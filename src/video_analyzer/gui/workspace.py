"""Versioned, validated workspaces and opt-in desktop preferences."""
from __future__ import annotations

import base64
import json
import math
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QByteArray, QPointF, QSettings, QSignalBlocker
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QFileDialog, QDockWidget, QMessageBox, QToolBar

from video_analyzer.core.color import COMPONENTS, MATRICES
from video_analyzer.core.stages import STAGE_LABELS
from video_analyzer.gui.state import ViewState
from video_analyzer.models.enums import OverlayKind

MAX_WORKSPACE = 1024 * 1024


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def source_identity(path):
    path = Path(path).resolve()
    info = path.stat()
    return dict(path=str(path), size=info.st_size, mtime_ns=info.st_mtime_ns)


def validate_workspace(data):
    """Reject malformed values before opening a candidate or touching the active view."""
    if not isinstance(data, dict) or data.get('version') != 1:
        raise ValueError('不支持的工作区版本')
    source, state = data.get('source'), data.get('view')
    if not isinstance(source, dict) or not isinstance(source.get('path'), str):
        raise ValueError('工作区缺少源文件')
    if source_identity(source['path']) != source:
        raise ValueError('源文件已改变，工作区中的帧映射和标记可能失效')
    if not isinstance(state, dict):
        raise ValueError('工作区视图无效')
    defaults = json.loads(ViewState().to_json())
    defaults.update({key: value for key, value in state.items() if key in defaults})
    state = defaults
    for key in ('display_order', 'full_range', 'show_chroma_tree'):
        if type(state[key]) is not bool:
            raise ValueError('工作区开关无效')
    if (not _integer(state['current_frame'], 0, 2**31 - 1) or
        not _number(state['scale'], .05, 32) or
        not all(_number(state[key], -1e8, 1e8) for key in ('center_x', 'center_y')) or
        not _number(state['overlay_opacity'], 0, 1) or
        type(state['label_budget']) is not int or state['label_budget'] not in (0, 200, 800, 1600) or
        state['stage'] not in STAGE_LABELS or state['component'] not in COMPONENTS or
        state['color_matrix'] not in MATRICES or
        not isinstance(state['overlays'], list) or len(state['overlays']) > 32 or
        any(not isinstance(item, str) or item not in {kind.value for kind in OverlayKind}
            for item in state['overlays'])):
        raise ValueError('工作区视图参数无效')
    from video_analyzer.models.quantizer import QuantizerStyle
    state["quantizer_style"] = QuantizerStyle.from_dict(state["quantizer_style"]).to_dict()
    marks = data.get('bookmarks', [])
    if not isinstance(marks, list) or len(marks) > 10000 or any(not _integer(n, 0, 2**31 - 1) for n in marks):
        raise ValueError('工作区帧标记无效')
    notes = data.get('bookmark_notes', [])
    if (not isinstance(notes, list) or len(notes) > len(marks) or
            any(not isinstance(row, list) or len(row) != 4 or
                not all(_integer(n, 0, 2**31 - 1) for n in row[:2]) or row[0] not in marks or
                type(row[2]) is not bool or not isinstance(row[3], str) or len(row[3]) > 1000 for row in notes)):
        raise ValueError('工作区帧标记备注无效')
    for key in ('layout', 'splitter'):
        value = data.get(key, '')
        if not isinstance(value, str) or len(value) > MAX_WORKSPACE // 2:
            raise ValueError('工作区布局过大')
        base64.b64decode(value, validate=True)
    for key in ('picture_visible', 'info_visible'):
        if type(data.get(key, True)) is not bool:
            raise ValueError('工作区显示开关无效')
    reference = data.get('reference')
    if reference is not None:
        if (not isinstance(reference, dict) or not isinstance(reference.get('path'), str) or
            reference.get('layout') not in ('planar', 'nv12') or
            reference.get('order') not in ('decode', 'display') or
            not _integer(reference.get('offset'), 0, 2**31 - 1) or
            reference.get('mode', 'reference') not in ('reference', 'difference') or
            not _integer(reference.get('gain', 4), 1, 64)):
            raise ValueError('工作区参考配置无效')
    for key in ('show_grid', 'show_values', 'show_ruler', 'filmstrip'):
        if type(data.get(key, key == 'show_ruler')) is not bool:
            raise ValueError('工作区像素显示选项无效')
    if data.get('filmstrip_mode', 'structure') not in ('structure', 'preview', 'size', 'qp', 'bitrate'):
        raise ValueError('工作区帧导航视图无效')
    pixel = data.get('selected_pixel')
    if pixel is not None and (not isinstance(pixel, list) or len(pixel) != 2 or
        any(not _integer(value, 0, 2**31-1) for value in pixel)):
        raise ValueError('工作区固定像素无效')
    region = data.get('region')
    if region is not None and (not isinstance(region, list) or len(region) != 4 or
        any(not _integer(value, 0, 2**31 - 1) for value in region) or region[2] == 0 or region[3] == 0):
        raise ValueError('工作区选区无效')
    return {**data, 'view': state}


def read_workspace(path):
    with Path(path).open('rb') as stream:
        raw = stream.read(MAX_WORKSPACE + 1)
    if len(raw) > MAX_WORKSPACE:
        raise ValueError('工作区超过 1 MiB 上限')
    try:
        return validate_workspace(json.loads(raw))
    except (RecursionError, UnicodeDecodeError) as exc:
        raise ValueError('工作区 JSON 无效') from exc


def write_workspace(path, data):
    path = Path(path)
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    if len(raw) > MAX_WORKSPACE:
        raise ValueError('工作区超过 1 MiB 上限')
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(raw)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class WorkspaceMixin:
    def _build_workspace_actions(self, menu):
        self._recent_paths = []
        self._pending_viewport = None
        self._preferences = None
        self._focus_state = None
        menu.addSeparator()
        self.act_save_workspace = menu.addAction('保存工作区…')
        self.act_save_workspace.setShortcut(QKeySequence('Ctrl+Shift+S'))
        self.act_save_workspace.triggered.connect(self._save_workspace_dialog)
        load = menu.addAction('打开工作区…')
        load.setShortcut(QKeySequence('Ctrl+Shift+O'))
        load.triggered.connect(self._load_workspace_dialog)
        self.recent_menu = menu.addMenu('最近打开')
        self._update_recent_menu()
        menu.addSeparator()
        self.act_focus = QAction('专注查看（F11）', self)
        self.act_focus.setCheckable(True)
        self.act_focus.setShortcut(QKeySequence('F11'))
        self.act_focus.toggled.connect(self._set_focus_mode)
        menu.addAction(self.act_focus)
        self.addAction(self.act_focus)
        escape = QAction(self)
        escape.setShortcut(QKeySequence('Escape'))
        escape.triggered.connect(lambda: self.act_focus.setChecked(False))
        self.addAction(escape)

    def _set_focus_mode(self, enabled):
        self._focus_transition = True
        if enabled:
            self._focus_state = (self.saveState(), self.windowState(), self.menuBar().isVisible(),
                                 self.statusBar().isVisible())
            self._focus_canvas_visible = self.canvas_controls.isVisible()
            self.canvas_controls.hide()
            for widget in self.findChildren(QDockWidget) + self.findChildren(QToolBar):
                widget.hide()
            self.menuBar().hide()
            self.statusBar().hide()
            self.showFullScreen()
        elif self._focus_state is not None:
            layout, window_state, menu, status = self._focus_state
            self.setWindowState(window_state)
            self.restoreState(layout)
            self.menuBar().setVisible(menu)
            self.statusBar().setVisible(status)
            self.canvas_controls.setVisible(getattr(self, "_focus_canvas_visible", True))
            self._focus_state = None
        self._focus_transition = False

    def workspace_snapshot(self):
        if self.session is None:
            raise ValueError('请先打开码流')
        state = json.loads(self.state.to_json())
        center = self.picture.mapToScene(self.picture.viewport().rect().center())
        state.update(scale=self.picture.scale_factor, center_x=center.x(), center_y=center.y())
        layout = self._focus_state[0] if self._focus_state else self.saveState()
        reference = None
        if self.reference_panel.path.text():
            reference = dict(path=self.reference_panel.path.text(), layout=self.reference_panel.layout_control.currentData(),
                             order=self.reference_panel.order.currentData(), offset=self.reference_panel.offset.value(),
                             mode=self.reference_panel.mode.currentData(), gain=self.reference_panel.gain.value())
        return dict(version=1, source=source_identity(self.session.source.path), view=state,
                    bookmarks=sorted(self._bookmarks),
                    bookmark_notes=[[start, *note] for start, note in sorted(self._bookmark_notes.items())], layout=bytes(layout.toBase64()).decode('ascii'),
                    splitter=bytes(self.picture_splitter.saveState().toBase64()).decode('ascii'),
                    picture_visible=self.act_picture.isChecked(), info_visible=self.act_info.isChecked(),
                    reference=reference, region=self.picture.region, selected_pixel=self._selected_pixel,
                    filmstrip=self.act_filmstrip.isChecked(), filmstrip_mode=self.thumbnails.mode,
                    **{key: act.isChecked() for key, act in self.inspection_actions.items()})

    def _save_workspace_dialog(self):
        if self.session is None:
            self.statusBar().showMessage('请先打开码流', 3000)
            return
        path, _ = QFileDialog.getSaveFileName(self, '保存分析工作区', f'{self._basename()}.vawork', '分析工作区 (*.vawork)')
        if path:
            try:
                write_workspace(path, self.workspace_snapshot())
                self.statusBar().showMessage('工作区已保存', 3000)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, '无法保存工作区', str(exc))

    def _load_workspace_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, '打开分析工作区', '', '分析工作区 (*.vawork)')
        if path:
            try:
                self.load_workspace(path)
            except (OSError, ValueError, TypeError) as exc:
                QMessageBox.warning(self, '无法打开工作区', str(exc))

    def load_workspace(self, path):
        data = read_workspace(path)
        self.open_file(Path(data['source']['path']), workspace=data)

    def _apply_workspace(self, data):
        state = ViewState.from_json(json.dumps(data['view']))
        state.source_path = str(self.session.source.path)
        state.track_index = self.session.track.index
        state.current_frame = min(state.current_frame, max(0, self.session.frame_count - 1))
        if not self._navigation().display_ready:
            state.display_order = False
        from video_analyzer.adapters.registry import stage_probe_for
        if stage_probe_for(self.session.track.codec) is None:
            state.stage = 'final'
        self.state = state
        controls = [(self.component_control, self.component_control.findText(state.component)),
                    (self.matrix_control, self.matrix_control.findData(state.color_matrix)),
                    (self.stage_control, self.stage_control.findData(state.stage))]
        for control, index in controls:
            with QSignalBlocker(control):
                control.setCurrentIndex(index)
        for control, value in [(self.act_full_range, state.full_range), (self.act_chroma_tree, state.show_chroma_tree),
                               (self.act_display_order, state.display_order)]:
            with QSignalBlocker(control):
                control.setChecked(value)
        with QSignalBlocker(self.opacity_control):
            self.opacity_control.setValue(round(state.overlay_opacity * 100))
        self.opacity_label.setText(f'{self.opacity_control.value()}%')
        for kind, action in self.overlay_actions.items():
            with QSignalBlocker(action):
                action.setChecked(kind.value in state.overlays)
        self._set_filmstrip_view(data.get('filmstrip_mode', 'preview' if data.get('filmstrip') else 'size'))
        self._sync_analysis_mode()
        self.thumbnails.set_display_order(state.display_order)
        for key, action in self.inspection_actions.items():
            action.setChecked(data.get(key, key == 'show_ruler'))
        self.act_picture.setChecked(data.get('picture_visible', True))
        self.act_info.setChecked(data.get('info_visible', True))
        if self.act_focus.isChecked():
            self.act_focus.setChecked(False)
        self._drawer_auto = False
        self._task_primary = None
        self.restoreState(QByteArray.fromBase64(data.get('layout', '').encode('ascii')))
        self._bookmarks = {n for n in data.get('bookmarks', []) if n < self.session.frame_count}
        self._bookmark_notes = {a: (b, display, note) for a, b, display, note in data.get('bookmark_notes', [])
                                if a in self._bookmarks and b < self.session.frame_count}
        self._update_bookmark_menu()
        self._pending_viewport = (self.session, state.current_frame, state.scale, QPointF(state.center_x, state.center_y), data)
        self.stage_note.setText(' 最终像素 · FFmpeg' if state.stage == 'final' else ' 原始中间平面 · VTM')
        return state.current_frame

    def _restore_pending_viewport(self, number):
        pending = self._pending_viewport
        if pending is None or pending[0] is not self.session or pending[1] != number:
            return
        self._pending_viewport = None
        _, _, scale, center, data = pending
        self.picture.set_scale(scale)
        self.picture.centerOn(center)
        self.picture_splitter.restoreState(QByteArray.fromBase64(data.get('splitter', '').encode('ascii')))
        pixel = data.get('selected_pixel')
        if pixel and pixel[0] < self.samples_panel.frame.width and pixel[1] < self.samples_panel.frame.height:
            self._selected_pixel = tuple(pixel)
            self.samples_panel.set_position(*pixel)
        region = data.get('region')
        if region and region[0] + region[2] <= self.samples_panel.frame.width and region[1] + region[3] <= self.samples_panel.frame.height:
            self.picture.set_region(region)
        reference = data.get('reference')
        if reference and Path(reference['path']).is_file():
            self.configure_reference(Path(reference['path']))
            for control, value in [(self.reference_panel.layout_control, reference['layout']),
                                   (self.reference_panel.order, reference['order']),
                                   (self.reference_panel.mode, reference.get('mode', 'reference'))]:
                with QSignalBlocker(control):
                    control.setCurrentIndex(control.findData(value))
            with QSignalBlocker(self.reference_panel.offset):
                self.reference_panel.offset.setValue(reference['offset'])
            with QSignalBlocker(self.reference_panel.gain):
                self.reference_panel.gain.setValue(reference.get('gain', 4))
        elif reference:
            self.statusBar().showMessage('参考文件不存在，已恢复其余工作区内容', 6000)

    def _remember_source(self, path):
        text = str(Path(path).resolve())
        self._recent_paths = [text] + [item for item in self._recent_paths if item != text][:9]
        self._update_recent_menu()

    def _update_recent_menu(self):
        self.recent_menu.clear()
        if not self._recent_paths:
            self.recent_menu.addAction('暂无最近文件').setEnabled(False)
        for item in self._recent_paths:
            action = self.recent_menu.addAction(Path(item).name, lambda path=item: self.open_file(Path(path)))
            action.setToolTip(item)

    def restore_preferences(self, settings=None):
        """The application opts in; embedded/test windows never write desktop settings."""
        self._preferences = settings if settings is not None else QSettings('VideoAnalyzer', 'Workbench')
        settings = self._preferences
        mode = settings.value('filmstrip_mode')
        if mode not in ('structure', 'preview', 'size', 'qp', 'bitrate'):
            legacy_mode = settings.value('filmstrip')
            mode = ('preview' if settings.value('filmstrip', type=bool) else 'size') if legacy_mode is not None else 'structure'
        self._set_filmstrip_view(mode)
        geometry = settings.value('geometry')
        layout = settings.value('layout')
        if isinstance(geometry, QByteArray):
            self.restoreGeometry(geometry)
        if not isinstance(layout, QByteArray) or not self.restoreState(layout, 2):
            self.apply_layout_preset('browse')
        try:
            recent = json.loads(settings.value('recent', '[]'))
            if isinstance(recent, list):
                self._recent_paths = [item for item in recent if isinstance(item, str)][:10]
                self._update_recent_menu()
        except (ValueError, TypeError):
            pass

    def _save_preferences(self):
        if self._preferences is not None:
            if self.act_focus.isChecked():
                self.act_focus.setChecked(False)
            self._preferences.setValue('geometry', self.saveGeometry())
            self._preferences.setValue('layout', self.saveState(2))
            self._preferences.setValue('filmstrip_mode', self.thumbnails.mode)
            self._preferences.setValue('recent', json.dumps(self._recent_paths))
            self._preferences.sync()
