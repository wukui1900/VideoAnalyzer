"""Region measurement consumes the currently shown native stage, never re-decodes."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from video_analyzer.core.region import region_statistics
from video_analyzer.core.stages import STAGE_LABELS
from video_analyzer.gui.workers import Worker


class RegionMixin:
    def _build_region_panel(self):
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        self.region_summary = QLabel('按住 Shift 在画面拖动选择区域；统计使用当前阶段原始采样值。')
        self.region_summary.setWordWrap(True)
        self.region_values = QLabel('')
        self.region_values.setWordWrap(True)
        self.region_values.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.region_copy = QPushButton('复制区域统计')
        self.region_copy.setEnabled(False)
        self.region_copy.clicked.connect(lambda: QApplication.clipboard().setText(self._region_tsv))
        clear = QPushButton('清除选区')
        clear.clicked.connect(self._clear_region)
        for widget in (self.region_summary, self.region_values, self.region_copy, clear):
            layout.addWidget(widget)
        layout.addStretch()
        self.region_dock = self._add_dock('区域统计', panel, Qt.DockWidgetArea.RightDockWidgetArea)
        self.picture.region_selected.connect(self._region_selected)
        self._region_tsv = ''

    def _clear_region(self):
        self._invalidate('region')
        self.picture.set_region(None)
        self._update_selection_summary()
        self.region_values.clear()
        self.region_copy.setEnabled(False)
        self.region_summary.setText('按住 Shift 在画面拖动选择区域；统计使用当前阶段原始采样值。')

    def _region_selected(self, rect):
        self.playback.pause()
        self.region_dock.show()
        self.region_dock.raise_()
        self._refresh_region()
        self._update_selection_summary()

    def _refresh_region(self):
        self._invalidate('region')
        frame, rect = self.samples_panel.frame, self.picture.region
        self.region_copy.setEnabled(False)
        self.region_values.clear()
        if frame is None or rect is None:
            return
        stage, number = self.state.stage, frame.decode_order
        self.region_summary.setText(f'帧 {number} · {STAGE_LABELS[stage]} · 区域 {rect} · 正在统计…')

        def ready(rows):
            self.region_summary.setText(f'帧 {number} · {STAGE_LABELS[stage]} · 亮度区域 {rect}')
            self.region_values.setText('\n'.join(
                f"{r['component']}: {r['count']:,} 样本 · min {r['minimum']} · max {r['maximum']} · "
                f"mean {r['mean']:.4f} · σ {r['stddev']:.4f}" for r in rows))
            self._region_tsv = f'frame\tstage\tluma_rect\n{number}\t{stage}\t{rect}\n' + \
                'component\tplane_rect\tsamples\tmin\tmax\tmean\tstddev\n' + '\n'.join(
                    f"{r['component']}\t{r['rect']}\t{r['count']}\t{r['minimum']}\t{r['maximum']}\t{r['mean']}\t{r['stddev']}" for r in rows)
            self.region_copy.setEnabled(True)
        self._submit(Worker(region_statistics, frame, rect), 'region', ready,
                     failed=lambda message: self.region_summary.setText(message))
