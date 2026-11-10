"""Always-visible canvas actions and a pinned, elided selection context."""
from PySide6.QtCore import Qt, QSignalBlocker, QEvent
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMenu, QSizePolicy,
                              QSlider, QToolButton, QVBoxLayout, QWidget)
from video_analyzer.core.stages import STAGE_LABELS


class ContextLabel(QLabel):
    def set_context(self, text):
        self._context_text = text
        self.setToolTip(text)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(getattr(self, '_context_text', ''),
                     Qt.TextElideMode.ElideRight, max(20, self.width()-12)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()


class CanvasControlsMixin:
    def _build_canvas_controls(self):
        self._selected_pixel = None
        self._selected_block_summary = None
        self.frames_dock.installEventFilter(self)
        self.frames_dock.toggleViewAction().triggered.connect(lambda _: setattr(self, '_drawer_auto', False))
        panel = QWidget(self)
        panel.setObjectName('canvas_controls')
        column = QVBoxLayout(panel)
        column.setContentsMargins(6, 2, 6, 2)
        row = QHBoxLayout()
        row.setSpacing(5)
        row.addWidget(QLabel('分量'))
        self.canvas_component = QComboBox()
        self.canvas_component.addItems(['YUV', 'Y', 'U', 'V'])
        self.canvas_component.setToolTip('显示分量；不改变原始采样值')
        self.canvas_component.currentIndexChanged.connect(self.component_control.setCurrentIndex)
        self.component_control.currentIndexChanged.connect(self.canvas_component.setCurrentIndex)
        row.addWidget(self.canvas_component)

        def button(text, callback=None, action=None):
            widget = QToolButton()
            if action is not None:
                widget.setDefaultAction(action)
            else:
                widget.setText(text)
                if callback is not None:
                    widget.clicked.connect(callback)
            row.addWidget(widget)
            return widget
        button('', action=self.act_picture)
        button('', action=self.act_info)
        row.addWidget(QLabel('叠加'))
        self.canvas_opacity = QSlider(Qt.Orientation.Horizontal)
        self.canvas_opacity.setFixedWidth(60)
        self.canvas_opacity.setRange(0, 100)
        self.canvas_opacity.setValue(self.opacity_control.value())
        self.canvas_opacity.setToolTip('分析叠加层不透明度；不重新解码底图')
        self.canvas_opacity.valueChanged.connect(self.opacity_control.setValue)
        self.opacity_control.valueChanged.connect(self.canvas_opacity.setValue)
        row.addWidget(self.canvas_opacity)
        self.canvas_opacity_label = QLabel(f'{self.canvas_opacity.value()}%')
        self.canvas_opacity_label.setMinimumWidth(32)
        self.canvas_opacity.valueChanged.connect(lambda value: self.canvas_opacity_label.setText(f'{value}%'))
        row.addWidget(self.canvas_opacity_label)
        button('适应', self.picture.fit_to_window)
        button('1:1', self.picture.zoom_actual)
        self.drawer_button = button('详情 ▾')
        menu = QMenu(self.drawer_button)
        menu.addAction(self.act_stage_comparison)
        menu.addAction('放大原始采样表', self.samples_panel.open_large_view)
        menu.addAction('统计当前帧编码块', self.request_block_statistics)
        menu.addAction('放大固定选块', self._zoom_selected_block)
        menu.addAction('QP / QIndex 色标与范围…', self._edit_quantizer_style)
        density_menu = menu.addMenu('数值标注密度（QP / 引用）')
        self._annotation_group = QActionGroup(self)
        self.annotation_actions = {}
        for budget, text in ((0, '关闭数字'), (200, '稀疏'), (800, '标准'), (1600, '密集')):
            action = density_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(budget == self.state.label_budget)
            self._annotation_group.addAction(action)
            action.triggered.connect(lambda checked=False, budget=budget: self._set_label_budget(budget))
            self.annotation_actions[budget] = action
        menu.addAction('清除固定选择', self._clear_fixed_selection)
        menu.addAction(self.act_filmstrip)
        menu.addAction('帧表独立窗口', self._open_frame_window)
        menu.addSeparator()
        for label, mode in [('展开帧表', 'expanded'), ('紧凑帧表', 'compact'), ('隐藏帧表', 'hidden')]:
            menu.addAction(label, lambda checked=False, mode=mode: self._set_frame_drawer(mode))
        self.drawer_button.setMenu(menu)
        self.drawer_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        row.addStretch()
        column.addLayout(row)
        self.selection_summary = ContextLabel('请先打开码流')
        self.selection_summary.setObjectName('selection_summary')
        self.selection_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.selection_summary.setMinimumHeight(self.fontMetrics().height()+8)
        column.addWidget(self.selection_summary)
        self.centralWidget().layout().insertWidget(self.centralWidget().layout().indexOf(self.picture_splitter), panel)
        self.canvas_controls = panel
        self._update_selection_summary()

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'frames_dock', None) and event.type() == QEvent.Type.Close:
            self._drawer_auto = False
        return super().eventFilter(watched, event)

    def _sync_canvas_controls(self):
        if not hasattr(self, 'canvas_component'):
            return
        with QSignalBlocker(self.canvas_component):
            self.canvas_component.setCurrentIndex(self.component_control.currentIndex())
        with QSignalBlocker(self.canvas_opacity):
            self.canvas_opacity.setValue(self.opacity_control.value())
        self.canvas_opacity_label.setText(f'{self.opacity_control.value()}%')
        self.picture.set_label_budget(self.state.label_budget)
        self.annotation_actions[self.state.label_budget].setChecked(True)

    def _edit_quantizer_style(self):
        from video_analyzer.gui.views.quantizer_editor import edit_quantizer_style
        from video_analyzer.models.quantizer import QuantizerStyle
        style = QuantizerStyle.from_dict(self.state.quantizer_style)
        result = edit_quantizer_style(self, style, getattr(self.legend_panel, 'quantizer_range', None))
        if result is not None and result != style:
            self.state.quantizer_style = result.to_dict()
            self._refresh_overlays()

    def _set_label_budget(self, budget):
        self.picture.set_label_budget(budget)
        self.state.label_budget = budget
        self.annotation_actions[budget].setChecked(True)

    def _zoom_selected_block(self):
        blocks = getattr(self, '_visible_blocks', None)
        if (self._selected_pixel is None or blocks is None or not blocks.ok or
            self._displayed_frame != self.state.current_frame):
            self.statusBar().showMessage('请先在当前帧选中有真实数据的块', 3000)
            return
        self.picture.zoom_to_block(blocks.block_at(*self._selected_pixel))

    def _clear_fixed_selection(self):
        self._reset_block_comparison()
        self._invalidate('detail')
        self._pending_click = None
        self.samples_panel.set_position(0, 0)
        self._selected_pixel = None
        self._selected_block_summary = None
        self.picture.select_block(None)
        self.blocks_panel.clear_block()
        self._update_selection_summary()

    def _update_selection_summary(self):
        if not hasattr(self, 'selection_summary'):
            return
        if self.session is None:
            self.selection_summary.set_context('请先打开码流；单击固定像素/块，Shift 拖动选择区域')
            return
        entry = self.session.index.entry(self.state.current_frame) if self.session.index else None
        display = getattr(entry, 'display_order', None)
        poc = getattr(entry, 'poc', None)
        parts = [f'D{self.state.current_frame} / S{display if display is not None else "—"} / POC {poc if poc is not None else "—"}',
                 STAGE_LABELS[self.state.stage], self.state.component,
                 '色度树' if self.state.show_chroma_tree else '亮度树']
        if self._displayed_frame != self.state.current_frame:
            parts.append('画面待就绪')
        if getattr(self, '_selected_pixel', None) is not None:
            parts.append(f'固定像素 {self._selected_pixel}')
        else:
            parts.append('未固定选择')
        if getattr(self, '_selected_block_summary', None):
            parts.append(self._selected_block_summary)
        if self.picture.region:
            parts.append(f'ROI {self.picture.region}')
        self.selection_summary.set_context(' · '.join(parts))
        self._sync_stage_comparison_selection()

    def _open_frame_window(self):
        self._drawer_auto = False
        self.frames_dock.setFloating(True)
        self.frames_dock.show()
        self.frames_dock.raise_()
        area = self.screen().availableGeometry()
        self.frames_dock.resize(max(280, min(1000, area.width()-40)), max(260, min(600, area.height()-80)))

    def _set_frame_drawer(self, mode, *, automatic=False):
        if not automatic:
            self._drawer_auto = False
        if mode == 'hidden':
            self.frames_dock.hide()
            return
        table = self.frame_table.table
        rows = 5 if mode == 'expanded' else 1
        height = rows * table.verticalHeader().defaultSectionSize() + table.horizontalHeader().height() + 105
        if (automatic and getattr(self, '_automatic_drawer_height', None) == height
            and not self.frames_dock.isHidden() and not self.frames_dock.isFloating()):
            return
        if self.frames_dock.isFloating():
            self.frames_dock.setFloating(False)
        if self.tabifiedDockWidgets(self.frames_dock):
            self.removeDockWidget(self.frames_dock)
            self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.frames_dock)
        self.frames_dock.show()
        self.frames_dock.raise_()
        self.resizeDocks([self.frames_dock], [height], Qt.Orientation.Vertical)
        self._automatic_drawer_height = height
