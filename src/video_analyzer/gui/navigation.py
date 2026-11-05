"""Navigation position is display/decode order; session identity stays decode order."""
from PySide6.QtCore import QSignalBlocker
from video_analyzer.core.navigation import FrameNavigation


class NavigationMixin:
    def _navigation(self):
        index = self.session.index if self.session is not None else None
        if getattr(self, '_navigation_index', None) is not index or not hasattr(self, '_frame_navigation'):
            self._navigation_index = index
            self._frame_navigation = FrameNavigation.from_entries(getattr(index, 'entries', ()))
        return self._frame_navigation

    def _sequence_position(self):
        return self._navigation().position(self.state.current_frame) if self.state.display_order else self.state.current_frame

    def _decode_at_position(self, position):
        if self.session is None or not 0 <= position < self.session.frame_count:
            return None
        return self._navigation().decode_at(position) if self.state.display_order else position

    def goto_position(self, position):
        number = self._decode_at_position(position)
        if number is not None:
            self.goto_frame(number)

    def _jump_to_decode(self, number):
        if self.session is not None:
            self.playback.pause()
            self.goto_frame(number)

    def _sync_navigation_position(self):
        position = self._sequence_position()
        self._syncing_seek = True
        try:
            self.seek.setValue(position)
        finally:
            self._syncing_seek = False
        with QSignalBlocker(self.frame_number):
            self.frame_number.setValue(position)
        self.frame_number.setPrefix('S ' if self.state.display_order else 'D ')
        self.frame_number.setToolTip('当前顺序的帧序号（从 0 开始）；D=解码序，S=显示序')
        self._update_position_label()
