"""主窗口（T074、FR-020/022/025、章程 V）。

**GUI 不含业务逻辑** —— 一切分析都委托给 AnalysisSession，
本文件只做布局、事件转发与展示。

布局（quickstart §4）：缩略图 / 解码图 / 语法树 / 工具 / 统计 / 问题
六个面板，QDockWidget 停靠。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QHBoxLayout,
    QSlider,
    QVBoxLayout,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QWidget,
)

from video_analyzer.core.session import AnalysisSession
from video_analyzer.core.lifetime import SessionClosedError
from video_analyzer.core.presentation import PresentationController
from video_analyzer.gui.i18n import labels
from video_analyzer.gui.rendering import build_overlay_image
from video_analyzer.gui.playback import PlaybackController
from video_analyzer.gui.state import ViewState
from video_analyzer.gui.views.block_detail import BlockDetailPanel
from video_analyzer.gui.views.issues_panel import IssuesPanel
from video_analyzer.gui.views.overlay_layer import render_overlays
from video_analyzer.gui.views.picture_view import PictureView, yuv420_to_rgb, numpy_to_qimage
from video_analyzer.gui.views.stats_view import StatsView
from video_analyzer.gui.views.thumbnail_bar import ThumbnailBar
from video_analyzer.gui.views.tools_panel import ToolsPanel
from video_analyzer.gui.deferred_panel import DeferredPanel
from video_analyzer.gui.workers import IterWorker, TaskRunner, Worker, CleanupWorker
from video_analyzer.gui.workbench import WorkbenchMixin
from video_analyzer.gui.workspace import WorkspaceMixin
from video_analyzer.gui.region import RegionMixin
from video_analyzer.gui.filmstrip import FilmstripMixin
from video_analyzer.gui.layouts import LayoutMixin
from video_analyzer.gui.navigation import NavigationMixin
from video_analyzer.gui.capabilities import CapabilitiesMixin
from video_analyzer.gui.canvas_controls import CanvasControlsMixin
from video_analyzer.gui.stage_comparison import StageComparisonMixin
from video_analyzer.gui.syntax_search import SyntaxSearchMixin
from video_analyzer.gui.block_requests import BlockRequestsMixin
from video_analyzer.models.features import FeatureState, FeatureStatus
from video_analyzer.gui.views.frame_table import FrameTablePanel
from video_analyzer.gui.views.analysis_legend import AnalysisLegendPanel
from video_analyzer.gui.views.hex_view import HexPanel
from video_analyzer.gui.views.sample_view import SamplePanel
from video_analyzer.gui.views.reference_panel import ReferencePanel
from video_analyzer.gui.reference import ReferenceMixin
from video_analyzer.gui.block_statistics import BlockStatisticsMixin
from video_analyzer.gui.stream_comparison import StreamComparisonMixin
from video_analyzer.gui.stream_inspection import StreamInspectionMixin
from video_analyzer.models.cache import LruCache
from video_analyzer.models import palette
from video_analyzer.models.enums import OverlayKind, SourceKind


class MainWindow(StreamInspectionMixin, StreamComparisonMixin, BlockStatisticsMixin, BlockRequestsMixin, SyntaxSearchMixin, StageComparisonMixin, ReferenceMixin, WorkbenchMixin, WorkspaceMixin, RegionMixin, FilmstripMixin, LayoutMixin, NavigationMixin, CapabilitiesMixin, CanvasControlsMixin, QMainWindow):
    """主窗口。"""

    def __init__(self, registry=None, *, startup_timing=None, frame_timing=None) -> None:
        super().__init__()
        self._startup_timing=startup_timing
        self._frame_timing = frame_timing
        self._active_frame_trace = None
        self.setWindowTitle(labels.APP_TITLE)
        self.resize(1500, 950)

        self.session: AnalysisSession | None = None
        self.state = ViewState()
        self.runner = TaskRunner()
        self.requests = PresentationController()
        self._displayed_frame = None
        self._visible_blocks = None
        self._upgrading = False
        self._analysis_cancelled = False
        self._pending_click = None
        self._registry = registry
        self._registry_pending = False
        self._reset_block_requests()
        self._syncing_seek = False
        self._reference_samples = None
        self._reference_format = None
        self._reference_context = None
        # Converted RGB images have an independent, bounded budget. Session identity
        # is part of the key: a late worker can never populate another file's image.
        self._image_cache = LruCache(max_items=12, max_bytes=64 * 1024**2,
                                    sizeof=lambda image: image.sizeInBytes())
        from video_analyzer.gui.rendering import overlay_result_bytes
        self._overlay_cache = LruCache(max_items=8, max_bytes=64 * 1024**2,
                                      sizeof=overlay_result_bytes)
        import weakref
        _wr = weakref.ref(self)

        def _req(n, _w=_wr):
            w = _w()
            if w is not None:
                w.goto_position(n)

        def _cnt(_w=_wr):
            w = _w()
            return w.session.frame_count if (w and w.session) else 0

        def _cur(_w=_wr):
            w = _w()
            return w._sequence_position() if w else 0

        def _chg(_w=_wr):
            w = _w()
            if w is not None:
                w._on_playback_state_changed()

        def _slp(sec, cb, _w=_wr):
            w = _w()
            if w is not None:
                w._sleep_then(sec, cb)

        self.playback = PlaybackController(
            request_frame=_req, frame_count=_cnt, current_frame=_cur,
            on_state_change=_chg, sleep_then=_slp,
        )

        for name in ('_build_central','_build_docks','_build_menus','_build_status_bar','_build_workbench','_report_capabilities'):
            with self._startup_span(name):getattr(self,name)()

    def _startup_span(self,label):
        if self._startup_timing is not None:return self._startup_timing.span(label)
        from contextlib import nullcontext
        return nullcontext()

    def _startup_construct(self,label,factory,*args):
        if self._startup_timing is None:return factory(*args)
        with self._startup_span('panel:'+label):return factory(*args)

    # ------------------------------------------------------------ 构建

    def _build_central(self) -> None:
        self.picture = PictureView(self)
        self.picture.pixel_hovered.connect(self._on_pixel_hovered)
        self.picture.block_clicked.connect(self._on_block_clicked)
        self.picture.scale_changed.connect(self._on_scale_changed)
        central = QWidget(self)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0,0,0,0)
        self.stream_summary = QLabel("打开码流，开始逐帧分析")
        self.stream_summary.setObjectName("stream_summary")
        self.stream_summary.setWordWrap(True)
        self.stream_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.stream_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.stream_summary.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.stream_summary.setMinimumWidth(170)
        self.empty_widget = QWidget()
        empty = QVBoxLayout(self.empty_widget)
        empty.addStretch()
        title = QLabel("Video Analyzer")
        title.setObjectName("empty_title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description = QLabel("拖入视频或裸码流，查看画面、语法、编码工具与逐块数据\n\nAVC · HEVC · AV1 · VVC")
        description.setObjectName("empty_description")
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        open_button = QPushButton("打开码流  ·  Ctrl+O")
        open_button.clicked.connect(self.open_file_dialog)
        empty.addWidget(title)
        empty.addWidget(description)
        empty.addWidget(open_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch()
        lay.addWidget(self.empty_widget, 1)
        self.picture.hide()
        self.reference_picture = PictureView(self)
        self.reference_picture.hide()
        self.reference_picture.pixel_hovered.connect(self._reference_hovered)
        self.picture.pixel_hovered.connect(self._reference_hovered)
        self.picture_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.picture_splitter.addWidget(self.picture)
        self.picture_splitter.addWidget(self.reference_picture)
        lay.addWidget(self.picture_splitter, 1)
        for source, target in ((self.picture, self.reference_picture), (self.reference_picture, self.picture)):
            source.scale_changed.connect(lambda scale, target=target:
                target.set_scale(scale) if abs(target.scale_factor - scale) > 1e-6 else None)
            source.horizontalScrollBar().valueChanged.connect(target.horizontalScrollBar().setValue)
            source.verticalScrollBar().valueChanged.connect(target.verticalScrollBar().setValue)
        bar = QWidget(self); row = QHBoxLayout(bar)
        self.btn_play = QPushButton("播放")
        self.btn_play.clicked.connect(self.playback.toggle)
        row.addWidget(self.btn_play)
        self.seek = QSlider(Qt.Orientation.Horizontal, self)
        self.seek.setTracking(False)
        self.seek.sliderMoved.connect(self._on_seek_preview)
        self.seek.valueChanged.connect(self._on_seek_committed)
        row.addWidget(self.seek, 1)
        self.lbl_position = QLabel("—"); row.addWidget(self.lbl_position)
        lay.addWidget(bar)
        self.setCentralWidget(central)

    def _build_docks(self) -> None:
        stream_panel = QWidget(self)
        stream_layout = QVBoxLayout(stream_panel)
        stream_layout.setContentsMargins(0, 0, 0, 0)
        self.stream_jumps = QComboBox()
        self.stream_jumps.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.stream_jumps.activated.connect(lambda position: self._jump_to_decode(self.stream_jumps.itemData(position))
            if self.stream_jumps.itemData(position) is not None else None)
        stream_layout.addWidget(self.stream_jumps)
        stream_layout.addWidget(self.stream_summary, 1)
        self.stream_dock = self._add_dock("码流信息", stream_panel, Qt.DockWidgetArea.LeftDockWidgetArea)
        # 顶部帧导航
        self.thumbnails = self._startup_construct('ThumbnailBar',ThumbnailBar,self)
        self.thumbnails.frame_selected.connect(self._jump_to_decode)
        thumb_scroll = QScrollArea(self)
        self.thumb_scroll = thumb_scroll
        thumb_scroll.setWidget(self.thumbnails)
        thumb_scroll.setWidgetResizable(False)
        thumb_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        thumb_scroll.setFixedHeight(96)
        self.thumb_dock = self._add_dock(
            "帧导航", thumb_scroll, Qt.DockWidgetArea.TopDockWidgetArea
        )

        # Stable dock shells participate in restoreState before the heavy views exist.
        self._syntax_host = DeferredPanel(self._create_syntax_panel, self,
            message='打开码流后显示当前帧语法；也可使用 Ctrl+F 打开查找。')
        self.syntax_dock = self._add_dock(
            "语法元素", self._syntax_host, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.syntax_dock.setObjectName(f"dock_{labels.PANEL['syntax']}")
        self.thumb_dock.setObjectName(f"dock_{labels.PANEL['thumbnails']}")

        self.tools = self._startup_construct('ToolsPanel',ToolsPanel,self)
        self.tools_dock = self._add_dock(
            labels.PANEL["tools"], self.tools, Qt.DockWidgetArea.RightDockWidgetArea
        )

        self.blocks_panel = self._startup_construct('BlockDetailPanel',BlockDetailPanel,self)
        self.blocks_panel.difference_requested.connect(self._jump_block_difference)
        self.blocks_panel.context_clicked.connect(self._on_block_clicked)
        for key, title in (('final', '重建'), ('prediction', '预测'), ('residual', '残差')):
            self.blocks_panel.stage_selector.addItem(title, key)
        self.blocks_panel.stage_selector.activated.connect(self._select_block_stage)
        self.blocks_dock = self._add_dock(
            labels.PANEL["blocks"], self.blocks_panel, Qt.DockWidgetArea.RightDockWidgetArea
        )

        self.stats = self._startup_construct('StatsView',StatsView,self)
        self.stats.frame_selected.connect(self.goto_frame)
        self.stats_dock = self._add_dock(
            labels.PANEL["stats"], self.stats, Qt.DockWidgetArea.BottomDockWidgetArea
        )

        self.issues = self._startup_construct('IssuesPanel',IssuesPanel,self)
        self.issues.issue_activated.connect(self._on_issue_activated)
        self.issues_dock = self._add_dock(
            labels.PANEL["issues"], self.issues, Qt.DockWidgetArea.BottomDockWidgetArea
        )

        self.frame_table = self._startup_construct('FrameTablePanel',FrameTablePanel,self)
        self.frame_table.frame_selected.connect(self._jump_to)
        self.frames_dock = self._add_dock("帧列表", self.frame_table, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.hex_panel = self._startup_construct('HexPanel',HexPanel,self)
        self.hex_panel.offset_requested.connect(self._show_byte_window)
        self.hex_dock = self._add_dock("HEX Viewer", self.hex_panel, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.hex_dock.setObjectName("dock_原始字节")
        self.samples_panel = self._startup_construct('SamplePanel',SamplePanel,self)
        self.samples_dock = self._add_dock('原始采样值', self.samples_panel, Qt.DockWidgetArea.RightDockWidgetArea)
        self.reference_panel = self._startup_construct('ReferencePanel',ReferencePanel,self)
        self.reference_panel.open_requested.connect(self.open_reference_dialog)
        self.reference_panel.close_requested.connect(self.close_reference)
        self.reference_panel.changed.connect(self._reference_settings_changed)
        self.reference_panel.scan_requested.connect(self.find_reference_difference)
        self.reference_panel.full_analysis_requested.connect(self.start_full_reference_analysis)
        self.reference_dock = self._add_dock('参考 YUV 比较', self.reference_panel, Qt.DockWidgetArea.BottomDockWidgetArea)

        self._flow_host = DeferredPanel(self._create_flow_panel, self, build_on_show=True)
        self.flow_dock = self._add_dock('阶段导航', self._flow_host, Qt.DockWidgetArea.RightDockWidgetArea)
        self.flow_dock.setObjectName('dock_解码流程')  # Preserve existing saved dock layouts.
        self._startup_construct('RegionPanel',self._build_region_panel)
        self._startup_construct('BlockStatisticsPanel',self._build_block_statistics)
        self.legend_panel = self._startup_construct('AnalysisLegendPanel',AnalysisLegendPanel,self)
        self.legend_dock = self._add_dock('分析图例', self.legend_panel, Qt.DockWidgetArea.RightDockWidgetArea)
        for first,second in ((self.flow_dock,self.legend_dock),(self.samples_dock,self.flow_dock),
            (self.samples_dock,self.region_dock),
            (self.tools_dock,self.blocks_dock),(self.blocks_dock,self.samples_dock)):
            with self._startup_span('tabify:'+first.objectName()+'->'+second.objectName()):self.tabifyDockWidget(first,second)
        self.syntax_dock.raise_()
        for first,second in ((self.stats_dock,self.issues_dock),(self.issues_dock,self.frames_dock),
            (self.frames_dock,self.reference_dock)):
            with self._startup_span('tabify:'+first.objectName()+'->'+second.objectName()):self.tabifyDockWidget(first,second)
        self.thumb_dock.raise_()

    @property
    def syntax(self):
        return self._syntax_host.ensure_created()

    @property
    def flow_panel(self):
        return self._flow_host.ensure_created()

    def _create_syntax_panel(self):
        with self._startup_span('panel:SyntaxTreePanel'):
            from video_analyzer.gui.views.syntax_tree import SyntaxTreePanel
            panel = SyntaxTreePanel(self)
            panel.node_selected.connect(self._on_syntax_selected)
            panel.nal_table.nal_selected.connect(self._on_nal_selected)
            panel.nal_table.export_requested.connect(self._export_selected_nals)
            panel.search_invalidated.connect(lambda: self._invalidate('syntax_search'))
            panel.search_requested.connect(self._search_current_syntax)
            panel.full_analysis_requested.connect(self._prepare_feature_index)
            return panel

    def _create_flow_panel(self):
        with self._startup_span('panel:DecodeFlowPanel'):
            from video_analyzer.gui.views.decode_flow import DecodeFlowPanel
            panel = DecodeFlowPanel(self)
            panel.stage_requested.connect(self._select_stage)
            panel.full_mapping_requested.connect(self._prepare_feature_index)
            panel.probe_requested.connect(self._retry_stage_probe)
            panel.cancel_requested.connect(self._cancel_feature_capture)
            panel.comparison_requested.connect(self._open_stage_comparison)
            return panel

    def _flow_update(self, key, method, *args):
        self._flow_host.call_latest(key, method, *args)

    def _add_dock(self, title: str, widget: QWidget, area) -> QDockWidget:
        with self._startup_span('dock:'+title):
            dock = QDockWidget(title, self)
            dock.setWidget(widget)
            dock.setObjectName(f"dock_{title}")
            self.addDockWidget(area, dock)
            return dock

    def _build_menus(self) -> None:
        m = labels.MENU
        file_menu = self.menuBar().addMenu(m["file"])

        act_open = QAction(m["open"], self)
        act_open.setShortcut(QKeySequence.StandardKey.Open)
        act_open.triggered.connect(self.open_file_dialog)
        file_menu.addAction(act_open)

        file_menu.addSeparator()
        # 导出动作全部委托给 export/ 的同一实现（章程 V.1：
        # GUI 不得重复业务逻辑）
        self.export_actions = []
        for key, slot in (
            ("export_es", self._export_es),
            ("export_json", self._export_json),
            ("export_csv", self._export_csv),
            ("export_png", self._export_png),
        ):
            act = QAction(m[key], self)
            act.triggered.connect(slot)
            act.setEnabled(False)
            file_menu.addAction(act)
            self.export_actions.append(act)
        self.act_export_es = self.export_actions[0]

        file_menu.addSeparator()
        act_quit = QAction(m["quit"], self)
        act_quit.setShortcut(QKeySequence.StandardKey.Quit)
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        view_menu = self.menuBar().addMenu(m["view"])
        for label, slot, shortcut in (
            (m["zoom_in"], self.picture.zoom_in, "Ctrl++"),
            (m["zoom_out"], self.picture.zoom_out, "Ctrl+-"),
            (m["zoom_actual"], self.picture.zoom_actual, "Ctrl+1"),
            (m["zoom_fit"], self.picture.fit_to_window, "Ctrl+0"),
        ):
            act = QAction(label, self)
            act.setShortcut(QKeySequence(shortcut))
            act.triggered.connect(slot)
            view_menu.addAction(act)

        view_menu.addSeparator()
        self.act_display_order = QAction(m["display_order"], self)
        self.act_display_order.setCheckable(True)
        self.act_display_order.toggled.connect(self._on_display_order_toggled)
        view_menu.addAction(self.act_display_order)

        # 叠加层菜单（FR-027/028）
        overlay_menu = self.menuBar().addMenu(m["overlay"])
        self.overlay_actions: dict[OverlayKind, QAction] = {}
        for kind in OverlayKind:
            act = QAction(palette.OVERLAY_LABELS[kind], self)
            act.setCheckable(True)
            shortcut = {OverlayKind.MB_PARTITION: 'Alt+2', OverlayKind.MOTION_VECTOR: 'Alt+3',
                        OverlayKind.MB_TYPE: 'Alt+4'}.get(kind)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            act.toggled.connect(self._on_overlay_toggled)
            overlay_menu.addAction(act)
            self.overlay_actions[kind] = act
        overlay_menu.addSeparator()

        # 分量切换（VVC 双树，v0.4 P7）。放叠加层菜单里是因为它改的是
        # 「叠加层画哪棵树」，不是画面本身。非双树流下无效果 ——
        # 此处不按 codec 隐藏（gui 不认识具体标准，章程 V），
        # 取不到色度树时叠加层会如实提示。
        self.act_chroma_tree = QAction("按色度树显示（双树）", self)
        self.act_chroma_tree.setCheckable(True)
        self.act_chroma_tree.setChecked(self.state.show_chroma_tree)
        self.act_chroma_tree.toggled.connect(self._on_chroma_tree_toggled)
        overlay_menu.addAction(self.act_chroma_tree)

        overlay_menu.addSeparator()
        act_clear = QAction("全部关闭", self)
        act_clear.triggered.connect(self._clear_overlays)
        overlay_menu.addAction(act_clear)

        nav_menu = self.menuBar().addMenu("导航")
        for label, delta, key in (
            ("上一帧", -1, "Left"),
            ("下一帧", 1, "Right"),
            ("前进 10 帧", 10, "Shift+Right"),
            ("后退 10 帧", -10, "Shift+Left"),
        ):
            act = QAction(label, self)
            act.setShortcut(QKeySequence(key))
            act.triggered.connect(lambda _=False, d=delta: self.step_frame(d))
            nav_menu.addAction(act)

        help_menu = self.menuBar().addMenu(m["help"])
        act_about = QAction(m["about"], self)
        act_about.triggered.connect(self._show_about)
        help_menu.addAction(act_about)

    def _build_status_bar(self) -> None:
        bar = QStatusBar(self)
        self.setStatusBar(bar)

        self.lbl_frame = QLabel(labels.STATUS["no_file"])
        self.lbl_pixel = QLabel("")
        self.lbl_scale = QLabel("")
        self.lbl_mode = QLabel("")
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(180)
        self.progress.setVisible(False)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self.runner.cancel_current)

        bar.addWidget(self.lbl_frame, 3)
        bar.addWidget(self.lbl_pixel, 2)
        bar.addWidget(self.lbl_scale, 1)
        bar.addPermanentWidget(self.lbl_mode)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.btn_cancel)

    def _report_capabilities(self) -> None:
        """启动期告知受影响能力（FR-044、SC-011）—— 非阻塞提示。"""
        if self._registry is None:
            return
        missing = self._registry.unavailable()
        if not missing:
            return
        names = "、".join(s.label_zh for s in missing)
        self.lbl_mode.setText(f"⚠ {labels.MSG['capability_degraded']}：{names}")
        self.lbl_mode.setToolTip(
            "\n".join(f"{s.label_zh}：{s.reason_zh}" for s in missing)
        )

    def capability_probe_started(self):
        self._registry_pending = True
        if self.session is None and not self.runner.busy:
            self.lbl_mode.setText('正在后台检查解码与分析能力，可直接打开码流…')

    def capability_probe_finished(self, registry):
        self._registry, self._registry_pending = registry, False
        self._sync_workbench()
        if self.session is None and not self.runner.busy:
            self.lbl_mode.clear()
            self.lbl_mode.setToolTip('')
            self._report_capabilities()

    def capability_probe_failed(self, message):
        self._registry_pending = False
        if self.session is None and not self.runner.busy:
            self.lbl_mode.setText('能力检查失败，可继续打开码流')
            self.lbl_mode.setToolTip(message)

    # ------------------------------------------------------------ 打开

    def open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            labels.MENU["open"],
            "",
            "视频与码流 (*.mp4 *.mov *.ts *.mkv *.ivf *.obu *.av1 *.h264 *.264 *.avc *.h265 *.265 *.hevc *.h266 *.266 *.vvc *.bit);;所有文件 (*)",
        )
        if path:
            self.open_file(Path(path))

    def _invalidate(self, channel):
        if channel == 'blocks':
            if self._block_load_target is not None:
                self._set_busy(False)
            self._reset_block_requests()
        elif channel in ('overlay', 'detail', 'statistics'):
            self._block_waiters.pop(channel, None)
            if channel == 'overlay':self._overlay_request_target=None
            if channel == 'overlay' and getattr(self, '_overlay_loading', False):
                self._overlay_loading = False
                self._set_busy(False)
                if self._block_load_target is not None:
                    self._set_busy(True, '正在提取当前帧块数据，可取消…')
        self.requests.issue(channel)
        cancel = getattr(self.runner, 'cancel_key', None)
        if cancel is not None:
            cancel(channel)

    def _submit(self, worker, channel, finished, *, progress=None, failed=None, cancelled=None):
        if channel != 'open':worker.bind_session(self.session)
        request = self.requests.issue(channel)

        trace = self._active_frame_trace if channel in ('frame', 'blocks', 'overlay') else None
        task_trace = trace.task(channel) if trace is not None else None
        if task_trace is not None:
            worker.execution_trace = task_trace

        def terminal(callback, *args):
            accepted = self.requests.accepts(request)
            if task_trace is not None:task_trace.delivered(accepted)
            try:
                if accepted:
                    callback(*args)
                elif isinstance(worker, IterWorker):
                    worker.discard_result()
            finally:
                if task_trace is not None:task_trace.applied()

        def deliver(value):
            def apply():
                if isinstance(worker, IterWorker):worker.claim_result()
                finished(value)
            terminal(apply)

        worker.signals.finished.connect(deliver)
        worker.signals.failed.connect(lambda message: terminal(failed or self._on_task_failed, message))
        worker.signals.cancelled.connect(lambda: terminal(cancelled or self._on_task_cancelled))
        if progress is not None:
            worker.signals.progress.connect(
                lambda value: progress(value) if self.requests.accepts(request) else None
            )
        self.runner.submit(worker, key=channel)

    def open_file(self, path: Path, *, workspace=None) -> None:
        """Prepare a candidate off-thread; a failed open keeps the active session."""
        self._stop_previews()
        self.playback.stop()
        self._invalidate("analysis")
        self._analysis_cancelled = False
        self._upgrading = False
        self._pending_click = None
        self._invalidate('blocks')
        self.runner.cancel_current()
        self._set_busy(True, labels.STATUS["indexing"])
        prepared = {}

        def prepare(*, cancel=None):
            from video_analyzer.core.preparation import prepare_session
            value = yield from prepare_session(path, cancel=cancel)
            if workspace is not None:
                from video_analyzer.gui.workspace import source_identity
                if source_identity(path) != workspace['source']:
                    value.session.close()
                    raise ValueError('准备期间源文件改变，工作区未载入')
            prepared['value'] = value

        def commit(value):
            session, stats, tools = value.session, value.statistics, value.tools
            self._close_second_stream()
            self._reference_lookup = self._reference_origin = None
            if self._cpb_dialog is not None:
                self._cpb_dialog.close()
            if self._dpb_dialog is not None:
                self._dpb_dialog.close()
            self.runner.cancel_current()
            self.requests.reset()
            self._clear_block_statistics()
            old_session = self.session
            self.session = session
            self._reset_stage_comparison()
            self._pending_viewport = None
            self._selected_pixel = None
            self._selected_block_summary = None
            self.samples_panel.set_position(0, 0)
            self._image_cache.clear()
            self._overlay_cache.clear()
            self.hex_panel.clear()
            self.close_reference()
            self._bookmarks.clear()
            self._bookmark_notes.clear()
            self._timeline_range = None
            self._update_bookmark_menu()
            self.empty_widget.hide()
            self.picture.show()
            if old_session is not None:
                self.runner.submit(CleanupWorker(old_session.close))
            self.state = ViewState(source_path=str(path), track_index=session.track.index,
                overlays=[kind.value for kind, action in self.overlay_actions.items() if action.isChecked()],
                show_chroma_tree=self.act_chroma_tree.isChecked(),
                overlay_opacity=self.state.overlay_opacity,
                label_budget=self.state.label_budget,
                component=self.state.component, color_matrix=self.state.color_matrix,
                full_range=self.state.full_range)
            self._displayed_frame = None
            self._visible_blocks = None
            self.picture.clear()
            self.blocks_panel.clear_block()
            self.playback.set_fps_from_track(session.track)
            self._on_playback_state_changed()
            self.setWindowTitle(f"{labels.APP_TITLE} — {path.name}")
            for act in self.export_actions:
                act.setEnabled(True)
            self._start_stage_probe()
            self._remember_source(path)
            frame_no = 0
            if workspace is not None:
                frame_no = self._apply_workspace(workspace)
            else:
                with QSignalBlocker(self.stage_control):
                    self.stage_control.setCurrentIndex(0)
                self.stage_note.setText(' 最终像素 · FFmpeg')
            self._sync_analysis_mode()
            self._on_index_finished(session.require_index(), stats=stats, tools=tools, frame_no=frame_no,
                                    bitrate=getattr(value, "bitrate", None))

        worker = IterWorker(prepare, result_getter=lambda: prepared['value'],
            result_disposer=lambda value:self.runner.submit(CleanupWorker(value.session.close)))
        self._submit(worker, 'open', commit, progress=self._on_index_progress)

    def _on_index_progress(self, progress) -> None:
        self.progress.setMaximum(max(1, progress.total))
        self.progress.setValue(progress.done)
        self.lbl_mode.setText(f"{progress.stage_zh} {progress.done}/{progress.total}")

    def _on_index_finished(self, index, *, stats=None, tools=None, frame_no=0, bitrate=None) -> None:
        self._set_busy(False)
        if index is None or self.session is None:
            return

        self.thumbnails.set_entries(list(index.entries), self.session.track.frame_rate, bitrate)
        self.frame_table.set_entries(index.entries)
        self._keyframes = sorted(e.decode_order for e in index.entries if e.is_idr)
        self._set_stream_diagnostics(index.entries)
        self._sync_workbench()
        self.syntax.set_nals(self.session.nals)
        parsed = index.parse_result
        raw_nals = (getattr(parsed, 'raw_nals', ())
            if self.session.es.format == 'annexb' and self.session.track.codec in ('h264', 'hevc', 'vvc') else ())
        self.syntax.nal_table.set_catalog(self.session.nals,
            raw_nals, self.session.track.codec,
            self.session.es.size_bytes, getattr(parsed, 'store', None))
        if stats is None:
            self._update_stats(index)
        else:
            self.stats.set_data(list(index.entries), stats, codec=self.session.track.codec if self.session else None)
        self.issues.set_issues(list(index.issues))

        # 轻量索引下工具识别不可用 —— 明确告知而非静默空白（章程 I.1）
        if index.is_light:
            self.tools.set_tools(None)
            self.lbl_mode.setText(labels.STATUS["light_mode"])
            self.lbl_mode.setToolTip(labels.MSG["tools_unavailable_light"])
        else:
            self.tools.set_tools(tools if tools is not None else self.session.tools())
            self.lbl_mode.setText(labels.STATUS["ready"])

        self.act_display_order.setEnabled(
            self._navigation().display_ready
        )
        self._syncing_seek = True
        try:
            self.seek.setMaximum(max(0, self.session.frame_count - 1))
        finally:
            self._syncing_seek = False
        self.goto_frame(min(frame_no, max(0, self.session.frame_count - 1)))

    def _update_stats(self, index) -> None:
        """填充统计视图（FR-032–034）。"""
        from video_analyzer.core.statistics import compute_statistics

        stats = compute_statistics(
            index, frame_rate=self.session.track.frame_rate if self.session else None
        )
        self.stats.set_data(list(index.entries), stats, codec=self.session.track.codec if self.session else None)

    def _on_task_failed(self, message: str) -> None:
        self.playback.pause()
        self._set_busy(False)
        self.lbl_mode.setText(f"失败：{message}")
        self.lbl_mode.setToolTip(message)

    def _on_task_cancelled(self) -> None:
        if getattr(self, '_reference_scanning', False):
            self.reference_panel.summary.setText('参考差异查找已取消，未完成全部帧检查')
        self._reference_scanning = False
        self.playback.pause()
        was_upgrading = self._upgrading
        self._upgrading = False
        pending_stats = self._pending_block_statistics is not None
        if was_upgrading:
            self._analysis_cancelled = True
            self._pending_block_statistics = None
        self._pending_click = None
        self._set_busy(False)
        self.blocks_panel.show_block(None, reason_zh="块信息加载已取消")
        self.lbl_mode.setText(labels.STATUS["cancelled"])
        if was_upgrading and self.session is not None:
            self.goto_frame(self.state.current_frame)
            if pending_stats:
                self.block_stats_panel.clear('块统计已取消：完整帧映射尚未就绪，可手动重试')

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        self.btn_cancel.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)
            self.lbl_mode.setText(text)

    # ------------------------------------------------------------ 导航

    def _sleep_then(self, seconds: float, callback) -> None:
        """在 worker 线程等待 `seconds`，然后回主线程执行 `callback`。

        播放的节拍源。用 worker 而非 QTimer —— 后者在本环境下会让既有
        GUI 测试段错误（见 `playback._schedule` 的说明）。

        ⚠️ `Worker` 会给函数传 `cancel=` 关键字参数，故这里**必须收下**
        （`**_kw`）。不收会抛 TypeError → 走 `failed` 信号而非
        `finished`，表现为「播放不推进」且毫无报错 —— 实测踩过。
        """
        import time as _t

        def _wait(*, cancel=None, **_kw):
            # 分段睡以便及时响应取消（关窗时 runner 会 cancel）
            step = 0.02
            waited = 0.0
            while waited < seconds:
                if cancel is not None and cancel.cancelled:
                    return
                _t.sleep(min(step, seconds - waited))
                waited += step

        worker = Worker(_wait)
        worker.signals.finished.connect(lambda _r: callback())
        self.runner.submit(worker)

    def _on_playback_state_changed(self) -> None:
        self._syntax_playback_changed()
        self._comparison_playback_changed()
        if hasattr(self, "_preview_timer"):
            if self.playback.state.playing:
                self._stop_previews()
            else:
                self._schedule_previews()
        self.btn_play.setText("暂停" if self.playback.state.playing else "播放")
        self._update_position_label()

    def _position_text(self, frame_no: int) -> str:
        total = self.session.frame_count if self.session else 0
        if total <= 0:
            return "—"
        st = self.playback.state
        fps = f"{st.fps:.4g}fps"
        if st.fps_is_fallback:
            # 如实标注这是回退值，不谎称是流的帧率（章程 I.1）
            fps += "?"
        actual = st.actual_fps
        if st.playing and actual is not None and st.keeping_up is False:
            fps += f" → 实测 {actual:.3g}"
        order = "显示序" if self.state.display_order else "解码序"
        return f"{order} · 第 {frame_no + 1} / {total} 帧　{fps}"

    def _update_position_label(self) -> None:
        self.lbl_position.setText(self._position_text(self._sequence_position()))

    def _on_seek_preview(self, value: int) -> None:
        """拖动中只更新标签，不解码 —— 连续解码会让拖动卡死。"""
        self.lbl_position.setText(self._position_text(value))

    def _on_seek_committed(self, value: int) -> None:
        if getattr(self, "_syncing_seek", False):
            return
        if self.session and value != self._sequence_position():
            self.playback.pause()
            self.goto_position(value)

    def goto_frame(self, decode_order: int) -> None:
        if self._frame_timing is None:
            return self._goto_frame(decode_order)
        if self.session is None or self.session.index is None or not 0 <= decode_order < self.session.frame_count:
            return
        self._active_frame_trace = self._frame_timing.begin(decode_order,
            session=id(self.session), index=id(self.session.index), stage=self.state.stage,
            layers=[kind.value for kind, action in self.overlay_actions.items() if action.isChecked()])
        with self._active_frame_trace.span('gui.request_setup'):
            return self._goto_frame(decode_order)

    def _goto_frame(self, decode_order: int) -> None:
        """跳转到指定帧（解码序号）。解码在后台线程执行。"""
        if self.session is None or self.session.index is None:
            return
        total = self.session.frame_count
        if not (0 <= decode_order < total):
            return

        self._clear_block_statistics(preserve_pending=decode_order==self.state.current_frame)
        self._stage_comparison_frame_changing(decode_order)
        if decode_order != self.state.current_frame:
            self._pending_click = None
            self._selected_pixel = None
            self._selected_block_summary = None
            self.samples_panel.set_position(0, 0)
        self._stop_previews()
        self._invalidate("overlay")
        if decode_order != self.state.current_frame:
            self._invalidate("blocks")
        self._invalidate("detail")
        self._invalidate("second_frame")
        syntax_changed=self.syntax.scope_token!=(id(self.session.index),decode_order)
        if syntax_changed:
            self._invalidate("hex")
        self._invalidate("region")
        self.region_copy.setEnabled(False)
        self.region_values.clear()
        self._invalidate('reference')
        self._reset_block_comparison()
        self._reference_context = None
        self.reference_picture.clear()
        self._reference_samples = None
        if syntax_changed:
            self.hex_panel.clear()
        self._displayed_frame = None
        self._visible_blocks = None
        self.legend_panel.clear()
        self._analysis_observation = None
        self.picture.set_blocks(None)
        self.state.current_frame = decode_order
        self._sync_navigation_position()
        self._update_position_label()
        self.thumbnails.set_current(decode_order)
        self.frame_table.set_current(decode_order)
        entry = self.session.index.entry(decode_order)
        self.syntax.set_frame_scope(entry,id(self.session.index),
            light=self.session.index.is_light,file_name=self.session.source.path.name)
        self.syntax.set_parameter_sets(self.session.parameter_sets_for_frame(entry))
        self._sync_workbench()
        self._flow_update('status', 'set_status', f'正在获取解码帧 {decode_order} 的所选阶段…')
        self._follow_strip_frame()
        self.stats.set_current(decode_order)
        self._update_frame_label(decode_order)
        # 先清旧叠加层 —— 否则上一帧的叠加会短暂错配到新帧画面上
        self.picture.set_pending(True)
        self.picture.set_overlay(None)
        self.blocks_panel.clear_block()
        self.samples_panel.set_frame(None)
        self._update_selection_summary()

        if self._upgrading:
            return
        session = self.session
        image_cache = self._image_cache
        # A full index replaces the light index's output-ordinal mapping.
        # Images from that old mapping must not be reused for a new AU.
        component, matrix, full_range = self.state.component, self.state.color_matrix, self.state.full_range
        stage = self.state.stage
        image_key = (id(session), id(session.index), decode_order, stage, component, matrix, full_range)

        if stage != 'final':
            status = self._stage_status(stage)
            if status.state is FeatureState.PROBING:
                self._flow_update('status', 'set_status', status.reason)
                return
            if not status.can_request:
                from video_analyzer.models.frame import DecodedFrame
                self._on_frame_decoded((DecodedFrame.failed(decode_order, status.reason), None))
                return
        self._record_stage_status(FeatureStatus(FeatureState.RUNNING, '正在获取当前帧数据；可切换阶段或帧以取消'))

        trace = self._active_frame_trace
        from contextlib import nullcontext
        def decode(*, cancel=None):
            with trace.span('pixels.decode') if trace is not None else nullcontext():
                frame = (session.frame(decode_order, cancel=cancel) if stage == 'final' else
                         session.stage_frame(decode_order, stage, cancel=cancel))
            cancel.raise_if_cancelled()
            with trace.span('pixels.rgb') if trace is not None else nullcontext():
                image = image_cache.get(image_key)
                if image is None and frame.ok:
                    if (component, matrix, full_range) == ('YUV', 'bt601', False):
                        image = numpy_to_qimage(yuv420_to_rgb(frame))
                    else:
                        from video_analyzer.core.color import frame_to_rgb
                        image = numpy_to_qimage(frame_to_rgb(frame, component=component,
                                                            matrix=matrix, full_range=full_range))
                    cancel.raise_if_cancelled()
                    image_cache.put(image_key, image)
            return frame, image

        self._submit(Worker(decode), 'frame', self._on_frame_decoded, failed=self._on_frame_display_failed, cancelled=self._cancel_stage_frame)
        if syntax_changed and self.hex_dock.isVisible() and not self.playback.state.playing:
            entry = session.index.entry(decode_order)
            if entry is not None and entry.size_bytes:
                self._show_byte_window(entry.byte_offset)
        # Pixel and metadata providers are independently serialized. Start only
        # the explicitly requested frame; a light index must finish its normal
        # mapping upgrade before native block identities can be used.
        if stage=='final' and not session.index.is_light:
            self._refresh_overlays(allow_pending=True)

    def _on_frame_display_failed(self, message):
        self._invalidate('overlay');self._invalidate('blocks')
        self._clear_block_statistics()
        self.block_stats_panel.clear(f'块统计不可用：{message}')
        self._record_stage_status(FeatureStatus(FeatureState.UNAVAILABLE, message, retry_allowed=True))
        self.picture.clear()
        self.samples_panel.set_frame(None)
        self.reference_picture.clear()
        self._reference_samples = None
        self._on_task_failed(message)

    def step_frame(self, delta: int) -> None:
        if self.session is None or self.session.index is None:
            return
        # 手动步进即接管 —— 否则播放循环会立刻抢走帧，按键像没反应
        self.playback.pause()
        self.goto_position(self._sequence_position() + delta)

    def _on_frame_decoded(self, result) -> None:
        if result is None:
            return
        frame, image = result
        if frame is None:
            return
        if self.state.stage == 'final':
            evidence = '已解码当前帧'
        elif self.state.stage in ('prediction', 'residual'):
            evidence = '已核对当前帧：完整覆盖、预测/残差相加裁剪关系、ALF 与最终像素一致'
        else:
            evidence = '已核对当前帧：阶段身份、平面完整性、ALF 与最终像素一致'
        self._record_stage_status(FeatureStatus((FeatureState.DECODED if self.state.stage == "final" else FeatureState.VERIFIED) if frame.ok else FeatureState.UNAVAILABLE,
            evidence if frame.ok else frame.error_zh, retry_allowed=not frame.ok))
        self._flow_update('status', 'show_frame', frame)
        if not frame.ok:
            self._invalidate('overlay');self._invalidate('blocks')
            self._on_task_failed(frame.error_zh)
            self.legend_panel.clear(frame.error_zh)
            # 解码失败：清画面并标注，语法层信息保持可见（FR-025、章程 II.2）
            self.picture.clear()
            self.playback.pause()
            self._pending_click = None
            self.blocks_panel.show_block(None, reason_zh=frame.error_zh)
            self.lbl_pixel.setText(
                f"⚠ {labels.MSG['decode_failed']}：{frame.error_zh}"
            )
            return
        self._displayed_frame = frame.decode_order
        self.picture.set_pending(False)
        self.picture.sample_component = self.state.component
        self.picture.set_frame(frame, image=image)
        if self._active_frame_trace is not None:self._active_frame_trace.mark('pixels.published')
        self.samples_panel.set_frame(frame)
        if (self.thumbnails.shows_previews and not self.playback.state.playing and
            (self.state.stage, self.state.component, self.state.color_matrix, self.state.full_range) ==
                ('final', 'YUV', 'bt601', False)):
            self.thumbnails.put_thumbnail(frame.decode_order, image.scaled(184, 104,
                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self._schedule_previews()
        self._restore_pending_viewport(frame.decode_order)
        self._update_selection_summary()
        self._refresh_region()
        self._refresh_reference()
        self._refresh_second_stream()
        self._refresh_stage_comparison()
        self._sync_workbench()
        self.lbl_pixel.setText("")
        self._refresh_overlays()
        self._resume_block_statistics()
        pending = self._pending_click
        if pending and pending[0] == frame.decode_order and pending[3] == self.state.show_chroma_tree:
            self._pending_click = None
            self._on_block_clicked(pending[1], pending[2])
        # Analytical playback advances only after the matching overlay is shown.
        if not any(action.isChecked() for action in self.overlay_actions.values()):
            self.playback.report_frame_shown()

    def _update_frame_label(self, decode_order: int) -> None:
        """状态栏帧信息（FR-020）。不可得字段显示「-」而非 0。"""
        if self.session is None or self.session.index is None:
            return
        entry = self.session.require_index().entry(decode_order)
        if entry is None:
            return
        s = labels.STATUS
        disp = "-" if entry.display_order is None else entry.display_order
        poc = "-" if entry.poc is None else entry.poc
        qp = "-" if entry.slice_qp is None else f"{entry.slice_qp:.1f}"
        idr = f" {s['idr']}" if entry.is_idr else ""
        self.lbl_frame.setText(
            f"{s['frame']} {decode_order}/{self.session.frame_count - 1}"
            f"（显示序 {disp}）  {s['poc']} {poc}  "
            f"{s['type']} {entry.frame_type.value}{idr}  "
            f"{s['size']} {labels.format_bytes(entry.size_bytes)}  "
            f"{s['qp']} {qp}  {s['slices']} {entry.slice_count}"
        )

    def _on_display_order_toggled(self, enabled: bool) -> None:
        self.playback.pause()
        if enabled and not self._navigation().display_ready:
            with QSignalBlocker(self.act_display_order):
                self.act_display_order.setChecked(False)
            enabled = False
            self.statusBar().showMessage('显示序映射不完整，请先建立完整帧映射', 5000)
        self.state.display_order = enabled
        self.thumbnails.set_display_order(enabled)
        if self.session is not None:
            self._sync_navigation_position()
            self._sync_workbench()
            self._follow_strip_frame()

    # ------------------------------------------------------------ 交互

    def _on_pixel_hovered(self, x: int, y: int) -> None:
        """状态栏显示光标处的像素值与所在宏块信息。

        宏块信息只用**已缓存**的逐块数据 —— 悬停是高频事件（每次鼠标移动
        都触发），不能在这里触发解码或 side data 提取，否则拖动鼠标会卡死。
        未缓存时只显示宏块坐标（那是纯几何计算，不需要数据）。
        """
        if self.session is None or self.session.index is None:
            return
        parts: list[str] = [f"({x}, {y})"]

        frame = self.samples_panel.frame
        if frame is not None and frame.ok:
            yuv = frame.pixel_yuv(x, y)
            if yuv is not None:
                parts.append(f"Y={yuv[0]} U={yuv[1]} V={yuv[2]}")

        parts.append(self._block_hint(x, y))
        self.lbl_pixel.setText("　".join(p for p in parts if p))

    def _block_hint(self, x: int, y: int) -> str:
        """光标所在宏块的描述。

        宏块坐标与地址是纯几何量，任何时候都能算；
        类型/QP/MV 需要逐块数据，仅在已缓存时显示（避免悬停触发提取）。
        """
        base = "块信息尚未加载"

        cached = self._visible_blocks
        if cached is None and not self.state.show_chroma_tree:
            cached = self.session.cached_blocks(self.state.current_frame)
        if cached is None or not cached.ok:
            return base

        block = cached.block_at(x, y)
        if block is None:
            return base

        base = f"块 ({block.x}, {block.y}) {block.width}×{block.height}"
        extra = [labels.block_type_label(block)]
        if block.qp is not None:
            extra.append(f"QP {block.qp}")
        if block.slice_index is not None:
            extra.append(f"切片 {block.slice_index}")
        if block.motion_vectors:
            mv = block.motion_vectors[0]
            arrow = "→" if mv.list_idx == 0 else "←"
            extra.append(
                f"MV{arrow}({mv.pixel_dx:+.2f}, {mv.pixel_dy:+.2f})"
            )
        return f"{base}　{' '.join(extra)}"

    def _select_block_stage(self, index):
        key = self.blocks_panel.stage_selector.itemData(index)
        if key == self.state.stage:
            return
        if self._selected_pixel is not None:
            self._pending_click = (self.state.current_frame, *self._selected_pixel, self.state.show_chroma_tree)
        self.stage_control.setCurrentIndex(self.stage_control.findData(key))

    def _on_block_clicked(self, x: int, y: int) -> None:
        """点击宏块显示详情（FR-030）。

        用坐标反算宏块索引，不做 item 命中测试 —— 叠加层是整张 QImage，
        没有逐块 item 可命中（plan 风险表）。
        """
        self.playback.pause()
        frame = self.samples_panel.frame
        if frame is not None and not (0 <= x < frame.width and 0 <= y < frame.height):
            self._clear_fixed_selection()
            return
        self._reset_block_comparison()
        self._selected_pixel = (x, y)
        self._selected_block_summary = None
        self.samples_panel.set_position(x, y)
        self._update_selection_summary()
        self._analysis_cancelled = False
        self._on_pixel_hovered(x, y)
        if self.session is None or self.session.index is None:
            return
        self.blocks_dock.show()
        self.blocks_dock.raise_()
        self.picture.select_block(None)
        if self._displayed_frame != self.state.current_frame or self.session.index.is_light:
            self._pending_click = (self.state.current_frame, x, y, self.state.show_chroma_tree)
            self.blocks_panel.show_block(None, reason_zh="正在建立帧映射并加载块信息…")
            if not self._request_full_analysis():
                self.goto_frame(self.state.current_frame)
            return
        self.blocks_panel.show_block(None, reason_zh="正在加载块信息…")

        def show(blocks):
            self.blocks_dock.show()
            self.blocks_dock.raise_()
            self._visible_blocks = blocks
            self.picture.set_blocks(blocks)
            block = blocks.block_at(x, y) if blocks.ok else None
            coding_unit = self.session.coding_unit_at(self.state.current_frame, x, y) if block is not None else None
            self.picture.select_block(block, coding_unit)
            self._selected_block_summary = (f"块 ({block.x},{block.y}) {block.width}×{block.height} · QP {block.qp if block.qp is not None else '—'} · {blocks.source.value}" if block is not None else None)
            self._update_selection_summary()
            self._sync_workbench()
            selector = self.blocks_panel.stage_selector
            selector.setCurrentIndex(selector.findData(self.state.stage))
            for i in range(selector.count()):
                selector.model().item(i).setEnabled(self._stage_status(selector.itemData(i)).can_request)
            self.blocks_panel.show_block(block, reason_zh=(
                blocks.unavailable_reason_zh if not blocks.ok else "当前位置无块数据"),
                image=self.picture._base_item.pixmap().toImage(),
                component=self.state.component, stage=self.state.stage, coding_unit=coding_unit, blocks=blocks)
            self._refresh_block_comparison()
            self._update_second_block()
            self._show_block_references(block)
            self._on_pixel_hovered(x, y)

        self._load_current_blocks('detail', show)

    # ------------------------------------------------------------ 叠加层

    def _on_overlay_toggled(self, _checked: bool) -> None:
        self.playback.pause()
        self._analysis_cancelled = False
        self.state.overlays = [
            kind.value
            for kind, act in self.overlay_actions.items()
            if act.isChecked()
        ]
        self.picture.set_overlay(None)
        self._refresh_overlays()
        self._refresh_second_stream()

    def _on_chroma_tree_toggled(self, checked: bool) -> None:
        self.playback.pause()
        self._analysis_cancelled = False
        self._reset_block_comparison()
        self._clear_block_statistics()
        self.state.show_chroma_tree = checked
        self._selected_block_summary = None
        self._update_selection_summary()
        self._pending_click = None
        self._invalidate("detail")
        self._invalidate('blocks')
        self._visible_blocks = None
        self.picture.set_blocks(None)
        self.blocks_panel.clear_block()
        self.picture.set_overlay(None)
        self._refresh_overlays()
        self._refresh_second_stream()

    def _clear_overlays(self) -> None:
        for act in self.overlay_actions.values():
            act.setChecked(False)

    def _request_full_analysis(self):
        if self.session is None or not self.session.require_index().is_light:
            return False
        if self._upgrading or self._analysis_cancelled:
            return True
        self._stop_previews()
        self._upgrading = True
        self.playback.pause()
        self._displayed_frame = None
        for channel in ('frame', 'overlay', 'detail', 'blocks', 'reference', 'reference_scan', 'block_compare', 'statistics'):
            self._invalidate(channel)
        self._reference_scanning = False
        self._reference_samples = None
        self.reference_picture.clear()
        self.picture.set_overlay(None)
        self.picture.set_blocks(None)
        self._stage_results = {}
        self._sync_workbench()
        self._set_busy(True, "正在建立完整帧映射，完成后显示块信息…")
        session = self.session
        from video_analyzer.core.preparation import prepare_full_analysis
        def work(cancel=None):
            return prepare_full_analysis(session, cancel=cancel,
                progress=lambda value: worker.signals.progress.emit(value))
        def ready(prepared):
            self._upgrading = False
            self._on_index_finished(session.require_index(), stats=prepared.statistics,
                                    tools=prepared.tools, frame_no=self.state.current_frame,
                                    bitrate=getattr(prepared, "bitrate", None))
        def failed(message):
            self._upgrading = False
            self._analysis_cancelled = True
            self._pending_click = None
            pending_stats = self._pending_block_statistics is not None
            self._pending_block_statistics = None
            self.goto_frame(self.state.current_frame)
            if pending_stats:
                self.block_stats_panel.clear(f'块统计未完成：完整帧映射失败，{message}')
            self.blocks_panel.show_block(None, reason_zh=message)
            self._on_task_failed(message)
        worker = Worker(work)
        self._submit(worker, 'analysis', ready, progress=self._on_index_progress, failed=failed)
        return True

    def _refresh_overlays(self, *, allow_pending=False) -> None:
        """重建当前帧的叠加层。在后台线程构造，UI 线程只做贴图。"""
        if self.session is None or self.session.index is None:
            self.picture.set_overlay(None)
            return
        kinds = [
            kind for kind, act in self.overlay_actions.items() if act.isChecked()
        ]
        self.legend_panel.clear("正在提取当前帧的真实分析图例…" if kinds else "当前为画面查看，可在分析模式中选择类型、划分、QP 或运动矢量。")
        if not kinds:
            self._invalidate("overlay")
            self.picture.set_overlay(None)
            return

        if self._request_full_analysis():
            return
        if self._displayed_frame != self.state.current_frame and not allow_pending:
            return
        frame_no = self.state.current_frame
        session, chroma, opacity = self.session, self.state.show_chroma_tree, self.state.overlay_opacity
        from video_analyzer.models.quantizer import QuantizerStyle
        quantizer_style = QuantizerStyle.from_dict(self.state.quantizer_style)
        cache_key = (self.requests.generation, id(session), id(session.index), frame_no,
                     tuple(kinds), chroma, opacity, quantizer_style)
        if getattr(self,'_overlay_request_target',None)==cache_key:
            return
        self._invalidate('overlay')
        cached = self._overlay_cache.get(cache_key)
        if cached is not None:
            if self._active_frame_trace is not None:self._active_frame_trace.mark('overlay.cache_hit')
            self._on_overlay_ready(cached)
            return
        self._overlay_request_target=cache_key

        def failed(message):
            self._overlay_request_target=None;self._overlay_loading=False
            self._on_task_failed(message)

        def cancelled():
            self._overlay_request_target=None;self._overlay_loading=False
            self._on_task_cancelled()

        def render(base):
            worker = Worker(build_overlay_image, session, frame_no, tuple(kinds),
                            chroma, opacity, include_legends=True, base=base,
                            screen_annotations=True, quantizer_style=quantizer_style)
            self._set_busy(True, '正在生成当前帧叠加层，可取消…')
            self._overlay_loading = True
            def ready(result):
                # Only accepted completions reach this callback. Old workers
                # cannot repopulate a new file's cache after open/close.
                self._overlay_cache.put(cache_key, result)
                self._on_overlay_ready(result)
            self._submit(worker, 'overlay', ready,failed=failed,cancelled=cancelled)

        self._load_current_blocks('overlay', render,failure=failed)

    def _on_overlay_ready(self, result) -> None:
        if result is None:
            return
        frame_no, image, note, *blocks = result
        # 用户可能已切帧 —— 丢弃过期结果
        if frame_no != self.state.current_frame:
            return
        self._overlay_request_target=None
        self._overlay_loading = False
        if self._displayed_frame!=frame_no:
            # The matching raster is already cached. Publish it only after the
            # matching pixels exist; _on_frame_decoded reuses that exact cache.
            self._set_busy(True,'当前帧图层已就绪，正在等待图像…')
            return
        self._set_busy(False)
        self.picture.set_overlay(image)
        if self._active_frame_trace is not None:
            self._active_frame_trace.mark('overlay.published')
            self._active_frame_trace.detail('overlay_available', image is not None)
        self.picture.set_annotations(blocks[2] if len(blocks) > 2 else None)
        self._analysis_observation = (frame_no, frozenset(self.state.overlays),
            FeatureStatus(FeatureState.DECODED if image is not None else FeatureState.UNAVAILABLE,
                          note or '已取得当前帧图层；各层来源与字段范围见图例'))
        self._sync_workbench()
        if len(blocks) > 1:
            self.legend_panel.set_legends(blocks[1], frame_no, blocks[0].source.value)
        else:
            self.legend_panel.clear(note or '分析数据不可用')
        if blocks:
            self._visible_blocks = blocks[0]
            self.picture.set_blocks(blocks[0])
        self.lbl_mode.setText(note or labels.STATUS["ready"])
        self.lbl_mode.setToolTip(note)
        self.playback.report_frame_shown()
        self._schedule_previews()

    def _on_scale_changed(self, scale: float) -> None:
        self.state.scale = scale
        self.lbl_scale.setText(f"{scale * 100:.0f}%")

    def _show_byte_window(self, offset):
        if self.session is None:
            return
        from video_analyzer.core.byte_context import read_byte_window
        path = self.session.es.data_path
        self._invalidate('hex')
        def read(*, cancel=None):
            cancel.raise_if_cancelled()
            return read_byte_window(path, offset)
        self._submit(Worker(read), 'hex', self.hex_panel.show_context,
                     failed=lambda message: self.hex_panel.clear(message))

    def _on_nal_selected(self, raw) -> None:
        from types import SimpleNamespace
        self._on_syntax_selected(SimpleNamespace(nal_index=raw.index,
            bit_offset=raw.payload_offset*8, bit_length=raw.payload_length*8))

    def _on_syntax_selected(self, row) -> None:
        if row is None:
            return
        self.state.selected_nal = getattr(row, "nal_index", None)
        if self.session is None:
            return
        offset = getattr(row, 'bit_offset', None)
        length = getattr(row, 'bit_length', None)
        node=getattr(row,'node',None)
        if (offset is None or not length or getattr(row, 'descriptor', '') == 'derived' or
                getattr(node,'source',None) is SourceKind.DERIVED):
            self._invalidate('hex')
            self.hex_panel.clear("该节点不对应直接读取的码流比特")
            return
        from video_analyzer.core.byte_context import read_byte_context
        path = self.session.es.data_path

        def read(*, cancel=None):
            cancel.raise_if_cancelled()
            return read_byte_context(path, offset, length, bit_spans=getattr(node, "es_bit_spans", ()))

        self.hex_panel.clear("正在读取原始字节…")
        self._reveal_syntax_bytes()
        self._submit(Worker(read), 'hex', self.hex_panel.show_context,
                     failed=lambda message: self.hex_panel.clear(message))

    def _on_issue_activated(self, issue) -> None:
        """双击问题跳转到对应帧（FR-011 的价值落点）。"""
        if self.session is None or self.session.index is None:
            return
        if issue.frame_number is not None:
            self.goto_frame(issue.frame_number)
            return
        if issue.nal_index is not None:
            index = self.session.require_index()
            for entry in index.entries:
                if issue.nal_index in entry.nal_indices:
                    self.goto_frame(entry.decode_order)
                    return

    # ------------------------------------------------------------ 导出

    def _export_es(self) -> None:
        from video_analyzer.export.es_export import export_es

        if self.session is None:
            return
        session = self.session
        path, _ = QFileDialog.getSaveFileName(
            self, labels.MENU["export_es"], f"{self.session.source.path.stem}.{self.session.track.codec}"
        )
        if not path:
            return
        es = session.es
        self._export_in_background(lambda cancel=None: export_es(es, Path(path), cancel=cancel), session=session)

    def _export_selected_nals(self, ranges) -> None:
        from video_analyzer.export.nal_export import export_nals
        if self.session is None or not ranges:
            return
        session = self.session
        ranges = tuple(ranges)
        path, _ = QFileDialog.getSaveFileName(self, '导出选中 NAL（不保证独立解码）',
            f'{session.source.path.stem}_selected.{session.track.codec}')
        if path:
            self._export_in_background(lambda cancel=None: export_nals(session.es, ranges,
                Path(path), protected_paths=(session.source.path,), cancel=cancel), session=session)

    def _export_json(self) -> None:
        """导出分析 JSON（FR-037）—— 调用 export/ 的同一实现。"""
        from video_analyzer.export.json_export import write_report

        self._export_via(
            write_report,
            labels.MENU["export_json"],
            f"{self._basename()}_analysis.json",
        )

    def _export_csv(self) -> None:
        """导出逐块统计 CSV（FR-038）。"""
        from video_analyzer.export.yuview_csv import write_csv

        self._export_via(
            write_csv, labels.MENU["export_csv"], f"{self._basename()}_stats.csv"
        )

    def _export_png(self) -> None:
        """导出当前帧 PNG（含叠加层，FR-039）。"""
        from video_analyzer.export.png_export import export_session_frame_png

        if self.session is None:
            return
        requested_session = self.session
        path, _ = QFileDialog.getSaveFileName(
            self,
            labels.MENU["export_png"],
            f"{self._basename()}_frame{self.state.current_frame}.png",
        )
        if not path:
            return
        if self.session is not requested_session:
            self.statusBar().showMessage('选择保存位置期间源文件已切换，未开始导出', 8000)
            return
        session, frame_no = self.session, self.state.current_frame
        kinds = tuple(k for k, a in self.overlay_actions.items() if a.isChecked())
        chroma, opacity = self.state.show_chroma_tree, self.state.overlay_opacity
        component, matrix, full_range = self.state.component, self.state.color_matrix, self.state.full_range

        stage = self.state.stage
        from video_analyzer.models.quantizer import QuantizerStyle
        quantizer_style = QuantizerStyle.from_dict(self.state.quantizer_style)

        def export(*, cancel=None):
            return export_session_frame_png(session, frame_no, Path(path), kinds=kinds,
                                            chroma=chroma, opacity=opacity, component=component,
                                            matrix=matrix, full_range=full_range, stage=stage,
                                            quantizer_style=quantizer_style, cancel=cancel)

        self._export_in_background(export)

    def _export_in_background(self, operation, *, session=None) -> None:
        worker = Worker(operation)
        try:worker.bind_session(session or self.session)
        except SessionClosedError:
            self.statusBar().showMessage('源会话已关闭，未开始导出，请重新选择源文件', 8000)
            return
        self._set_busy(True, "导出中…")
        worker.signals.finished.connect(lambda _: self._set_busy(False))
        worker.signals.failed.connect(lambda _: self._set_busy(False))
        worker.signals.cancelled.connect(lambda: self._set_busy(False))
        worker.signals.finished.connect(
            lambda p: self.statusBar().showMessage(f"{labels.MSG['export_done']}：{p}", 5000))
        worker.signals.failed.connect(
            lambda message: QMessageBox.warning(self, labels.MSG['export_failed'], message))
        self.runner.submit(worker)

    def _basename(self) -> str:
        return self.session.source.path.stem if self.session else "output"

    def _export_via(self, fn, title: str, default_name: str) -> None:
        """通用导出流程：选路径 → 后台执行 → 状态栏反馈。"""
        if self.session is None:
            return
        session = self.session
        path, _ = QFileDialog.getSaveFileName(self, title, default_name)
        if path:
            self._finish_export(fn, session, Path(path))

    def _finish_export(self, fn, *args) -> None:
        """在 worker 线程执行导出，避免大文件写出卡住 UI（章程 V.2）。"""

        def _run(*a, cancel=None):
            return fn(*a)

        worker = Worker(_run, *args)
        try:worker.bind_session(args[0] if args else None)
        except SessionClosedError:
            self.statusBar().showMessage('源会话已关闭，未开始导出，请重新选择源文件', 8000)
            return
        worker.signals.finished.connect(
            lambda p: self.statusBar().showMessage(
                f"{labels.MSG['export_done']}：{p}", 5000
            )
        )
        worker.signals.failed.connect(
            lambda m: QMessageBox.warning(self, labels.MSG["export_failed"], m)
        )
        self._set_busy(True, "导出中…")
        worker.signals.finished.connect(lambda _: self._set_busy(False))
        worker.signals.failed.connect(lambda _: self._set_busy(False))
        self.runner.submit(worker)

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            labels.MENU["about"],
            f"{labels.APP_TITLE}\n\n"
            "码流可视化分析工具 v0.1\n"
            "语法树 / 逐帧解码图 / 编码工具识别",
        )

    def closeEvent(self, event) -> None:
        # Closing an unused window must not materialize either deferred view.
        if self._syntax_host.created_widget is not None:
            self._syntax_host.created_widget._search_timer.stop()
        self._syntax_host.shutdown()
        self._flow_host.shutdown()
        if self._comparison_dialog is not None:
            self._comparison_dialog.close()
        self._stop_previews()
        self._close_second_stream()
        self._save_preferences()
        self._opacity_timer.stop()
        self._image_cache.clear()
        self._overlay_cache.clear()
        self.requests.reset()
        self.runner.cancel_current()
        if self.session is not None:
            self.runner.submit(CleanupWorker(self.session.close))
        self.runner.wait(2000)
        # 窗口关闭后 worker 的信号已无人接收，runner 的记账不会再被销账。
        # 在此明确清账，避免残余使 busy 恒真。
        self.runner.clear()
        super().closeEvent(event)
