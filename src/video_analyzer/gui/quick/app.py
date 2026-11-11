"""Run with python -m video_analyzer.gui.quick.app [stream]."""
from __future__ import annotations

import sys
from pathlib import Path
from threading import RLock
from functools import lru_cache

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
from PySide6.QtQuick import QQuickImageProvider

from video_analyzer.core.preparation import prepare_session
from video_analyzer.core.presentation import PresentationController
from video_analyzer.gui.workers import TaskRunner, Worker, IterWorker, CleanupWorker
from video_analyzer.gui.rendering import build_overlay_image, overlay_result_bytes
from video_analyzer.gui.views.picture_view import numpy_to_qimage, yuv420_to_rgb
from video_analyzer.gui.views.block_annotations import BlockAnnotations, LABEL_BUDGETS
from video_analyzer.models.cache import LruCache
from video_analyzer.models.enums import OverlayKind


class FrameImages(QQuickImageProvider):
    """Three bounded image slots (base, overlay, detail); no frame history retained."""
    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self.lock = RLock()
        self.images = {}

    def put(self, key, image):
        with self.lock:
            self.images[key] = QImage(image) if image is not None else QImage()

    def requestImage(self, identifier, size, requestedSize):
        with self.lock:
            result = self.images.get(identifier.split('?')[0], QImage())
            size.setWidth(result.width())
            size.setHeight(result.height())
            return QImage(result)

    def get(self, key):
        with self.lock:
            return QImage(self.images.get(key, QImage()))


class QuickBridge(QObject):
    changed = Signal()
    baseChanged = Signal()
    overlayChanged = Signal()
    selectionChanged = Signal()
    annotationsChanged = Signal()
    quantizerChanged = Signal()
    statisticsChanged = Signal()

    def __init__(self, images, parent=None):
        super().__init__(parent)
        self.images = images
        self.runner = TaskRunner()
        self.requests = PresentationController()
        self.session = None
        self._status = '请选择码流（Qt Quick 验证版）'
        self._frame = 0
        self._shown = None
        self._upgrading = False
        self._analysis_cancelled = False
        self._pending_selection = None
        self._base_version = 0
        self._overlay_version = 0
        self._layers = []
        self._chroma = False
        self._opacity = 0.6
        self._detail = ''
        self._layer_legend = ''
        self._block_statistics = {}
        self._statistics_summary = '尚未统计；仅按需处理当前帧'
        self._pending_statistics = None
        self._selected = []
        self._width, self._height = 0, 0
        self.annotations = BlockAnnotations()
        self._label_budget = 800
        from video_analyzer.models.quantizer import QuantizerStyle
        self._quantizer_style = QuantizerStyle()
        self._quantizer_spec = None
        self._quantizer_summary = "QP / QIndex：顺序亮度，自动范围"
        self._detail_version = 0
        self._block_target = None
        self._block_waiters = {}
        self._block_snapshot = None
        self._overlay_cache = LruCache(max_items=8, max_bytes=64*1024**2,
                                      sizeof=overlay_result_bytes)

    enabledLayers = Property('QVariantList', lambda self: [k.value for k in self._layers], notify=overlayChanged)
    status = Property(str, lambda self: self._status, notify=changed)
    frame = Property(int, lambda self: self._frame, notify=changed)
    frameCount = Property(int, lambda self: self.session.frame_count if self.session else 0, notify=changed)
    baseSource = Property(str, lambda self: f'image://frames/base?{self._base_version}' if not self.images.get('base').isNull() else '', notify=baseChanged)
    overlaySource = Property(str, lambda self: f'image://frames/overlay?{self._overlay_version}' if not self.images.get('overlay').isNull() else '', notify=overlayChanged)
    videoWidth = Property(int, lambda self: self._width, notify=changed)
    videoHeight = Property(int, lambda self: self._height, notify=changed)
    detail = Property(str, lambda self: self._detail, notify=changed)
    selected = Property('QVariantList', lambda self: self._selected, notify=selectionChanged)
    detailSource = Property(str, lambda self: f'image://frames/detail?{self._detail_version}' if not self.images.get('detail').isNull() else '', notify=selectionChanged)
    layerLegend = Property(str, lambda self: self._layer_legend, notify=overlayChanged)
    quantizerSummary = Property(str, lambda self: self._quantizer_summary, notify=overlayChanged)

    def _quantizer_config(self):
        from video_analyzer.models.palette import quantizer_range
        style = self._quantizer_style
        minimum, maximum = (style.minimum, style.maximum) if style.locked else (
            (int(self._quantizer_spec.min_value), int(self._quantizer_spec.max_value))
            if self._quantizer_spec is not None else
            quantizer_range(self.session.track.codec if self.session else None))
        return dict(preset=style.preset, locked=style.locked,
                    minimum=minimum, maximum=maximum,
                    lowColor=QColor(*style.low_color).name(),
                    highColor=QColor(*style.high_color).name())

    quantizerConfig = Property('QVariantMap', _quantizer_config, notify=quantizerChanged)
    quantizerLegendAvailable = Property(bool, lambda self: self._quantizer_spec is not None,
                                       notify=quantizerChanged)

    def _apply_quantizer(self, style):
        if style != self._quantizer_style:
            self._quantizer_style = style
            self._refresh_overlay()
            self.quantizerChanged.emit()

    @Slot(str, bool, int, int)
    def setQuantizerStyle(self, preset, locked, minimum, maximum):
        from dataclasses import replace
        try:
            self._apply_quantizer(replace(self._quantizer_style, preset=preset,
                locked=locked, minimum=minimum, maximum=maximum))
        except ValueError as exc:
            self._error(str(exc))
            self.quantizerChanged.emit()  # restore controls from the accepted configuration

    @Slot(str, QColor)
    def setQuantizerColor(self, endpoint, color):
        from dataclasses import replace
        if endpoint not in ('low', 'high') or not color.isValid():
            self._error('色标端点或颜色无效')
            return
        self._apply_quantizer(replace(self._quantizer_style, preset='custom',
            **{endpoint + '_color': color.getRgb()[:3]}))

    @Slot()
    def resetQuantizerStyle(self):
        from video_analyzer.models.quantizer import QuantizerStyle
        self._apply_quantizer(QuantizerStyle())

    blockStatistics = Property('QVariantMap', lambda self:self._block_statistics, notify=statisticsChanged)
    statisticsSummary = Property(str, lambda self:self._statistics_summary, notify=statisticsChanged)

    def _clear_statistics(self, *, preserve_pending=False):
        self._invalidate('statistics')
        if not preserve_pending:self._pending_statistics=None
        self._block_statistics={}
        self._statistics_summary='当前帧尚未统计'
        self.statisticsChanged.emit()

    @Slot()
    def requestBlockStatistics(self):
        self._clear_statistics()
        self._analysis_cancelled=False
        if self.session is None:
            self._statistics_summary='请先打开码流';self.statisticsChanged.emit();return
        if self._chroma:
            self._statistics_summary='当前统计限亮度树，色度树域待核验';self.statisticsChanged.emit();return
        if not self.session.frame_count:
            self._statistics_summary='没有可统计的帧';self.statisticsChanged.emit();return
        session,number=self.session,self._frame
        self._pending_statistics=(session,number)
        if self._request_full_analysis() or self._shown!=number:
            self._statistics_summary='等待当前帧完整映射与画面，随后自动统计…'
            self.statisticsChanged.emit();return
        self._pending_statistics=None
        index=session.index;entry=index.entry(number)
        width,height=self._width,self._height
        if session._dimensions(entry)!=(width,height):
            self._statistics_summary='块与画布尺寸域不一致';self.statisticsChanged.emit();return
        header=entry.slice_qp
        identity=dict(source=str(session.source.path),source_size_at_open=session.source.size_bytes,
            track=session.track.index,codec=session.track.codec,display_order=entry.display_order,poc=entry.poc)
        self._statistics_summary='正在统计当前帧，可取消…';self.statisticsChanged.emit()
        def failed(message):
            self._block_statistics={};self._statistics_summary=f'统计未完成：{message}';self.statisticsChanged.emit()
        def calculate(blocks):
            def work(cancel=None):
                from video_analyzer.core.block_statistics import compute_block_statistics
                if blocks.frame_decode_order!=number:raise ValueError('块数据不属于当前帧')
                result=compute_block_statistics(blocks,width,height,codec=session.track.codec,slice_qp=header,cancel=cancel)
                result['identity']=identity
                return result
            def ready(report):
                from video_analyzer.core.block_statistics import format_statistics_summary
                self._block_statistics=report;self._statistics_summary=format_statistics_summary(report)
                self.statisticsChanged.emit()
                if not self._layers:self._error('已完成当前帧块统计')
            self._submit(Worker(work),'statistics',ready,failed=failed)
        self._with_blocks('statistics',calculate,failed=failed)

    @Slot(QUrl)
    def exportBlockStatistics(self,url):
        if not self._block_statistics or self.session is None:return
        from video_analyzer.export.block_statistics import export_block_statistics
        report=self._block_statistics
        protected=(self.session.source.path,self.session.es.data_path)
        self._submit(Worker(export_block_statistics,report,Path(url.toLocalFile()),protected_paths=protected),
            'statistics_export',lambda path:self._error(f'统计已导出：{path}'))

    labelBudget = Property(int, lambda self: self._label_budget, notify=annotationsChanged)

    @Slot(int)
    def setLabelBudget(self, budget):
        if type(budget) is int and budget in LABEL_BUDGETS and budget != self._label_budget:
            self._label_budget = budget
            self.annotationsChanged.emit()

    def _clear_annotations(self):
        self._layer_legend = ''
        self._quantizer_summary = 'QP / QIndex：图层未就绪'
        self._quantizer_spec = None
        self.quantizerChanged.emit()
        self.annotations = BlockAnnotations()
        self.images.put('overlay', None)
        self.overlayChanged.emit()
        self.annotationsChanged.emit()

    def _clear_selection(self):
        self._detail = ''
        self._selected = []
        self.images.put('detail', None)
        self.selectionChanged.emit()

    def _invalidate(self, channel):
        if channel == 'blocks':
            self._block_target = None
            self._block_waiters = {}
        elif channel in ('overlay', 'detail', 'statistics'):
            self._block_waiters.pop(channel, None)
            if channel=='overlay':self._overlay_target=None
        self.requests.issue(channel)
        cancel = getattr(self.runner, 'cancel_key', None)
        if cancel is not None:
            cancel(channel)

    def _submit(self, worker, channel, done, progress=None, failed=None):
        if channel != 'open':worker.bind_session(self.session)
        context = self.requests.issue(channel)
        def deliver(value):
            if self.requests.accepts(context):
                if isinstance(worker, IterWorker):worker.claim_result()
                done(value)
            elif isinstance(worker, IterWorker):worker.discard_result()
        worker.signals.finished.connect(deliver)
        worker.signals.failed.connect(lambda message: (failed or self._error)(message) if self.requests.accepts(context) else None)
        worker.signals.cancelled.connect(lambda: (failed or self._error)('已取消') if self.requests.accepts(context) else None)
        if progress:
            worker.signals.progress.connect(lambda value: progress(value) if self.requests.accepts(context) else None)
        self.runner.submit(worker, key=channel)

    def _error(self, message):
        self._status = message
        self.changed.emit()

    @Slot(QUrl)
    def openUrl(self, url):
        self.open_path(Path(url.toLocalFile()))

    def open_path(self, path):
        self._invalidate("analysis")
        self._analysis_cancelled = False
        self._upgrading = False
        self._pending_selection = None
        self.runner.cancel_current()
        self._error('正在打开…')
        prepared = {}
        def work(cancel=None):
            prepared['value'] = yield from prepare_session(path, cancel=cancel)
        def commit(value):
            self.runner.cancel_current()
            self.requests.reset()
            self._clear_statistics()
            old_session = self.session
            self.session = value.session
            self._overlay_cache.clear()
            self._block_snapshot = None
            self._invalidate('blocks')
            if old_session is not None:
                self.runner.submit(CleanupWorker(old_session.close))
            self._shown = None
            self._detail = ''
            self._error(f'{path.name} · {self.session.frame_count} 帧')
            self.seek(0)
        self._submit(IterWorker(work, result_getter=lambda: prepared['value'],
            result_disposer=lambda value:self.runner.submit(CleanupWorker(value.session.close))), 'open', commit,
                     progress=lambda p: self._error(f'{p.stage_zh} {p.done}/{p.total}'))

    @Slot(int)
    def seek(self, number):
        if self.session is None or not 0 <= number < self.session.frame_count:
            return
        self._clear_statistics(preserve_pending=self._frame==number)
        if self._frame != number:
            self._pending_selection = None
        self._frame = number
        self._shown = None
        self._clear_selection()
        self._invalidate('overlay')
        self._invalidate('detail')
        self._invalidate('blocks')
        self._clear_annotations()
        self.images.put('base', None)
        self.baseChanged.emit()
        self.changed.emit()
        if self._upgrading:
            return
        session = self.session
        def decode(cancel=None):
            frame = session.frame(number, cancel=cancel)
            cancel.raise_if_cancelled()
            if not frame.ok:
                raise RuntimeError(frame.error_zh)
            return frame, numpy_to_qimage(yuv420_to_rgb(frame))
        def show(value):
            frame, image = value
            self._shown = number
            self._width, self._height = frame.width, frame.height
            self.images.put('base', image)
            self._base_version += 1
            self.baseChanged.emit()
            self.changed.emit()
            self._refresh_overlay()
            pending_stats=self._pending_statistics
            self._pending_statistics=None
            if pending_stats is not None and pending_stats[0] is self.session and pending_stats[1]==number:
                self.requestBlockStatistics()
            pending = self._pending_selection
            if pending and pending[0] == number and pending[3] == self._chroma:
                self._pending_selection = None
                self.selectBlock(pending[1], pending[2])
        def failed(message):
            self._invalidate('overlay');self._invalidate('blocks')
            self._clear_statistics()
            self._statistics_summary=f'统计不可用：{message}'
            self.statisticsChanged.emit()
            self._pending_selection = None
            self._detail = f'图像解码失败，无法匹配块信息：{message}'
            self._error(message)
        self._submit(Worker(decode), 'frame', show, failed=failed)
        if not session.index.is_light:self._refresh_overlay(allow_pending=True)

    @Slot(str, bool)
    def setLayer(self, name, enabled):
        self._analysis_cancelled = False
        kind = OverlayKind(name)
        self._layers = [item for item in self._layers if item != kind]
        if enabled:
            self._layers.append(kind)
        self._clear_annotations()
        self._refresh_overlay()

    @Slot(bool)
    def setChroma(self, enabled):
        self._clear_statistics()
        self._analysis_cancelled = False
        self._chroma = enabled
        self._pending_selection = None
        self._invalidate('detail')
        self._invalidate('blocks')
        self._clear_selection()
        self._clear_annotations()
        self.changed.emit()
        self._refresh_overlay()

    @Slot(float)
    def setOpacity(self, opacity):
        self._opacity = max(0, min(1, opacity))
        self._refresh_overlay()

    def _request_full_analysis(self):
        if self.session is None or not self.session.require_index().is_light:
            return False
        if self._upgrading or self._analysis_cancelled:
            return True
        self._upgrading = True
        self._shown = None
        for channel in ('frame', 'overlay', 'detail'):
            self._invalidate(channel)
        self._error('正在建立完整帧映射，完成后显示块信息…')
        session = self.session
        from video_analyzer.core.preparation import prepare_full_analysis
        def work(cancel=None):
            return prepare_full_analysis(session, cancel=cancel,
                progress=lambda value: worker.signals.progress.emit(value))
        def ready(value):
            self._upgrading = False
            self._error('帧映射已就绪')
            self.seek(min(self._frame, self.session.frame_count - 1))
        def failed(message):
            self._upgrading = False
            self._analysis_cancelled = True
            self._pending_selection = None
            pending_stats = self._pending_statistics is not None
            self._pending_statistics = None
            self.seek(self._frame)
            if pending_stats:
                self._statistics_summary=f'统计未完成：完整帧映射未就绪，{message}；可手动重试'
                self.statisticsChanged.emit()
            self._detail = message
            self._error(message)
        worker = Worker(work)
        self._submit(worker, 'analysis', ready,
            progress=lambda p: self._error(f'{p.stage_zh} {p.done}/{p.total}'), failed=failed)
        return True

    def _refresh_overlay(self, *, allow_pending=False):
        self._quantizer_spec = None
        self.quantizerChanged.emit()
        if not self._layers:
            self._invalidate('overlay')
            self._clear_annotations()
            return
        if self._request_full_analysis():
            return
        if self._shown != self._frame and not allow_pending:
            return
        key = (self.requests.generation, id(self.session), id(self.session.index), self._frame,
               tuple(self._layers), self._chroma, self._opacity, self._quantizer_style)
        if getattr(self,'_overlay_target',None)==key:return
        self._invalidate('overlay')
        def show(value):
            self._overlay_target=None
            if self._shown!=self._frame:
                self._error('当前帧图层已就绪，正在等待图像…')
                return
            _, image, note, *blocks = value
            self.images.put('overlay', image)
            self._quantizer_summary = 'QP / QIndex：无当前色标'
            entries = value[4] if len(value) > 4 else ()
            from video_analyzer.core.overlay_builder import empty_overlay_reason
            descriptions = []
            for kind, legend, available, reason, drawable, source in entries:
                if kind in (OverlayKind.REFERENCE_INDEX, OverlayKind.SIMPLE_MOTION):
                    descriptions.append(f'{legend.title_zh} · 来源 {source}')
                    descriptions.append('；'.join(e.label_zh for e in legend.entries) if available and drawable
                                        else reason if not available else empty_overlay_reason(kind))
                if legend.colormap is not None and available and drawable:
                    spec = self._quantizer_spec = legend.colormap
                    unit = 'QIndex' if self.session.track.codec == 'av1' else 'QP'
                    preset = {'heat': '蓝→绿→红', 'sequential': '低暗→高亮', 'custom': '自定义渐变'}[spec.ramp_name]
                    self._quantizer_summary = f'{unit} {spec.min_value:g}–{spec.max_value:g} · {preset}' + (' · 固定' if self._quantizer_style.locked else ' · 自动')
            self._layer_legend = '\n'.join(descriptions)
            self.quantizerChanged.emit()
            self.annotations = value[5] if len(value) > 5 else BlockAnnotations()
            self._overlay_version += 1
            self.overlayChanged.emit()
            self.annotationsChanged.emit()
            self._error(note or '图层已就绪')
        cached = self._overlay_cache.get(key)
        if cached is not None:
            show(cached)
            return
        self._overlay_target=key
        self._error('正在提取块数据并生成叠加层…')
        session, number = self.session, self._frame
        layers, chroma, opacity = tuple(self._layers), self._chroma, self._opacity
        quantizer_style = self._quantizer_style
        def failed(message):
            self._overlay_target=None
            self._error(message)
        def render(base):
            def ready(value):
                self._overlay_cache.put(key, value)
                show(value)
            self._submit(Worker(build_overlay_image, session, number, layers, chroma, opacity,
                include_legends=True, screen_annotations=True, base=base,
                quantizer_style=quantizer_style), 'overlay', ready,failed=failed)
        self._with_blocks('overlay', render,failed=failed)

    def _with_blocks(self, consumer, ready, failed=None):
        """Layer toggles and clicks share one cancellable frame extraction."""
        session, number, chroma = self.session, self._frame, self._chroma
        target = (id(session), id(session.index), number, chroma)
        if self._block_target == target:
            self._block_waiters[consumer] = (ready, failed)
            return
        if self._block_snapshot is not None and self._block_snapshot[0] == target:
            ready(self._block_snapshot[1])
            return
        cached = None if chroma else session.cached_blocks(number)
        if cached is not None:
            self._block_snapshot = target, cached
            ready(cached)
            return
        self._invalidate('blocks')
        self._block_target = target
        self._block_waiters = {consumer: (ready, failed)}
        def fetch(cancel=None):
            return session.chroma_blocks(number, cancel=cancel) if chroma else session.blocks(number, cancel=cancel)
        def finished(blocks):
            self._block_snapshot = target, blocks
            self._block_target = None
            callbacks, self._block_waiters = self._block_waiters, {}
            for callback, _ in callbacks.values():
                callback(blocks)
        def error(message):
            self._block_target = None
            callbacks, self._block_waiters = self._block_waiters, {}
            for _, callback in callbacks.values():
                if callback is not None:
                    callback(message)
            self._error(message)
        self._submit(Worker(fetch), 'blocks', finished, failed=error)

    @Slot(int, int)
    def selectBlock(self, x, y):
        self._analysis_cancelled = False
        self._invalidate('detail')
        self._clear_selection()
        if self.session is None:
            return
        if self._shown != self._frame or self.session.index.is_light:
            self._pending_selection = (self._frame, x, y, self._chroma)
            self._detail = '正在建立帧映射并加载块信息…'
            self.changed.emit()
            if not self._request_full_analysis():
                self.seek(self._frame)
            return
        self._detail = '正在加载块信息…'
        self.changed.emit()
        def show(blocks):
            block = blocks.block_at(x, y) if blocks.ok else None
            if block is None:
                self._detail = blocks.unavailable_reason_zh or '当前位置无块数据'
                self._selected = []
            else:
                self._selected = [block.x, block.y, block.width, block.height]
                from video_analyzer.gui.views.block_detail import block_preview, block_rows
                self._detail = '\n'.join(f'{key}: {value}' for key, value in block_rows(block))
                image = self.images.get('base')
                if not image.isNull():
                    self.images.put('detail', block_preview(block, image))
                    self._detail_version += 1
            self.selectionChanged.emit()
            self.changed.emit()
        def failed(message):
            self._detail = message
            self._selected = []
            self.selectionChanged.emit()
            self._error(message)
        self._with_blocks('detail', show, failed=failed)

    @Slot()
    def cancel(self):
        self.runner.cancel_current()

    def shutdown(self):
        self.requests.reset()
        self._overlay_cache.clear()
        self.runner.cancel_current()
        if self.session is not None:
            self.runner.submit(CleanupWorker(self.session.close))
        self.runner.wait(2000)
        self.runner.clear()


@lru_cache(maxsize=1)
def register_quick_types():
    from video_analyzer.gui.quick.annotations import AnnotationCanvas
    qmlRegisterType(AnnotationCanvas, 'VideoAnalyzer', 1, 0, 'BlockAnnotations')
    from video_analyzer.gui.quick.quantizer_scale import QuantizerScale
    qmlRegisterType(QuantizerScale, 'VideoAnalyzer', 1, 0, 'QuantizerScale')


def create_engine():
    register_quick_types()
    images = FrameImages()
    engine = QQmlApplicationEngine()
    bridge = QuickBridge(images, parent=engine)
    engine.addImageProvider('frames', images)
    engine.rootContext().setContextProperty('analysis', bridge)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).with_name('Main.qml'))))
    return engine, bridge


def main():
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    engine, bridge = create_engine()
    if not engine.rootObjects():
        return 1
    app.aboutToQuit.connect(bridge.shutdown)
    if len(sys.argv) > 1:
        QTimer.singleShot(0, lambda: bridge.open_path(Path(sys.argv[1])))
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
