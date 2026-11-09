"""工作台操作与布局，分析和解码仍由会话及异步任务提供。"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import QComboBox, QDockWidget, QLabel, QSlider, QSpinBox, QToolBar

from video_analyzer.gui.theme import WORKBENCH_STYLE
from video_analyzer.models.enums import OverlayKind


class WorkbenchMixin:
    def _build_workbench(self):
        self.setStyleSheet(WORKBENCH_STYLE)
        self.picture.setBackgroundBrush(QColor("#0b121b"))
        self.setDockNestingEnabled(True)
        self.setAnimated(False)
        self.setAcceptDrops(True)
        self._keyframes = []
        self._bookmarks = set()
        self._navigation_actions = []
        toolbar = QToolBar("分析工作台", self)
        toolbar.setObjectName("analysis_toolbar")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        self.workbench_toolbar = toolbar

        def action(text, slot, shortcut=None, needs_stream=False):
            act = QAction(text, self)
            act.triggered.connect(slot)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            toolbar.addAction(act)
            if needs_stream:
                act.setEnabled(False)
                self._navigation_actions.append(act)
            return act

        action("打开码流", self.open_file_dialog)
        toolbar.addSeparator()
        action("首帧", lambda: self._jump_to(0), "Home", True)
        action("上一关键帧", lambda: self._step_keyframe(-1), "Ctrl+Left", True)
        action("上一帧", lambda: self.step_frame(-1), needs_stream=True)
        action("下一帧", lambda: self.step_frame(1), needs_stream=True)
        action("下一关键帧", lambda: self._step_keyframe(1), "Ctrl+Right", True)
        action("末帧", lambda: self._jump_to(self.session.frame_count - 1), "End", True)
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
        legend = analysis.addAction('分析图例')
        legend.triggered.connect(lambda: (self.legend_dock.show(), self.legend_dock.raise_()))
        self.stage_note = QLabel(' 最终重建 · 按需解码')
        analysis.addWidget(self.stage_note)

        panels = self.menuBar().addMenu("工作区")
        for dock in self.findChildren(QDockWidget):
            panels.addAction(dock.toggleViewAction())
        panels.addSeparator()
        self.resizeDocks([self.syntax_dock], [400], Qt.Orientation.Horizontal)
        self.resizeDocks([self.frames_dock], [230], Qt.Orientation.Vertical)
        self._default_layout = self.saveState()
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
        self._build_workspace_actions(panels)
        self._build_layout_presets(panels)
        self._build_stage_comparison(panels)
        self._build_syntax_search(panels)
        self._build_canvas_controls()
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
        self.flow_panel.set_context(getattr(getattr(self.session, 'track', None), 'codec', '') if ready else '', self.state.stage, statuses)
        current = statuses[self.state.stage]
        self.act_stage_comparison.setEnabled(ready and statuses['reconstruction'].can_request)
        self.act_syntax_search.setEnabled(ready)
        self.act_stage_comparison.setToolTip(statuses['reconstruction'].reason)
        cache_status = getattr(self.session, 'stage_cache_status_zh', None)
        self.flow_panel.cache_note.setVisible(self.state.stage != 'final')
        self.flow_panel.cache_note.setText(cache_status(self.state.current_frame)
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
            return
        track = getattr(self.session, 'track', None)
        source = getattr(self.session, 'source', None)
        if track is None or source is None:
            return
        self.stream_summary.setText(
            f"{self.session.source.path.name}   ·   {track.codec.upper()}   ·   "
            f"{track.width or '—'} × {track.height or '—'}   ·   "
            f"{self.session.frame_count:,} 帧   ·   {track.pixel_format or '像素格式未知'}"
        )
        self.stream_summary.setToolTip(str(self.session.source.path))
        summary = getattr(self.session, 'cache_summary_zh', None)
        if callable(summary):
            self.lbl_cache.setText("缓存")
            self.lbl_cache.setToolTip(summary())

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
        else:
            self._bookmarks.add(frame)
        self._update_bookmark_menu()
        self._sync_workbench()

    def _update_bookmark_menu(self):
        self.thumbnails.set_bookmarks(self._bookmarks)
        self.bookmark_menu.clear()
        if not self._bookmarks:
            self.bookmark_menu.addAction("当前码流暂无标记（Ctrl+B）").setEnabled(False)
        for frame in sorted(self._bookmarks):
            entry = self.session.index.entry(frame) if self.session is not None and self.session.index else None
            display = getattr(entry, "display_order", None)
            self.bookmark_menu.addAction(f"D{frame} · S{display if display is not None else '—'}", lambda f=frame: self._jump_to_decode(f))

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
