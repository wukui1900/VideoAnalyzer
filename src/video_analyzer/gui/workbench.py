"""工作台操作与布局，分析和解码仍由会话及异步任务提供。"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
import os
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QTimer, QSignalBlocker
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter
from PySide6.QtWidgets import QStyle, QComboBox, QInputDialog, QDockWidget, QLabel, QSlider, QSpinBox, QToolBar

from video_analyzer.gui.i18n import labels
from video_analyzer.gui.theme import WORKBENCH_STYLE
from video_analyzer.models.enums import OverlayKind


class WorkbenchMixin:
    def _build_workbench(self):
        self.setStyleSheet(WORKBENCH_STYLE)
        self.picture.setBackgroundBrush(QColor("#10151b"))
        self.setDockNestingEnabled(True)
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
        self.setAnimated(False)
        self.setAcceptDrops(True)
        self._keyframes = []
        self._bookmarks = set()
        self._bookmark_notes = {}
        self._timeline_range = None
        self._stream_diagnostics = []
        self._navigation_actions = []
        toolbar = QToolBar("分析工作台", self)
        toolbar.setObjectName("analysis_toolbar")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        self.workbench_toolbar = toolbar

        def action(text, slot, shortcut=None, needs_stream=False, icon=None):
            act = QAction(text, self)
            act.triggered.connect(slot)
            if icon is not None:
                artwork = self.style().standardIcon(icon)
                if icon != QStyle.StandardPixmap.SP_DialogOpenButton:
                    pixmap = artwork.pixmap(QSize(16, 16), self.devicePixelRatioF())
                    painter = QPainter(pixmap)
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                    painter.fillRect(0, 0, 16, 16, QColor("#dce6f2"))
                    painter.end()
                    artwork = QIcon(pixmap)
                act.setIcon(artwork)
                act.setToolTip(text)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            toolbar.addAction(act)
            if needs_stream:
                act.setEnabled(False)
                self._navigation_actions.append(act)
            return act

        action("打开码流", self.open_file_dialog, icon=QStyle.StandardPixmap.SP_DialogOpenButton)
        toolbar.addSeparator()
        action("首帧", lambda: self._jump_to(0), "Home", True, QStyle.StandardPixmap.SP_MediaSkipBackward)
        action("上一关键帧", lambda: self._step_keyframe(-1), "Ctrl+Left", True)
        action("上一帧", lambda: self.step_frame(-1), needs_stream=True, icon=QStyle.StandardPixmap.SP_MediaSeekBackward)
        action("下一帧", lambda: self.step_frame(1), needs_stream=True, icon=QStyle.StandardPixmap.SP_MediaSeekForward)
        action("下一关键帧", lambda: self._step_keyframe(1), "Ctrl+Right", True)
        action("末帧", lambda: self._jump_to(self.session.frame_count - 1), "End", True, QStyle.StandardPixmap.SP_MediaSkipForward)
        toolbar.addSeparator()
        toolbar.addWidget(QLabel(" 跳转到帧 "))
        self.frame_number = QSpinBox()
        self.frame_number.setObjectName("frame_number")
        self.frame_number.setRange(0, 0)
        self.frame_number.setEnabled(False)
        self.frame_number.setKeyboardTracking(False)
        self.frame_number.setToolTip("输入解码序号（从 0 开始），回车跳转")
        self.frame_number.valueChanged.connect(self._jump_to)
        toolbar.addWidget(self.frame_number)
        toolbar.addSeparator()
        action("适应窗口", self.picture.fit_to_window)
        action("1:1", self.picture.zoom_actual)
        self.act_bookmark = action("标记当前帧", self._toggle_bookmark, "Ctrl+B", True)
        self.act_bookmark.setCheckable(True)

        layers = QToolBar("图层控制", self)
        layers.setObjectName("layer_toolbar")
        layers.setMovable(False)
        self.addToolBarBreak()
        self.addToolBar(layers)
        layers.addWidget(QLabel(" 叠加分析 "))
        for kind in (OverlayKind.MB_TYPE, OverlayKind.QP_HEATMAP, OverlayKind.MOTION_VECTOR):
            layers.addAction(self.overlay_actions[kind])
        layers.addSeparator()
        layers.addWidget(QLabel(" 不透明度 "))
        self.opacity_control = QSlider(Qt.Orientation.Horizontal)
        self.opacity_control.setRange(0, 100)
        self.opacity_control.setValue(round(self.state.overlay_opacity * 100))
        self.opacity_control.setFixedWidth(110)
        self.opacity_control.setToolTip("调节叠加层不透明度；不重新解码底图")
        self.opacity_label = QLabel(f"{self.opacity_control.value()}%")
        self._opacity_timer = QTimer(self)
        self._opacity_timer.setSingleShot(True)
        self._opacity_timer.setInterval(100)
        self._opacity_timer.timeout.connect(self._refresh_overlays)
        self._opacity_timer.timeout.connect(self._refresh_second_stream)
        self.opacity_control.valueChanged.connect(self._opacity_changed)
        layers.addWidget(self.opacity_control)
        layers.addWidget(self.opacity_label)
        layers.addSeparator()
        layers.addAction(self.act_chroma_tree)
        layers.addAction(self.act_display_order)

        display = QToolBar('图像显示', self)
        display.setObjectName('display_toolbar')
        display.setMovable(False)
        self.addToolBarBreak()
        self.addToolBar(display)
        display.addWidget(QLabel(' 图像分量 '))
        self.component_control = QComboBox()
        self.component_control.addItems(['YUV', 'Y', 'U', 'V'])
        self.component_control.setToolTip('Y/U/V 显示原始分量的灰度图；不改变原始采样值')
        display.addWidget(self.component_control)
        display.addWidget(QLabel(' 色彩转换 '))
        self.matrix_control = QComboBox()
        for label, value in [('Rec. 601', 'bt601'), ('Rec. 709', 'bt709'), ('Rec. 2020', 'bt2020'),
                             ('YUV → RGB 直接映射', 'yuv-as-rgb'), ('YUV → BGR 直接映射', 'yuv-as-bgr')]:
            self.matrix_control.addItem(label, value)
        display.addWidget(self.matrix_control)
        self.act_full_range = QAction('完整范围', self)
        self.act_full_range.setCheckable(True)
        self.act_full_range.setToolTip('手动指定显示范围；默认有限范围，不冒充码流信令')
        display.addAction(self.act_full_range)
        self.component_control.currentIndexChanged.connect(self._display_options_changed)
        self.matrix_control.currentIndexChanged.connect(self._display_options_changed)
        self.act_full_range.toggled.connect(self._display_options_changed)
        display.addSeparator()
        self.act_picture = QAction('画面', self)
        self.act_picture.setCheckable(True)
        self.act_picture.setChecked(True)
        self.act_picture.toggled.connect(self.picture.set_picture_visible)
        display.addAction(self.act_picture)
        self.act_info = QAction('标注', self)
        self.act_info.setCheckable(True)
        self.act_info.setChecked(True)
        self.act_info.toggled.connect(self.picture.set_info_visible)
        display.addAction(self.act_info)
        self.inspection_actions = {}
        for label, attribute, checked in [('像素网格', 'show_grid', False), ('像素数值', 'show_values', False),
                                           ('比例尺', 'show_ruler', True)]:
            act = display.addAction(label)
            act.setCheckable(True)
            act.setChecked(checked)
            act.setToolTip('网格在 8× 以上、数值在 24× 以上显示；数值为当前阶段原始采样值。')
            act.toggled.connect(lambda enabled, attr=attribute: self._inspection_changed(attr, enabled))
            self.inspection_actions[attribute] = act
        region_action = display.addAction('区域统计')
        region_action.triggered.connect(lambda: (self.region_dock.show(), self.region_dock.raise_()))
        sample_action = display.addAction('原始采样值')
        sample_action.triggered.connect(lambda: (self.samples_dock.show(), self.samples_dock.raise_()))
        reference_action = display.addAction('参考 YUV 比较')
        reference_action.triggered.connect(lambda: (self.reference_dock.show(), self.reference_dock.raise_()))

        analysis = QToolBar('解码与分析', self)
        analysis.setObjectName('analysis_modes_toolbar')
        analysis.setMovable(False)
        self.addToolBarBreak()
        self.addToolBar(analysis)
        analysis.addWidget(QLabel(' 解码阶段 '))
        from video_analyzer.core.stages import STAGE_LABELS
        self.stage_control = QComboBox()
        self.stage_control.setObjectName('decode_stage')
        for key, label in STAGE_LABELS.items():
            self.stage_control.addItem(label, key)
        self.stage_control.setToolTip('VVC 中间阶段来自 VTM 原始平面；关闭的滤波器显示实际未变的输出。\n预测/残差在编码域采集；残差保留符号，YUV 视图默认显示亮度。\n覆盖或重建校验不通过时明确显示不可用。')
        analysis.addWidget(self.stage_control)
        self.stage_control.currentIndexChanged.connect(self._stage_changed)
        analysis.addSeparator()
        analysis.addWidget(QLabel(' 分析模式 '))
        self.analysis_control = QComboBox()
        self.analysis_control.setObjectName('analysis_mode')
        for label, key in [('画面查看', 'picture'), ('编码块类型', OverlayKind.MB_TYPE.value),
                           ('块划分', OverlayKind.MB_PARTITION.value),
                           ('QP 分布', OverlayKind.QP_HEATMAP.value),
                           ('运动矢量', OverlayKind.MOTION_VECTOR.value),
                           ('简化运动', OverlayKind.SIMPLE_MOTION.value),
                           ('引用索引 L0 / L1', OverlayKind.REFERENCE_INDEX.value),
                           ('Slice 边界', OverlayKind.SLICE_BOUNDARY.value), ('自定义图层', 'custom')]:
            self.analysis_control.addItem(label, key)
        self.analysis_control.currentIndexChanged.connect(self._analysis_mode_changed)
        for act in self.overlay_actions.values():
            act.toggled.connect(self._sync_analysis_mode)
        analysis.addWidget(self.analysis_control)
        for layer in (OverlayKind.MB_PARTITION, OverlayKind.MB_TYPE):
            analysis.addAction(self.overlay_actions[layer])
        legend = analysis.addAction('分析图例')
        legend.triggered.connect(lambda: (self.legend_dock.show(), self.legend_dock.raise_()))
        self.stage_note = QLabel(' 最终重建 · 按需解码')
        analysis.addWidget(self.stage_note)

        panels = self.menuBar().addMenu("工作区")
        for dock in self.findChildren(QDockWidget):
            panels.addAction(dock.toggleViewAction())
        panels.addSeparator()
        reset = panels.addAction("恢复默认布局")
        reset.triggered.connect(lambda: self.apply_layout_preset('browse'))
        self.bookmark_menu = self.menuBar().addMenu("帧标记")
        self._update_bookmark_menu()
        self.native_sample_actions = {}
        from video_analyzer.adapters.native_paths import vendor_paths
        sample_roots = ([Path(os.environ['VIDEO_ANALYZER_VVC_SAMPLES'])]
                        if os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES') else vendor_paths('vvc-samples', ''))
        sample_paths = {path.stem: path for root in reversed(sample_roots)
                        for path in sorted(root.glob('*/*.bit')) if path.is_file()}
        if sample_paths:
            sample_menu = self.menuBar().addMenu('本地 VVC 样本')
            for name, path in sample_paths.items():
                sample_action = sample_menu.addAction(name, lambda path=path: self.open_file(path))
                sample_action.setToolTip(str(path))
                self.native_sample_actions[name] = sample_action
        self.lbl_cache = QLabel("")
        self.statusBar().addPermanentWidget(self.lbl_cache)
        self._build_filmstrip()
        self.act_filmstrip = panels.addAction('真实画面缩略图')
        self.act_filmstrip.setCheckable(True)
        self.act_filmstrip.setToolTip('仅生成可见帧的最终画面；中间解码阶段不替代导航缩略图。超长码流使用紧凑条带。')
        self.act_filmstrip.toggled.connect(self._set_filmstrip_mode)
        self.filmstrip_mode = QComboBox()
        self.filmstrip_mode.setObjectName('filmstrip_mode')
        self.filmstrip_mode.setAccessibleName('帧导航视图')
        for title, mode in (('帧结构', 'structure'), ('缩略图', 'preview'), ('帧大小', 'size'), ('QP / QIndex', 'qp'), ('滑动码率', 'bitrate')):
            self.filmstrip_mode.addItem(title, mode)
        self.filmstrip_mode.currentIndexChanged.connect(
            lambda: self._set_filmstrip_view(self.filmstrip_mode.currentData()))
        toolbar.addAction(self.act_display_order)
        toolbar.addWidget(self.filmstrip_mode)
        self._set_filmstrip_view('structure')
        self._build_workspace_actions(panels)
        self._build_layout_presets(panels)
        self._build_stage_comparison(panels)
        self._build_syntax_search(panels)
        self._build_canvas_controls()
        self._build_stream_comparison(panels)
        self._build_stream_inspection(panels)
        self._sync_workbench()

    def _inspection_changed(self, attribute, enabled):
        setattr(self.picture, attribute, enabled)
        self.picture.viewport().update()

    def _select_stage(self, stage):
        index = self.stage_control.findData(stage)
        if index >= 0 and self.stage_control.model().item(index).isEnabled():
            if self.stage_control.currentIndex() == index:
                self._stage_changed()
            else:
                self.stage_control.setCurrentIndex(index)

    def _stage_changed(self, *_):
        self.playback.pause()
        self.state.stage = self.stage_control.currentData()
        self.stage_note.setText(" 最终像素 · FFmpeg" if self.state.stage == "final" else " 原始中间平面 · VTM · 首次提取需解码")
        if self.session is not None:
            self.goto_frame(self.state.current_frame)

    def _analysis_mode_changed(self, *_):
        key = self.analysis_control.currentData()
        if key == "custom":
            return
        self.playback.pause()
        for kind, act in self.overlay_actions.items():
            with QSignalBlocker(act):
                act.setChecked(kind.value == key)
        self.state.overlays = [kind.value for kind, act in self.overlay_actions.items() if act.isChecked()]
        self._refresh_overlays()
        self._refresh_second_stream()
        if key != "picture":
            self.legend_dock.show()
            self.legend_dock.raise_()

    def _sync_analysis_mode(self, *_):
        selected = [kind.value for kind, act in self.overlay_actions.items() if act.isChecked()]
        key = "picture" if not selected else selected[0] if len(selected) == 1 else "custom"
        index = self.analysis_control.findData(key)
        with QSignalBlocker(self.analysis_control):
            self.analysis_control.setCurrentIndex(index if index >= 0 else self.analysis_control.findData("custom"))

    def _sync_workbench(self):
        self._sync_canvas_controls()
        self._update_selection_summary()
        ready = self.session is not None and self.session.index is not None
        for action in self._navigation_actions:
            action.setEnabled(ready)
        statuses = {self.stage_control.itemData(i): self._stage_status(self.stage_control.itemData(i))
                    for i in range(self.stage_control.count())}
        self._flow_update('context', 'set_context', getattr(getattr(self.session, 'track', None), 'codec', '') if ready else '', self.state.stage, statuses)
        current = statuses[self.state.stage]
        self.act_stage_comparison.setEnabled(ready and statuses['reconstruction'].can_request)
        self.act_syntax_search.setEnabled(ready)
        self.act_stage_comparison.setToolTip(statuses['reconstruction'].reason)
        cache_status = getattr(self.session, 'stage_cache_status_zh', None)
        self._flow_update('cache', 'set_cache_note', self.state.stage != 'final', cache_status(self.state.current_frame)
            if callable(cache_status) and current.state.value == 'verified'
            else '首次采集需读取目标帧之前的参考画面，可取消；已分析帧可复用缓存。')
        analysis_status = self._analysis_status()
        self.stage_note.setText(f' 阶段：{current.label} · 块：{analysis_status.label}')
        self.stage_note.setToolTip(f'阶段：{current.reason}\n块分析：{analysis_status.reason}')
        self.analysis_control.setToolTip(f'{analysis_status.label}：{analysis_status.reason}')
        for i in range(self.analysis_control.count()):
            key = self.analysis_control.itemData(i)
            if key not in ('picture', 'custom'):
                status = self._analysis_status(OverlayKind(key))
                item = self.analysis_control.model().item(i)
                item.setEnabled(status.state.value != 'backend_missing')
                item.setToolTip(f'{status.label}：{status.reason}')
        self.reference_panel.scan.setEnabled(ready and self.state.stage == 'final')
        self.stage_control.setEnabled(ready)
        self.analysis_control.setEnabled(ready)
        for i in range(1, self.stage_control.count()):
            item = self.stage_control.model().item(i)
            status = statuses[self.stage_control.itemData(i)]
            item.setEnabled(ready and status.can_request)
            item.setToolTip(f'{status.label}：{status.reason}')
        self.btn_play.setEnabled(ready)
        self.seek.setEnabled(ready)
        self.frame_number.setEnabled(ready)
        with QSignalBlocker(self.frame_number):
            self.frame_number.setMaximum(max(0, self.session.frame_count - 1) if ready else 0)
            self.frame_number.setValue(self._sequence_position())
        self.act_bookmark.setChecked(self.state.current_frame in self._bookmarks)
        if not ready:
            self.stream_summary.setText("打开码流，开始逐帧分析")
            self.stream_summary.setToolTip("")
            return
        track = getattr(self.session, 'track', None)
        source = getattr(self.session, 'source', None)
        if track is None or source is None:
            return
        fields = (
            ("容器", source.container.value),
            ("轨道", track.index),
            ("编码", track.codec.upper()),
            ("规格", track.profile),
            ("分辨率", track.resolution_zh),
            ("帧率", f"{float(track.frame_rate):.3f} fps" if track.frame_rate else None),
            ("帧数", f"{self.session.frame_count:,}"),
            ("像素格式", track.pixel_format),
            ("位深", track.bit_depth),
            ("文件大小", labels.format_bytes(source.size_bytes)),
            ("时长", f"{source.duration_sec:.3f} s" if source.duration_sec is not None else None),
        )
        summary = [source.path.name, ""] + [
            f"{key}  {value if value is not None else '—'}" for key, value in fields]
        summary.extend(self._stream_diagnostics)
        self.stream_summary.setText("\n".join(summary))
        self.stream_summary.setToolTip(str(source.path))
        summary = getattr(self.session, 'cache_summary_zh', None)
        if callable(summary):
            self.lbl_cache.setText("缓存")
            self.lbl_cache.setToolTip(summary())

    def _set_stream_diagnostics(self, entries):
        from collections import defaultdict
        groups = defaultdict(lambda: [0, 0, None])
        random_access = []
        quantizers = []
        for entry in entries:
            group = groups[entry.frame_type.value]
            group[0] += 1
            group[1] += entry.size_bytes
            if group[2] is None:
                group[2] = entry.decode_order
            if entry.is_idr:
                random_access.append(entry.decode_order)
            if entry.slice_qp is not None:
                quantizers.append(entry.slice_qp)
        self._stream_diagnostics = ['']
        self.stream_jumps.clear()
        self.stream_jumps.addItem('跳到诊断帧…', None)
        for kind, (count, total, first) in sorted(groups.items()):
            self._stream_diagnostics.append(f'{kind} 帧  {count:,} · 平均 {labels.format_bytes(round(total/count))}')
            self.stream_jumps.addItem(f'首个 {kind} 帧 · D{first}', first)
        gaps = [b-a for a, b in zip(random_access, random_access[1:])]
        if gaps:
            self._stream_diagnostics.append(f'随机访问帧间距  {min(gaps)}–{max(gaps)} 帧')
            self.stream_jumps.addItem(f'首个随机访问帧 · D{random_access[0]}', random_access[0])
        if quantizers:
            self._stream_diagnostics.append(f'索引 QP / QIndex  {min(quantizers):g}–{max(quantizers):g}')

    def _jump_to(self, frame):
        if self.session is not None:
            self.playback.pause()
            self.goto_position(frame)

    def _step_keyframe(self, direction):
        if self.session is None:
            return
        frames = sorted(self._navigation().position(n) for n in self._keyframes) if self.state.display_order else self._keyframes
        current = self._sequence_position()
        index = bisect_left(frames, current) - 1 if direction < 0 else bisect_right(frames, current)
        if 0 <= index < len(frames):
            self._jump_to(frames[index])
        else:
            self.statusBar().showMessage("该方向没有已识别的随机访问帧", 3000)

    def _opacity_changed(self, value):
        self.playback.pause()
        self.state.overlay_opacity = value / 100
        self.opacity_label.setText(f"{value}%")
        self._opacity_timer.start()

    def _display_options_changed(self, *_):
        self.playback.pause()
        self.state.component = self.component_control.currentText()
        self.state.color_matrix = self.matrix_control.currentData()
        self.state.full_range = self.act_full_range.isChecked()
        if self.state.component!='YUV':
            self.samples_panel.component.setCurrentText(self.state.component)
        if self.session is not None:
            self.goto_frame(self.state.current_frame)

    def _toggle_bookmark(self):
        if self.session is None:
            return
        frame = self.state.current_frame
        if frame in self._bookmarks:
            self._bookmarks.remove(frame)
            self._bookmark_notes.pop(frame, None)
        else:
            self._bookmarks.add(frame)
        self._update_bookmark_menu()
        self._sync_workbench()

    def _edit_bookmark(self, use_range=False):
        if self.session is None:
            return
        frame = self.state.current_frame
        start, end, display = self._timeline_range if use_range else (frame, frame, self.state.display_order)
        previous = self._bookmark_notes.get(start)
        label = f'D{start}' + (f' 至 D{end}' if end != start else '')
        note, ok = QInputDialog.getText(self, '帧标记备注', label, text=previous[2] if previous else '')
        if ok:
            self._bookmarks.add(start)
            self._bookmark_notes[start] = (end, display, note[:1000])
            self._update_bookmark_menu()
            self._sync_workbench()

    def _jump_to_bookmark(self, start):
        note = self._bookmark_notes.get(start)
        if note:
            end, display, text = note
            self.act_display_order.setChecked(display and self._navigation().display_ready)
            self.thumbnails.set_range(start, end)
            self.statusBar().showMessage(text or f'D{start} 至 D{end}', 6000)
        self._jump_to_decode(start)

    def _update_bookmark_menu(self):
        self.thumbnails.set_bookmarks(self._bookmarks)
        self.bookmark_menu.clear()
        if not self._bookmarks:
            self.bookmark_menu.addAction("当前码流暂无标记（Ctrl+B）").setEnabled(False)
        for frame in sorted(self._bookmarks):
            entry = self.session.index.entry(frame) if self.session is not None and self.session.index else None
            display = getattr(entry, "display_order", None)
            label = f"D{frame} · S{display if display is not None else '—'}"
            note = self._bookmark_notes.get(frame)
            if note:
                end, _, text = note
                label += (f' → D{end}' if end != frame else '') + (f' · {text}' if text else '')
            self.bookmark_menu.addAction(label, lambda checked=False, f=frame: self._jump_to_bookmark(f))

        self.bookmark_menu.addSeparator()
        self.bookmark_menu.addAction('编辑当前帧备注', lambda: self._edit_bookmark()).setEnabled(self.session is not None)
        action = self.bookmark_menu.addAction('保存所选区间…', lambda: self._edit_bookmark(True))
        action.setEnabled(self._timeline_range is not None)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        from pathlib import Path
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = Path(urls[0].toLocalFile())
            if path.is_file():
                self.open_file(path)
                event.acceptProposedAction()
