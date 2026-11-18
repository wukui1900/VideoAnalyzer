"""Two independently owned decoding sessions with explicit display-order alignment."""
from pathlib import Path
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLabel, QVBoxLayout, QWidget
from video_analyzer.core.block_comparison import compare_block
from video_analyzer.core.color import frame_to_rgb
from video_analyzer.core.navigation import FrameNavigation
from video_analyzer.core.reference import compare_frames
from video_analyzer.gui.views.picture_view import PictureView, numpy_to_qimage
from video_analyzer.gui.rendering import build_overlay_image
from video_analyzer.models.enums import OverlayKind
from video_analyzer.gui.views.block_detail import block_rows
from video_analyzer.gui.workers import CleanupWorker, IterWorker, Worker


class StreamComparisonMixin:
    def _build_stream_comparison(self, menu):
        self._second_session = None
        self._second_offset = 0
        self._second_blocks = None
        self._second_frame_key = None
        self._second_frame_pair = None
        self._second_panel = QWidget(self)
        layout = QVBoxLayout(self._second_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self.second_caption = QLabel()
        self.second_caption.setWordWrap(True)
        layout.addWidget(self.second_caption)
        self.second_picture = PictureView(self)
        layout.addWidget(self.second_picture, 1)
        self._second_panel.hide()
        self.picture_splitter.addWidget(self._second_panel)
        self.second_picture.block_clicked.connect(self._on_block_clicked)
        for source, target in ((self.picture, self.second_picture), (self.second_picture, self.picture)):
            source.scale_changed.connect(lambda _, a=source, b=target: self._match_comparison_view(a, b))
            for scrollbar in (source.horizontalScrollBar(), source.verticalScrollBar()):
                scrollbar.valueChanged.connect(lambda _, a=source, b=target: self._match_comparison_view(a, b))
        comparison = menu.addMenu('双码流对照')
        comparison.addAction('打开第二路码流…', self._choose_second_stream)
        comparison.addAction('设置显示序偏移…', self._set_second_offset)
        comparison.addAction('关闭第二路码流', self._close_second_stream)

    def _match_comparison_view(self, source, target):
        if self._second_session is None or source._base_item.pixmap().isNull() or target._base_item.pixmap().isNull():
            return
        center = source.mapToScene(source.viewport().rect().center())
        with (QSignalBlocker(target),
              QSignalBlocker(target.horizontalScrollBar()),
              QSignalBlocker(target.verticalScrollBar())):
            if abs(target.scale_factor - source.scale_factor) > 1e-6:
                target.set_scale(source.scale_factor)
            target.centerOn(center)

    def _choose_second_stream(self):
        if self.session is None:
            self.statusBar().showMessage('请先打开主码流', 4000)
            return
        path, _ = QFileDialog.getOpenFileName(self, '打开第二路码流')
        if path:
            self._open_second_stream(Path(path))

    def _open_second_stream(self, path):
        self._invalidate('second_open')
        prepared = {}

        def prepare(*, cancel=None):
            from video_analyzer.core.preparation import prepare_session
            value = yield from prepare_session(path, cancel=cancel)
            try:
                index = value.session.ensure_full_index(cancel=cancel)
                prepared['value'] = value.session, FrameNavigation.from_entries(index.entries)
            except BaseException:
                value.session.close()
                raise

        def show(value):
            self._close_second_stream(cancel_open=False)
            self._second_session, self._second_navigation = value
            self._second_offset = 0
            self._second_panel.show()
            if not self._navigation().display_ready and self.session.index.is_light:
                self._request_full_analysis()
                return
            self._refresh_second_stream()

        worker = IterWorker(prepare, result_getter=lambda: prepared.get('value'),
                            result_disposer=lambda pair: pair[0].close())
        self._submit(worker, 'second_open', show,
                     failed=lambda reason: self.statusBar().showMessage(f'第二路打开失败 · {reason}', 8000))

    def _close_second_stream(self, *, cancel_open=True):
        if cancel_open:
            self._invalidate('second_open')
        self._invalidate('second_frame')
        self._second_blocks = self._second_frame_key = self._second_frame_pair = None
        self.second_picture.clear()
        self._second_panel.hide()
        self.blocks_panel.secondary_summary.hide()
        if self._second_session is not None:
            self.runner.submit(CleanupWorker(self._second_session.close))
            self._second_session = None

    def _set_second_offset(self):
        if self._second_session is None:
            return
        value, ok = QInputDialog.getInt(self, '双码流显示序对齐', '第二路序号 = 主路序号 + 偏移',
                                        self._second_offset, -2147483647, 2147483647)
        if ok:
            self._second_offset = value
            self._refresh_second_stream()

    def _refresh_second_stream(self):
        second = self._second_session
        if second is None:
            return
        self._invalidate('second_frame')
        self._second_blocks = self._second_frame_key = self._second_frame_pair = None
        self.second_picture.clear()
        entry = self.session.index.entry(self.state.current_frame)
        if self._displayed_frame != self.state.current_frame:
            self.second_caption.setText('等待主路当前帧')
            return
        if self.state.stage != 'final' or entry is None or entry.display_order is None:
            self.second_caption.setText('双码流对照需要主路最终重建及可信显示序')
            return
        position = entry.display_order + self._second_offset
        if not self._second_navigation.display_ready or not 0 <= position < second.frame_count:
            self.second_caption.setText('第二路显示序未知或超出偏移后的范围')
            return
        target = self._second_navigation.decode_at(position)
        primary = self.session
        primary_no = entry.decode_order
        component, matrix, full_range = self.state.component, self.state.color_matrix, self.state.full_range
        kinds = tuple(OverlayKind(value) for value in self.state.overlays)
        inspect = bool(kinds or self._selected_pixel)
        chroma, opacity, quantizer = self.state.show_chroma_tree, self.state.overlay_opacity, self.state.quantizer_style
        self.second_caption.setText(f'第二路 S{position} / D{target} · 正在解码…')

        def render(*, cancel=None):
            with second.lease():
                left = primary.frame(primary_no, cancel=cancel)
                right = second.frame(target, cancel=cancel)
                if not right.ok:
                    raise ValueError(right.error_zh)
                try:
                    quality = ' · '.join(f'{p.component} ' + ('∞' if p.exact else f'{p.psnr_db:.2f} dB')
                                         for p in compare_frames(left, right))
                except ValueError as exc:
                    quality = str(exc)
                image = numpy_to_qimage(frame_to_rgb(right, component=component, matrix=matrix, full_range=full_range))
                blocks = None
                overlay = annotations = None
                if kinds:
                    result = build_overlay_image(second, target, kinds, chroma, opacity,
                                                 screen_annotations=True, quantizer_style=quantizer, cancel=cancel)
                    _, overlay, _, blocks, *parts = result
                    annotations = parts[0] if parts else None
                elif inspect:
                    blocks = (second.chroma_blocks(target, cancel=cancel) if chroma
                              else second.blocks(target, cancel=cancel))
                return left, right, image, quality, blocks, overlay, annotations

        def show(value):
            left, frame, image, quality, blocks, overlay, annotations = value
            self._second_frame_pair = left, frame
            with (QSignalBlocker(self.second_picture),
                  QSignalBlocker(self.second_picture.horizontalScrollBar()),
                  QSignalBlocker(self.second_picture.verticalScrollBar())):
                self.second_picture.set_frame(frame, image=image)
                self.second_picture.set_scale(self.picture.scale_factor)
                self.second_picture.centerOn(self.picture.mapToScene(self.picture.viewport().rect().center()))
            self._second_frame_key = (primary_no, target)
            self._second_blocks = blocks
            self.second_picture.set_blocks(blocks)
            self.second_picture.set_overlay(overlay)
            self.second_picture.set_annotations(annotations)
            alignment = f'显示序偏移 {self._second_offset:+d}'
            if primary.track.frame_rate and second.track.frame_rate and primary.track.frame_rate != second.track.frame_rate:
                alignment += ' · 两路标称帧率不同'
            caption = f'{second.source.path.name} · S{position} / D{target} · {alignment}\n{quality}'
            self.second_caption.setText(caption)
            self.second_picture.setToolTip(caption)
            self._update_second_block()

        self._submit(Worker(render), 'second_frame', show,
                     failed=lambda reason: self.second_caption.setText(f'双码流对照不可用 · {reason}'))

    def _update_second_block(self):
        if self._second_frame_key is None or self._selected_pixel is None:
            return
        primary_no, target = self._second_frame_key
        if primary_no != self.state.current_frame:
            return
        second = self._second_session
        if self._second_blocks is None:
            self._second_frame_key = None
            self._refresh_second_stream()
            return
        x, y = self._selected_pixel
        if not self._second_blocks.ok:
            self.blocks_panel.secondary_summary.setText(self._second_blocks.unavailable_reason_zh)
            self.blocks_panel.secondary_summary.show()
            return
        block = self._second_blocks.block_at(x, y) if self._second_blocks.ok else None
        unit = second.coding_unit_at(target, x, y) if block else None
        self.second_picture.select_block(block, unit)
        text = ('第二路同坐标 · ' + '  '.join(
            f'{key} {value}' for key, value in block_rows(block) if key in {'位置', '尺寸', '类型', 'QP'})
            if block else '第二路同坐标块不可用')
        selected = self.blocks_panel.block
        if selected is not None and self._second_frame_pair is not None:
            rect = selected.x, selected.y, selected.width, selected.height
            try:
                report = compare_block(*self._second_frame_pair, rect)
                psnr = ' · '.join(f'{p.component} ' + ('∞' if p.exact else f'{p.psnr_db:.2f} dB')
                                  for p in report.planes)
                text += f'\n主路选块区域 PSNR · {psnr}'
            except ValueError as exc:
                text += f'\n块 PSNR 不可用 · {exc}'
        self.blocks_panel.secondary_summary.setText(text)
        self.blocks_panel.secondary_summary.show()
