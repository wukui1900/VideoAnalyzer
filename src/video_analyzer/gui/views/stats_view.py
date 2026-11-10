"""统计视图（T101–T105、FR-032–036）。

帧大小柱状图 + QP 曲线 + GOP 摘要。点击柱/点跳转到该帧（FR-035）。

万帧流的处理：pyqtgraph 自带视口裁剪与降采样，但柱状图的 BarGraphItem
在万级数据上仍慢，故超过阈值改用 PlotCurveItem 的填充曲线
（视觉上等价，绘制快一个量级）。**导出数据始终完整**（FR-036）。
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Signal, QTimer
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from video_analyzer.models import palette
from video_analyzer.models.enums import FrameType
from video_analyzer.models.frame import FrameIndexEntry
from video_analyzer.models.stats import StreamStatistics

BAR_MODE_MAX_FRAMES = 2000
"""超过此帧数改用填充曲线绘制（柱状图在万级数据上过慢）。"""


class StatsView(QWidget):
    """统计面板。信号 ``frame_selected(decode_order)``（FR-035）。"""

    frame_selected = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._entries: list[FrameIndexEntry] = []
        self._codec = None
        self._current = 0
        self._plots_ready = False
        self._plots_dirty = True
        self._render_scheduled = False
        self.summary = QLabel("未打开文件")
        self.summary.setWordWrap(True)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(4, 4, 4, 4)
        self._layout.addWidget(self.summary)

    @property
    def size_plot(self):
        self._ensure_plots()
        return self._size_plot

    @property
    def qp_plot(self):
        self._ensure_plots()
        return self._qp_plot

    def _ensure_plots(self):
        # Importing pyqtgraph loads hundreds of modules and can scan font/DLL
        # paths on Windows. A hidden/empty statistics dock needs none of it.
        if not self._plots_ready:
            import pyqtgraph as pg
            self._pg = pg
            pg.setConfigOptions(antialias=False, background=(40, 40, 44), foreground=(200, 200, 200))
            self._size_plot = pg.PlotWidget(title="帧大小（字节）")
            self._qp_plot = pg.PlotWidget(title="帧头 / Slice QP（非块均值）")
            for plot in (self._size_plot, self._qp_plot):
                plot.setLabel("bottom", "帧号（解码序）")
                plot.showGrid(x=False, y=True, alpha=0.25)
                plot.setClipToView(True)
                plot.setDownsampling(auto=True, mode='peak')
                plot.scene().sigMouseClicked.connect(self._on_click)
            self._qp_plot.setXLink(self._size_plot)
            self._marker_size = pg.InfiniteLine(angle=90, pen=pg.mkPen((255, 210, 60), width=1))
            self._marker_qp = pg.InfiniteLine(angle=90, pen=pg.mkPen((255, 210, 60), width=1))
            self._layout.addWidget(self._size_plot, 3)
            self._layout.addWidget(self._qp_plot, 2)
            self._plots_ready = True
        if self._plots_dirty:
            self._render_plots()

    def _schedule_render(self):
        if not self._render_scheduled:
            self._render_scheduled = True
            QTimer.singleShot(0, self._render_if_visible)

    def _render_if_visible(self):
        self._render_scheduled = False
        if self.isVisible() and (self._entries or self._plots_ready):
            self._ensure_plots()

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule_render()

    # ------------------------------------------------------------ 数据

    def set_data(
        self, entries: list[FrameIndexEntry], stats: StreamStatistics, *, codec=None
    ) -> None:
        self._entries = list(entries)
        self._codec = codec
        self._plots_dirty = True
        self.summary.setText(_summary_text(stats) if entries else '未打开文件')
        if self.isVisible():
            self._schedule_render()

    def _render_plots(self):
        entries = self._entries
        unit = 'QIndex' if self._codec == 'av1' else 'QP'
        self._qp_plot.setTitle(f'帧头 / Slice {unit}（非块均值）')
        self._qp_plot.setYRange(*palette.quantizer_range(self._codec, (e.slice_qp for e in entries)))
        self._size_plot.clear()
        self._qp_plot.clear()
        self._size_plot.addItem(self._marker_size)
        self._qp_plot.addItem(self._marker_qp)
        if entries:
            self._plot_sizes(entries)
            self._plot_qp(entries)
        self._plots_dirty = False
        self.set_current(self._current)

    def _plot_sizes(self, entries: list[FrameIndexEntry]) -> None:
        pg = self._pg
        x = np.arange(len(entries))
        y = np.array([e.size_bytes for e in entries], dtype=np.int64)

        if len(entries) <= BAR_MODE_MAX_FRAMES:
            # 按帧类型分组画柱 —— 一眼看出 I 帧峰值
            for ft in (FrameType.I, FrameType.P, FrameType.B, FrameType.SI,
                       FrameType.SP, FrameType.UNKNOWN):
                idx = [i for i, e in enumerate(entries) if e.frame_type is ft]
                if not idx:
                    continue
                r, g, b = palette.frame_type_color(ft)
                self._size_plot.addItem(
                    pg.BarGraphItem(
                        x=np.array(idx), height=y[idx], width=0.85,
                        brush=pg.mkBrush(r, g, b), pen=None,
                    )
                )
        else:
            # 万帧流：填充曲线 + I 帧标记（柱状图太慢）
            self._size_plot.plot(
                x, y, pen=pg.mkPen((110, 160, 210), width=1),
                fillLevel=0, brush=(110, 160, 210, 90),
            )
            idr = [i for i, e in enumerate(entries) if e.is_idr]
            if idr:
                r, g, b = palette.frame_type_color(FrameType.I)
                self._size_plot.plot(
                    np.array(idr), y[idr], pen=None, symbol="t",
                    symbolSize=6, symbolBrush=(r, g, b), symbolPen=None,
                )

    def _plot_qp(self, entries: list[FrameIndexEntry]) -> None:
        pg = self._pg
        pairs = [
            (i, e.slice_qp) for i, e in enumerate(entries) if e.slice_qp is not None
        ]
        if not pairs:
            # QP 全不可得（轻量索引）—— 显式说明而非画空图（章程 I.1）
            text = pg.TextItem("帧头量化值不可用（未解析或轻量索引）", color=(200, 170, 90))
            self._qp_plot.addItem(text)
            text.setPos(0, 25)
            return
        xs = np.array([p[0] for p in pairs])
        ys = np.array([p[1] for p in pairs])
        self._qp_plot.plot(
            xs, ys, pen=pg.mkPen((230, 180, 60), width=1),
            symbol="o" if len(xs) <= 200 else None, symbolSize=4,
            symbolBrush=(230, 180, 60),
        )

    def set_current(self, decode_order: int) -> None:
        self._current = decode_order
        if self._plots_ready:
            self._marker_size.setPos(decode_order)
            self._marker_qp.setPos(decode_order)

    def clear(self) -> None:
        self.set_data([], StreamStatistics(frame_count=0))

    # ------------------------------------------------------------ 交互

    def _on_click(self, event) -> None:
        """点击跳转（FR-035）。"""
        if not self._entries:
            return
        for plot in (self._size_plot, self._qp_plot):
            vb = plot.getViewBox()
            if plot.sceneBoundingRect().contains(event.scenePos()):
                x = vb.mapSceneToView(event.scenePos()).x()
                idx = int(round(x))
                if 0 <= idx < len(self._entries):
                    self.frame_selected.emit(self._entries[idx].decode_order)
                return


def _summary_text(stats: StreamStatistics) -> str:
    """GOP 摘要文本（FR-034）。不可得项显示「不可用」。"""
    g = stats.gop_summary
    parts = [f"共 {stats.frame_count} 帧"]

    if stats.frame_type_counts:
        ratio = stats.type_ratio()
        types = "  ".join(
            f"{k} {v}（{ratio[k]:.0%}）"
            for k, v in sorted(stats.frame_type_counts.items())
        )
        parts.append(types)

    if g.gop_count:
        gop = f"GOP {g.gop_count} 个"
        if g.min_gop_length is not None:
            gop += (
                f"，长度 {g.min_gop_length}–{g.max_gop_length}"
                f"（均 {g.avg_gop_length:.1f}）"
            )
        if g.closed_gop_assessment == "verified" and g.is_closed_gop is not None:
            gop += "，闭合（已核实参考关系）" if g.is_closed_gop else "，开放（已核实参考关系）"
        elif g.closed_gop_estimate is not None:
            gop += ("，闭合" if g.closed_gop_estimate else "，开放") + "（估计：基于显示序，未核对参考关系）"
        else:
            gop += "，开闭未知（缺少参考关系）"
        if g.max_consecutive_b:
            gop += f"，最长连续 B {g.max_consecutive_b}"
        parts.append(gop)

    if stats.avg_bitrate_bps:
        parts.append(
            f"平均码率 {stats.avg_bitrate_bps / 1000:.0f} kbps"
            f"，峰值 {stats.peak_bitrate_bps / 1000:.0f} kbps"
        )
    else:
        parts.append("码率不可用（帧率未知）")

    if stats.avg_qp is not None:
        parts.append(f"帧头/Slice 量化值 {stats.min_qp}–{stats.max_qp}（帧间均 {stats.avg_qp:.1f}，非块均值）")
    else:
        parts.append("帧头/Slice 量化值不可用")

    if stats.max_frame_size_bytes:
        parts.append(
            f"最大帧 {stats.max_frame_size_bytes / 1024:.1f} KB"
            f"，平均 {stats.avg_frame_size_bytes / 1024:.1f} KB"
        )
    return "　|　".join(parts)
