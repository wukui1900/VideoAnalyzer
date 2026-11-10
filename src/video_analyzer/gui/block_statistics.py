"""Request ownership for current-frame coding metadata; block extraction is shared."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog
from video_analyzer.core.block_statistics import compute_block_statistics
from video_analyzer.gui.views.block_statistics import BlockStatisticsPanel
from video_analyzer.gui.workers import Worker


class BlockStatisticsMixin:
    def _build_block_statistics(self):
        self._pending_block_statistics=None
        self.block_stats_panel=BlockStatisticsPanel(self)
        self.block_stats_dock=self._add_dock('当前帧块统计',self.block_stats_panel,Qt.DockWidgetArea.RightDockWidgetArea)
        self.block_stats_dock.hide()
        self.block_stats_panel.requested.connect(self.request_block_statistics)
        self.block_stats_panel.cancel_requested.connect(self._cancel_block_statistics)
        self.block_stats_panel.export_requested.connect(self._export_block_statistics)

    def _clear_block_statistics(self,*,preserve_pending=False):
        self._invalidate('statistics')
        if not preserve_pending:self._pending_block_statistics=None
        self.block_stats_panel.clear()

    def _cancel_block_statistics(self):
        self._clear_block_statistics()
        if self._block_load_target is not None and not self._block_waiters:
            self._invalidate('blocks')
        self.block_stats_panel.clear('块统计已取消，可点击重试')

    def request_block_statistics(self):
        self.playback.pause();self._analysis_cancelled=False
        self.block_stats_dock.show();self.block_stats_dock.raise_()
        self._clear_block_statistics()
        panel=self.block_stats_panel
        if self.session is None:
            panel.clear('请先打开码流');return
        if self.state.show_chroma_tree:
            panel.clear('当前统计限亮度树；色度树几何和量化域需另行核验');return
        if not self.session.frame_count:
            panel.clear('没有可统计的帧');return
        session,number=self.session,self.state.current_frame
        self._pending_block_statistics=(session,number)
        if self._request_full_analysis():
            panel.clear('正在建立完整帧映射，完成后统计当前帧…',busy=True);return
        if self._displayed_frame!=number:
            panel.clear('等待当前帧显示就绪后统计…',busy=True);return
        self._pending_block_statistics=None
        index=session.index;entry=index.entry(number)
        frame=self.samples_panel.frame
        if frame is None or session._dimensions(entry)!=(frame.width,frame.height):
            panel.clear('块与画布尺寸域不一致，需完成几何对齐后统计');return
        width,height=frame.width,frame.height
        header=entry.slice_qp
        identity=dict(source=str(session.source.path),source_size_at_open=session.source.size_bytes,
            codec=session.track.codec,track=session.track.index,display_order=entry.display_order,poc=entry.poc)
        panel.clear('正在读取或复用当前块数据并统计，可取消…',busy=True)
        def calculate(blocks):
            def work(*,cancel=None):
                if blocks.frame_decode_order!=number:raise ValueError('块数据不属于当前帧')
                report=compute_block_statistics(blocks,width,height,codec=session.track.codec,slice_qp=header,cancel=cancel)
                report['identity']=identity
                return report
            def ready(report):
                if self.session is session and session.index is index and self.state.current_frame==number and not self.state.show_chroma_tree:
                    panel.show_report(report)
                    if not any(getattr(self,key,False) for key in ('_overlay_loading','_reference_scanning','_upgrading')):
                        self.lbl_mode.setText('已完成当前帧块统计')
            self._submit(Worker(work),'statistics',ready,
                failed=lambda message:panel.clear(f'块统计不可用：{message}'),
                cancelled=lambda:panel.clear('块统计已取消，可点击重试'))
        self._load_current_blocks('statistics',calculate,
            failure=lambda message:panel.clear(f'块统计未完成：{message}'))

    def _resume_block_statistics(self):
        pending=self._pending_block_statistics
        self._pending_block_statistics=None
        if pending is not None and pending[0] is self.session and pending[1]==self.state.current_frame:
            self.request_block_statistics()

    def _export_block_statistics(self):
        report=self.block_stats_panel.report
        if report is None or self.session is None:return
        path,_=QFileDialog.getSaveFileName(self,'导出当前帧块统计',f'{self._basename()}_blocks_D{report["frame"]}.json',
            'JSON (*.json);;统计 CSV (*.csv)')
        if path:
            protected=(self.session.source.path,self.session.es.data_path)
            from video_analyzer.export.block_statistics import export_block_statistics
            self._export_in_background(lambda cancel=None:export_block_statistics(report,Path(path),cancel=cancel,
                protected_paths=protected))
