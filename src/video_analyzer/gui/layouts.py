"""Dock arrangements for common analysis tasks."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDockWidget, QToolBar, QToolButton


class LayoutMixin:
    def _build_layout_presets(self, menu):
        presets = menu.addMenu('任务布局')
        self.layout_actions = {}
        for number, (key, title) in enumerate((('browse', '码流浏览'), ('blocks', '块分析与图例'),
                                                ('stages', '解码阶段与采样')), 1):
            action = presets.addAction(title)
            action.setShortcut(QKeySequence(f'Ctrl+{number}'))
            action.triggered.connect(lambda checked=False, key=key: self.apply_layout_preset(key))
            self.layout_actions[key] = action
        picker = QToolButton(self)
        picker.setText('任务布局')
        picker.setMenu(presets)
        picker.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.workbench_toolbar.addSeparator()
        self.workbench_toolbar.addWidget(picker)
        toolbars = menu.addMenu('工具栏')
        for toolbar in self.findChildren(QToolBar):
            toolbars.addAction(toolbar.toggleViewAction())
        # Establish the startup task before the first show. Exposing every dock
        # even briefly lets their combined minimum height clamp the first resize;
        # hiding those docks later does not shrink that enlarged window again.
        # Saved desktop preferences may still replace this initial arrangement.
        self.apply_layout_preset('browse')

    def apply_layout_preset(self, key):
        if key not in ('browse', 'blocks', 'stages'):
            raise ValueError('未知布局')
        updates = self.updatesEnabled()
        self.setUpdatesEnabled(False)
        try:
            self._apply_layout_preset(key)
        finally:
            self._task_resizing = False
            self.setUpdatesEnabled(updates)
            self.layout().activate()

    def _apply_layout_preset(self, key):
        self._task_resizing = True
        if self.act_focus.isChecked():
            self.act_focus.setChecked(False)
        # Arrange only visible task panels. Restoring the all-panels layout first
        # temporarily imposes its minimum height and can enlarge a small window.
        for dock in self.findChildren(QDockWidget):
            dock.hide()
        # Filmstrip occupies its own top row rather than competing with statistics tabs.
        self.removeDockWidget(self.thumb_dock)
        self.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, self.thumb_dock)
        self.thumb_dock.show()
        for dock, area in (
            (self.stream_dock, Qt.DockWidgetArea.LeftDockWidgetArea),
            (self.syntax_dock, Qt.DockWidgetArea.BottomDockWidgetArea),
            (self.hex_dock, Qt.DockWidgetArea.BottomDockWidgetArea),
        ):
            self.removeDockWidget(dock)
            self.addDockWidget(area, dock)
            dock.show()
        self.splitDockWidget(self.syntax_dock, self.hex_dock, Qt.Orientation.Horizontal)
        self.resizeDocks([self.syntax_dock, self.hex_dock], [425, 425], Qt.Orientation.Horizontal)
        self.resizeDocks([self.syntax_dock], [max(140, self.height() // 4)], Qt.Orientation.Vertical)
        self.resizeDocks([self.stream_dock], [185], Qt.Orientation.Horizontal)
        primary, secondary = {
            'browse': (self.blocks_dock, None),
            'blocks': (self.blocks_dock, self.legend_dock),
            'stages': (self.flow_dock, self.samples_dock),
        }[key]
        self.removeDockWidget(primary)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, primary)
        primary.show()
        if secondary:
            self.removeDockWidget(secondary)
            self.splitDockWidget(primary, secondary, Qt.Orientation.Vertical)
            secondary.show()
            self.resizeDocks([primary, secondary], [250, 200], Qt.Orientation.Vertical)
        width = max(320, min(480, round(self.width() * .29)))
        self.resizeDocks([primary], [width], Qt.Orientation.Horizontal)
        self._set_frame_drawer('hidden' if self.height() < 1000 else 'compact', automatic=True)
        # Keep common navigation/mode controls in two rows; detailed display controls remain in the menu.
        for toolbar in self.findChildren(QToolBar):
            toolbar.setVisible(toolbar.objectName() not in ('layer_toolbar', 'display_toolbar'))
        self._task_primary = primary
        self._drawer_auto = True
        self._task_resizing = False
        self._adapt_task_geometry()
        self._follow_strip_frame()
        self._schedule_previews()

    def _adapt_task_geometry(self):
        if (getattr(self, '_task_resizing', False) or getattr(self, '_focus_transition', False) or
            (getattr(self, 'act_focus', None) is not None and self.act_focus.isChecked()) or
            not getattr(self, '_task_primary', None)):
            return
        self._task_resizing = True
        try:
            width = max(300, min(480, round(self.width()*.29)))
            target = (self._task_primary, width)
            if getattr(self, '_last_task_width', None) != target:
                self.resizeDocks([self._task_primary], [width], Qt.Orientation.Horizontal)
                self._last_task_width = target
            if getattr(self, '_drawer_auto', False):
                self._set_frame_drawer('hidden' if self.height() < 1000 else 'compact', automatic=True)
        finally:
            self._task_resizing = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adapt_task_geometry()
