"""Owned asynchronous stage comparison; late results never cross frame/session boundaries."""
from PySide6.QtGui import QAction, QKeySequence

from video_analyzer.core.stage_comparison import delta_statistics, preview_rgb
from video_analyzer.gui.views.picture_view import numpy_to_qimage
from video_analyzer.gui.views.stage_comparison import StageComparisonDialog
from video_analyzer.gui.workers import Worker


class StageComparisonMixin:
    def _build_stage_comparison(self,menu):
        self._comparison_dialog=None
        self._comparison_key=None
        self._comparison_loading_key=None
        self._comparison_cancelled_key=None
        self._comparison_render_options=None
        self.act_stage_comparison=QAction('阶段对照与重建算式…',self)
        self.act_stage_comparison.setShortcut(QKeySequence('Ctrl+Shift+D'))
        self.act_stage_comparison.triggered.connect(self._open_stage_comparison)
        menu.addAction(self.act_stage_comparison)
        self.samples_panel.component.currentTextChanged.connect(self._comparison_sample_component)

    def _comparison_identity(self,number=None):
        if self.session is None or self.session.index is None:
            return None
        return id(self.session),id(self.session.index),self.state.current_frame if number is None else number

    def _open_stage_comparison(self):
        self.playback.pause()
        if self._comparison_dialog is None:
            dialog=StageComparisonDialog(self)
            self._comparison_dialog=dialog
            dialog.component.setCurrentText(self.samples_panel.component.currentText())
            dialog.render_requested.connect(self._comparison_options_changed)
            dialog.component.currentTextChanged.connect(self.samples_panel.component.setCurrentText)
            dialog.point_selected.connect(self._on_block_clicked)
            dialog.region_selected.connect(self._comparison_region_selected)
            dialog.refresh_requested.connect(self._retry_stage_comparison)
            dialog.cancel_requested.connect(self._cancel_stage_comparison)
            dialog.finished.connect(self._stage_comparison_closed)
            if self.state.stage in ('pre_loop','deblocking','sao','alf'):
                dialog.mode.setCurrentIndex(1)
                dialog.pair.setCurrentIndex(('pre_loop','deblocking','sao','alf').index(self.state.stage))
        self._comparison_dialog.show()
        self._comparison_dialog.raise_()
        self._comparison_dialog.activateWindow()
        self._refresh_stage_comparison()

    def _stage_comparison_closed(self,*_):
        self._invalidate('stage_comparison')
        self._invalidate('stage_comparison_render')
        if self._comparison_dialog is not None:
            self._comparison_dialog.clear_data('已关闭')
        self._comparison_dialog=None
        self._comparison_key=None
        self._comparison_loading_key=None
        self._comparison_render_options=None
        self._comparison_cancelled_key=None

    def _reset_stage_comparison(self):
        self._invalidate('stage_comparison')
        self._invalidate('stage_comparison_render')
        self._comparison_key=None
        self._comparison_loading_key=None
        self._comparison_cancelled_key=None
        self._comparison_render_options=None
        dialog=self._comparison_dialog
        if dialog is not None:
            dialog.position=None
            dialog.luma_region=None
            dialog.header.setText('阶段对照 · 当前帧待就绪')
            dialog.clear_data('等待当前帧和完整映射就绪…')

    def _stage_comparison_frame_changing(self,number):
        if self._comparison_dialog is None:
            return
        identity=self._comparison_identity(number)
        known=self._comparison_key or (self._comparison_loading_key[:3] if self._comparison_loading_key else None)
        if number!=self.state.current_frame or (known is not None and known!=identity):
            self._reset_stage_comparison()

    def _retry_stage_comparison(self):
        self._comparison_cancelled_key=None
        self._comparison_render_options=None
        self._refresh_stage_comparison()

    def _cancel_stage_comparison(self):
        self._invalidate('stage_comparison')
        self._invalidate('stage_comparison_render')
        self._comparison_loading_key=None
        self._comparison_key=None
        self._comparison_render_options=None
        self._comparison_cancelled_key=self._comparison_identity()
        if self._comparison_dialog is not None:
            self._comparison_dialog.clear_data('阶段对照已取消，点击“重新获取”可重试')

    def _comparison_options_changed(self):
        self._comparison_cancelled_key=None
        self._refresh_stage_comparison()

    def _comparison_playback_changed(self):
        dialog=getattr(self,'_comparison_dialog',None)
        if dialog is None:
            return
        if self.playback.state.playing:
            self._reset_stage_comparison()
            dialog.status.setText('播放中暂停阶段对照；暂停播放后获取当前帧')
        else:
            self._refresh_stage_comparison()

    def _comparison_sample_component(self,text):
        if self._comparison_dialog is not None:
            self._comparison_dialog.component.setCurrentText(text)

    def _refresh_stage_comparison(self):
        dialog=self._comparison_dialog
        if dialog is None or not dialog.isVisible():
            return
        if self.playback.state.playing:
            dialog.clear_data('播放中暂停阶段对照；暂停播放后获取当前帧')
            return
        identity=self._comparison_identity()
        if identity is None:
            dialog.clear_data('请先打开 VVC 码流')
            return
        if self._comparison_cancelled_key==identity:
            return
        signals=dialog.mode.currentData()=='reconstruction'
        status=self._stage_status('prediction' if signals else 'reconstruction')
        if not status.can_request:
            dialog.clear_data(status.reason)
            return
        if self._displayed_frame!=self.state.current_frame:
            dialog.clear_data('等待当前帧就绪…')
            return
        if self._comparison_key==identity and dialog.snapshot is not None and (not signals or dialog.snapshot.has_signals):
            self._sync_stage_comparison_selection()
            self._render_stage_comparison()
            return
        if self._comparison_loading_key is not None and self._comparison_loading_key[:3]==identity:
            if not signals or self._comparison_loading_key[3]:
                return
        self._invalidate('stage_comparison_render')
        self._comparison_key=None
        self._comparison_render_options=None
        self._comparison_loading_key=(*identity,signals)
        dialog.clear_data('正在获取真实阶段平面并核对最终像素…',busy=True)
        session,number=self.session,self.state.current_frame
        entry=session.index.entry(number)
        dialog.header.setText(f"{session.source.path.name} · D{number} / S{entry.display_order if entry.display_order is not None else '—'} / POC {entry.poc}")
        def ready(snapshot):
            self._comparison_loading_key=None
            self._comparison_key=identity
            dialog.set_snapshot(snapshot)
            if dialog.component.currentText()!=self.samples_panel.component.currentText():
                self.samples_panel.component.setCurrentText(dialog.component.currentText())
            self._sync_stage_comparison_selection()
            self._render_stage_comparison()
        def failed(message):
            self._comparison_loading_key=None
            dialog.clear_data(f'阶段对照不可用：{message}')
        self._submit(Worker(session.stage_snapshot,number,signals=signals),'stage_comparison',ready,
                     failed=failed,cancelled=self._cancel_stage_comparison)

    def _render_stage_comparison(self):
        dialog=self._comparison_dialog
        if dialog is None or dialog.snapshot is None or self._comparison_key!=self._comparison_identity():
            return
        snapshot=dialog.snapshot
        mode,component,pair,gain=dialog.mode.currentData(),dialog.component.currentText(),tuple(dialog.pair.currentData()),dialog.gain.currentData()
        rect=dialog.luma_region
        options=(id(snapshot),mode,component,pair,gain,rect)
        if options==self._comparison_render_options:
            return
        self._comparison_render_options=options
        self._invalidate('stage_comparison_render')
        dialog.clear_render('正在生成同坐标对照…')
        def render(*,cancel=None):
            frames=snapshot.view_frames(mode,component,pair,cancel=cancel)
            images=tuple(numpy_to_qimage(preview_rgb(frame,gain=gain,cancel=cancel)) for frame in frames)
            stats=(delta_statistics(frames[-1].planes[0],snapshot.component_rect(component,rect),cancel=cancel)
                   if mode=='difference' else None)
            cancel.raise_if_cancelled()
            return frames,images,stats
        def ready(result):
            dialog.show_render(*result)
        def failed(message):
            self._comparison_render_options=None
            dialog.clear_render(f'对照预览不可用：{message}')
        self._submit(Worker(render),'stage_comparison_render',ready,failed=failed,
                     cancelled=self._cancel_stage_comparison)

    def _sync_stage_comparison_selection(self):
        dialog=getattr(self,'_comparison_dialog',None)
        if dialog is None or dialog.snapshot is None or self._comparison_key!=self._comparison_identity():
            return
        position=self._selected_pixel
        try:
            if position is not None:
                dialog.snapshot.component_point(dialog.component.currentText(),*position)
        except ValueError:
            position=None
        dialog.set_position(position)
        rect=self.picture.region
        try:
            dialog.snapshot.component_rect(dialog.component.currentText(),rect)
        except ValueError:
            rect=None
        changed=dialog.luma_region!=rect
        dialog.set_region(rect)
        if changed and dialog.mode.currentData()=='difference':
            self._render_stage_comparison()

    def _comparison_region_selected(self,rect):
        self.picture.set_region(rect)
        self._refresh_region()
        self._update_selection_summary()
