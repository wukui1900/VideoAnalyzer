"""GUI-thread-only view construction behind stable dock contents."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class DeferredPanel(QWidget):
    def __init__(self, factory, parent=None, *, build_on_show=False, message='正在准备面板…'):
        super().__init__(parent)
        self.created_widget = None
        self._factory = factory
        self._pending = {}
        self._closed = False
        self._build_on_show = build_on_show
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._placeholder = QLabel(message)
        self._placeholder.setWordWrap(True)
        layout.addWidget(self._placeholder)
        # Owned timer: closing/deleting the host cancels a scheduled construction.
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.timeout.connect(self._create_if_visible)

    def ensure_created(self):
        if self._closed:
            raise RuntimeError('Panel is closed')
        if self.created_widget is None:
            widget = self._factory()
            self.created_widget = widget
            self.layout().removeWidget(self._placeholder)
            self._placeholder.hide()
            self._placeholder.deleteLater()
            self.layout().addWidget(widget)
            pending, self._pending = self._pending, {}
            for method, args in pending.values():
                getattr(widget, method)(*args)
            widget.show()
        return self.created_widget

    def call_latest(self, key, method, *args):
        """Coalesce each state channel; replay channels in last-update order."""
        if self._closed:
            return
        if self.created_widget is not None:
            getattr(self.created_widget, method)(*args)
        else:
            self._pending.pop(key, None)
            self._pending[key] = (method, args)

    def showEvent(self, event):
        super().showEvent(event)
        if self._build_on_show and not self._closed and self.created_widget is None:
            self._show_timer.start(0)

    def _create_if_visible(self):
        # Tabification/restoration can transiently show a dock during layout.
        if not self._closed and self.isVisible():
            self.ensure_created()

    def shutdown(self):
        self._closed = True
        self._show_timer.stop()
        self._pending.clear()
