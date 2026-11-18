"""Idle, cancellable preview generation. Only visible final-output frames are requested."""
from PySide6.QtCore import QSignalBlocker, QTimer

from video_analyzer.core.color import frame_to_rgb
from video_analyzer.gui.views.picture_view import numpy_to_qimage
from video_analyzer.gui.workers import Worker


def thumbnail_image(frame):
    """Downsample planes before RGB conversion; never build a full-resolution RGB preview."""
    import math
    if not frame.ok:
        return None
    step = max(1, math.ceil(frame.width / 184), math.ceil(frame.height / 104))
    planes = tuple(plane[::step, ::step] for plane in frame.planes)
    height, width = planes[0].shape
    small = frame.model_copy(update=dict(width=width, height=height, planes=planes))
    return numpy_to_qimage(frame_to_rgb(small))


class FilmstripMixin:
    def _build_filmstrip(self):
        self._preview_active = False
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(180)
        self._preview_timer.timeout.connect(self._request_visible_previews)
        self.thumbnails.zoom_requested.connect(self._anchor_timeline_zoom)
        self.thumbnails.range_selected.connect(self._mark_timeline_range)
        self.thumbnails.viewport_changed.connect(self._schedule_previews)
        self.thumb_scroll.horizontalScrollBar().valueChanged.connect(self._preview_scrolled)
        self.thumb_dock.visibilityChanged.connect(self._preview_scrolled)

    def _anchor_timeline_zoom(self, old, new):
        bar = self.thumb_scroll.horizontalScrollBar()
        bar.setValue(bar.value() + new - old)

    def _mark_timeline_range(self, start, end):
        self._timeline_range = (start, end, self.state.display_order)
        self._update_bookmark_menu()
        self.statusBar().showMessage(f'已选时间线区间 D{start}–D{end}，可在帧标记菜单中保存', 5000)

    def _stop_previews(self):
        self._preview_timer.stop()
        self._preview_active = False
        self._invalidate('thumbnails')

    def _preview_scrolled(self, *_):
        self._stop_previews()
        self._schedule_previews()

    def _schedule_previews(self, *_):
        if not self._preview_active and self.thumbnails.shows_previews:
            self._preview_timer.start()

    def _set_filmstrip_mode(self, enabled):
        self._set_filmstrip_view('preview' if enabled else 'size')

    def _set_filmstrip_view(self, mode):
        self._stop_previews()
        self.thumbnails.set_mode(mode)
        with QSignalBlocker(self.filmstrip_mode), QSignalBlocker(self.act_filmstrip):
            self.filmstrip_mode.setCurrentIndex(self.filmstrip_mode.findData(mode))
            self.act_filmstrip.setChecked(mode == 'preview')
        self.thumb_scroll.setFixedHeight(112 if mode == 'preview' else 96)
        self._follow_strip_frame()
        self._schedule_previews()

    def _follow_strip_frame(self):
        cell = self.thumbnails.cell_for_decode(self.state.current_frame)
        width = self.thumbnails.cell_width
        if cell is not None:
            self.thumb_scroll.ensureVisible(cell * width + width // 2, 0, width // 2, 0)

    def _request_visible_previews(self):
        if (self.session is None or self._preview_active or not self.thumb_scroll.isVisible() or
            self._displayed_frame != self.state.current_frame or self._upgrading or
            self.playback.state.playing):
            return
        if not self.thumbnails.shows_previews:
            return
        if self.runner.busy:
            self._preview_timer.start()
            return
        scroll = self.thumb_scroll
        numbers = self.thumbnails.missing_previews(scroll.horizontalScrollBar().value(), scroll.viewport().width())
        if not numbers:
            return
        self._preview_active = True
        session = self.session

        def generate(*, cancel=None):
            result = []
            for number in numbers:
                cancel.raise_if_cancelled()
                frame = session.frame(number, cancel=cancel)
                image = thumbnail_image(frame)
                cancel.raise_if_cancelled()
                result.append((number, image, frame.error_zh))
            return result

        def ready(result):
            self._preview_active = False
            for number, image, reason in result:
                self.thumbnails.put_thumbnail(number, image, reason)
            self._schedule_previews()

        def failed(message):
            self._preview_active = False
            for number in numbers:
                self.thumbnails.put_thumbnail(number, None, message)
        self._submit(Worker(generate), 'thumbnails', ready, failed=failed,
                     cancelled=lambda: setattr(self, '_preview_active', False))
