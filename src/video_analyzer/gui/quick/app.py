"""Run with python -m video_analyzer.gui.quick.app [stream]."""
from __future__ import annotations

import sys
from pathlib import Path
from threading import RLock

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QTimer
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickImageProvider

from video_analyzer.core.preparation import prepare_session
from video_analyzer.core.presentation import PresentationController
from video_analyzer.gui.workers import TaskRunner, Worker, IterWorker, CleanupWorker
from video_analyzer.gui.rendering import build_overlay_image
from video_analyzer.gui.views.picture_view import numpy_to_qimage, yuv420_to_rgb
from video_analyzer.models.enums import OverlayKind


class FrameImages(QQuickImageProvider):
    """Two bounded image slots, copied under a lock; no frame history retained."""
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


class QuickBridge(QObject):
    changed = Signal()
    baseChanged = Signal()
    overlayChanged = Signal()
    selectionChanged = Signal()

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
        self._selected = []
        self._width, self._height = 0, 0

    status = Property(str, lambda self: self._status, notify=changed)
    frame = Property(int, lambda self: self._frame, notify=changed)
    frameCount = Property(int, lambda self: self.session.frame_count if self.session else 0, notify=changed)
    baseSource = Property(str, lambda self: f'image://frames/base?{self._base_version}' if self._base_version else '', notify=baseChanged)
    overlaySource = Property(str, lambda self: f'image://frames/overlay?{self._overlay_version}' if not self.images.images.get('overlay', QImage()).isNull() else '', notify=overlayChanged)
    videoWidth = Property(int, lambda self: self._width, notify=changed)
    videoHeight = Property(int, lambda self: self._height, notify=changed)
    detail = Property(str, lambda self: self._detail, notify=changed)
    selected = Property('QVariantList', lambda self: self._selected, notify=selectionChanged)

    def _invalidate(self, channel):
        self.requests.issue(channel)
        cancel = getattr(self.runner, 'cancel_key', None)
        if cancel is not None:
            cancel(channel)

    def _submit(self, worker, channel, done, progress=None, failed=None):
        context = self.requests.issue(channel)
        worker.signals.finished.connect(lambda value: done(value) if self.requests.accepts(context) else None)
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
            old_session = self.session
            self.session = value.session
            if old_session is not None:
                self.runner.submit(CleanupWorker(old_session.clear_caches))
            self._shown = None
            self._detail = ''
            self._error(f'{path.name} · {self.session.frame_count} 帧')
            self.seek(0)
        self._submit(IterWorker(work, result_getter=lambda: prepared['value']), 'open', commit,
                     progress=lambda p: self._error(f'{p.stage_zh} {p.done}/{p.total}'))

    @Slot(int)
    def seek(self, number):
        if self.session is None or not 0 <= number < self.session.frame_count:
            return
        if self._frame != number:
            self._pending_selection = None
        self._frame = number
        self._shown = None
        self._detail = ''
        self._selected = []
        self.selectionChanged.emit()
        self._invalidate('overlay')
        self._invalidate('detail')
        self.images.put('overlay', None)
        self.overlayChanged.emit()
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
            pending = self._pending_selection
            if pending and pending[0] == number and pending[3] == self._chroma:
                self._pending_selection = None
                self.selectBlock(pending[1], pending[2])
        def failed(message):
            self._pending_selection = None
            self._detail = f'图像解码失败，无法匹配块信息：{message}'
            self._error(message)
        self._submit(Worker(decode), 'frame', show, failed=failed)

    @Slot(str, bool)
    def setLayer(self, name, enabled):
        self._analysis_cancelled = False
        kind = OverlayKind(name)
        self._layers = [item for item in self._layers if item != kind]
        if enabled:
            self._layers.append(kind)
        self._refresh_overlay()

    @Slot(bool)
    def setChroma(self, enabled):
        self._analysis_cancelled = False
        self._chroma = enabled
        self._pending_selection = None
        self._invalidate('detail')
        self._detail = ''
        self._selected = []
        self.selectionChanged.emit()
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
            self.seek(self._frame)
            self._detail = message
            self._error(message)
        worker = Worker(work)
        self._submit(worker, 'analysis', ready,
            progress=lambda p: self._error(f'{p.stage_zh} {p.done}/{p.total}'), failed=failed)
        return True

    def _refresh_overlay(self):
        self._invalidate('overlay')
        if not self._layers:
            self.images.put('overlay', None)
            self.overlayChanged.emit()
            return
        if self._request_full_analysis():
            return
        if self._shown != self._frame:
            return
        def show(value):
            _, image, note, *blocks = value
            self.images.put('overlay', image)
            self._overlay_version += 1
            self.overlayChanged.emit()
            self._error(note or '图层已就绪')
        self._error('正在提取块数据并生成叠加层…')
        self._submit(Worker(build_overlay_image, self.session, self._frame,
                            tuple(self._layers), self._chroma, self._opacity), 'overlay', show)

    @Slot(int, int)
    def selectBlock(self, x, y):
        self._analysis_cancelled = False
        if self.session is None:
            return
        if self._shown != self._frame or self.session.index.is_light:
            self._pending_selection = (self._frame, x, y, self._chroma)
            self._detail = '正在建立帧映射并加载块信息…'
            self.changed.emit()
            if not self._request_full_analysis():
                self.seek(self._frame)
            return
        session, number, chroma = self.session, self._frame, self._chroma
        self._detail = '正在加载块信息…'
        self.changed.emit()
        def fetch(cancel=None):
            cancel.raise_if_cancelled()
            return session.chroma_blocks(number, cancel=cancel) if chroma else session.blocks(number, cancel=cancel)
        def show(blocks):
            block = blocks.block_at(x, y) if blocks.ok else None
            if block is None:
                self._detail = blocks.unavailable_reason_zh or '当前位置无块数据'
                self._selected = []
            else:
                self._selected = [block.x, block.y, block.width, block.height]
                self._detail = (f'位置 ({block.x}, {block.y})\n尺寸 {block.width}×{block.height}'
                                f'\nQP {block.qp if block.qp is not None else "不可用"}'
                                f'\n类型 {block.mb_type.value}\n来源 {block.source.value}'
                                f'\n运动矢量 {len(block.motion_vectors)}')
                for mv in block.motion_vectors:
                    self._detail += f'\nL{mv.list_idx} MV ({mv.pixel_dx}, {mv.pixel_dy}) ref={mv.ref_idx}'
                for key, stat in sorted(block.extra.items()):
                    self._detail += f'\n{key}: {stat.value}'
            self.selectionChanged.emit()
            self.changed.emit()
        def failed(message):
            self._detail = message
            self._selected = []
            self.selectionChanged.emit()
            self._error(message)
        self._submit(Worker(fetch), 'detail', show, failed=failed)

    @Slot()
    def cancel(self):
        self.runner.cancel_current()

    def shutdown(self):
        self.requests.reset()
        self.runner.cancel_current()
        if self.session is not None:
            self.runner.submit(CleanupWorker(self.session.clear_caches))
        self.runner.wait(2000)
        self.runner.clear()


def create_engine():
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
