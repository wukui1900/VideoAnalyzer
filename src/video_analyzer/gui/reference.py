"""异步参考比较；结果遵守主窗口的请求归属与取消规则。"""
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QFileDialog

from video_analyzer.core.color import frame_to_rgb
from video_analyzer.core.reference import compare_session_frame, difference_rgb, raw_format
from video_analyzer.gui.views.picture_view import numpy_to_qimage
from video_analyzer.gui.workers import Worker


class ReferenceMixin:
    def start_full_reference_analysis(self):
        if self.session is None:
            self.reference_panel.summary.setText('请先打开码流')
            return
        self._analysis_cancelled = False
        if not self._request_full_analysis():
            self.reference_panel.summary.setText('当前已建立完整帧映射')

    def open_reference_dialog(self):
        if self.session is None:
            self.reference_panel.summary.setText('请先打开待分析码流')
            return
        path, _ = QFileDialog.getOpenFileName(self, '打开参考 YUV', '',
                                             '原始 YUV (*.yuv *.nv12);;所有文件 (*)')
        if path:
            self.configure_reference(Path(path))

    def configure_reference(self, path):
        self.playback.pause()
        self.reference_panel.path.setText(str(path))
        frame = self.samples_panel.frame
        self._reference_format = raw_format(frame) if frame is not None else None
        with QSignalBlocker(self.reference_panel.layout_control):
            self.reference_panel.layout_control.setCurrentIndex(1 if Path(path).suffix.lower() == '.nv12' else 0)
        self.reference_picture.show()
        self.reference_dock.show()
        self.reference_dock.raise_()
        self._reference_settings_changed()

    def close_reference(self):
        self._invalidate('reference')
        self._invalidate('reference_scan')
        if getattr(self, '_reference_scanning', False):
            self._reference_scanning = False
            self._set_busy(False)
        self.reference_panel.path.clear()
        self.reference_panel.summary.setText('参考文件已关闭')
        self.reference_panel.details.clear()
        self.reference_picture.clear()
        self.reference_picture.hide()
        self._reference_samples = None
        self._reference_format = None

    def _reference_settings_changed(self):
        self.playback.pause()
        self._invalidate('reference_scan')
        if getattr(self, '_reference_scanning', False):
            self._reference_scanning = False
            self._set_busy(False)
        self._refresh_reference()

    def _refresh_reference(self):
        self._invalidate('reference')
        self.reference_picture.clear()
        self._reference_samples = None
        panel = self.reference_panel
        if not panel.path.text() or self.session is None or self._displayed_frame != self.state.current_frame:
            return
        if self.state.stage != 'final':
            panel.summary.setText('参考 YUV 比较仅用于最终重建；请切换到最终重建阶段')
            return
        session, number, path = self.session, self.state.current_frame, Path(panel.path.text())
        layout, order, offset = panel.layout_control.currentData(), panel.order.currentData(), panel.offset.value()
        mode, gain = panel.mode.currentData(), panel.gain.value()
        component, matrix, full_range = self.state.component, self.state.color_matrix, self.state.full_range
        expected_format = getattr(self, '_reference_format', None)
        panel.summary.setText(f'正在比较解码帧 {number}…')

        def compare(*, cancel=None):
            actual, reference, report = compare_session_frame(session, path, number, layout=layout,
                                                             order=order, offset=offset,
                                                             expected_format=expected_format, cancel=cancel)
            if mode == 'reference':
                rgb = frame_to_rgb(reference, component=component, matrix=matrix, full_range=full_range)
            else:
                rgb = difference_rgb(actual, reference, component='Y' if component == 'YUV' else component, gain=gain)
            cancel.raise_if_cancelled()
            return actual, reference, report, numpy_to_qimage(rgb)

        def show(result):
            actual, reference, report, image = result
            self._reference_samples = actual, reference
            if self._reference_format is None:
                self._reference_format = raw_format(actual)
            scale = self.picture.scale_factor
            center = self.picture.mapToScene(self.picture.viewport().rect().center())
            with QSignalBlocker(self.reference_picture), \
                    QSignalBlocker(self.reference_picture.horizontalScrollBar()), \
                    QSignalBlocker(self.reference_picture.verticalScrollBar()):
                self.reference_picture.set_frame(reference, image=image)
                self.reference_picture.set_scale(scale)
                self.reference_picture.centerOn(center)
            panel.show_result(report)
            if mode == 'difference' and component == 'YUV':
                panel.summary.setText(panel.summary.text() + '\n差分预览当前显示 Y；选择 U/V 可查看色度差分。')

        self._submit(Worker(compare), 'reference', show,
                     failed=lambda message: panel.summary.setText(f'参考比较不可用：{message}'))

    def _reference_hovered(self, x, y):
        if self._reference_samples is not None:
            self.reference_panel.show_sample(*self._reference_samples, x, y)

    def find_reference_difference(self):
        if self.state.stage != 'final':
            self.reference_panel.summary.setText('首个差异查找仅用于最终重建；请先切换阶段')
            return
        if self.session is None or not self.reference_panel.path.text():
            self.reference_panel.summary.setText('请先打开码流与参考 YUV')
            return
        if not self.session.frame_count:
            self.reference_panel.summary.setText('没有可比较的帧，查找未执行')
            return
        self.playback.pause()
        session, panel = self.session, self.reference_panel
        path = Path(panel.path.text())
        layout, order, offset = panel.layout_control.currentData(), panel.order.currentData(), panel.offset.value()
        expected_format = getattr(self, '_reference_format', None)

        def scan(*, cancel=None):
            signature = expected_format
            for number in range(session.frame_count):
                cancel.raise_if_cancelled()
                actual, reference, report = compare_session_frame(session, path, number, layout=layout,
                                                                 order=order, offset=offset,
                                                                 expected_format=signature, cancel=cancel)
                current = raw_format(actual)
                if signature is not None and current != signature:
                    raise ValueError('码流格式中途改变；固定格式原始 YUV 不能继续自动对齐')
                signature = current
                worker.signals.progress.emit(number + 1)
                if not report['exact']:
                    return number
            return None

        def finished(number):
            self._reference_scanning = False
            self._set_busy(False)
            if number is None:
                panel.summary.setText(f'已比较全部 {session.frame_count} 帧，所有原始样本完全一致')
            else:
                self.goto_frame(number)
                self.statusBar().showMessage(f'首个不同的解码帧：{number}', 8000)

        def failed(message):
            self._reference_scanning = False
            self._set_busy(False)
            panel.summary.setText(f'查找未完成：{message}')

        worker = Worker(scan)
        self._reference_scanning = True
        self._set_busy(True, '正在查找首个样本差异…')
        self._submit(worker, 'reference_scan', finished, failed=failed,
                     progress=lambda number: panel.summary.setText(f'已检查 {number} / {session.frame_count} 帧'))
