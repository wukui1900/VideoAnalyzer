"""固定窗口的原始采样值，不为整帧建立表格项。"""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QTableView, QVBoxLayout, QWidget


class SampleModel(QAbstractTableModel):
    def __init__(self, parent=None, *, radius=4):
        super().__init__(parent)
        self.radius=radius
        self.plane = None
        self.origin = (0, 0)
        self.hexadecimal = False

    def set_plane(self, plane, x=0, y=0):
        self.beginResetModel()
        self.plane = plane
        self.origin = (max(0, x - self.radius), max(0, y - self.radius))
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or self.plane is None else min(2*self.radius+1, self.plane.shape[0] - self.origin[1])

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or self.plane is None else min(2*self.radius+1, self.plane.shape[1] - self.origin[0])

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.plane is None:
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            x, y = self.origin
            value = int(self.plane[y + index.row(), x + index.column()])
            return f'{value:X}' if self.hexadecimal else str(value)
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            return str(section + self.origin[0 if orientation == Qt.Orientation.Horizontal else 1])
        return None


class SamplePanel(QWidget):
    context_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.frame = None
        self.position = (0, 0)
        self.component = QComboBox()
        self.component.addItems(['Y', 'U', 'V'])
        self.radix = QComboBox()
        self.radix.addItems(['十进制', '十六进制'])
        self.summary = QLabel('解码画面后查看原始采样值；点击图像定位')
        self.summary.setWordWrap(True)
        self.model = SampleModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.horizontalHeader().setDefaultSectionSize(54)
        self.component.currentIndexChanged.connect(self._refresh)
        self.radix.currentIndexChanged.connect(self._refresh)
        controls = QHBoxLayout()
        controls.addWidget(self.component)
        controls.addWidget(self.radix)
        controls.addStretch()
        enlarge = QPushButton('放大查看')
        enlarge.clicked.connect(self.open_large_view)
        controls.addWidget(enlarge)
        self._large_view = None
        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.summary)
        layout.addWidget(self.table)

    def set_frame(self, frame):
        self.frame = frame if frame is not None and frame.ok else None
        self._refresh()

    def set_position(self, x, y):
        self.position = (x, y)
        self._refresh()

    def _refresh(self, *_):
        frame = self.frame
        index = self.component.currentIndex()
        self.model.hexadecimal = bool(self.radix.currentIndex())
        if frame is None or index >= len(frame.planes):
            self.model.set_plane(None)
            self.summary.setText('所选原始分量不可用')
            self.context_changed.emit(self.summary.text())
            return
        plane = frame.planes[index]
        x = min(max(0, self.position[0]) * plane.shape[1] // frame.width, plane.shape[1] - 1)
        y = min(max(0, self.position[1]) * plane.shape[0] // frame.height, plane.shape[0] - 1)
        self.model.set_plane(plane, x, y)
        self.summary.setText(f'{self.component.currentText()} · {frame.bit_depth} bit · '
                             f'分量坐标 ({x}, {y}) = {int(plane[y, x])}\n'
                             f'来源：{frame.source.value} · 未做显示归一化')

        self.context_changed.emit(self.summary.text())
        self._fit_columns()

    def _fit_columns(self):
        columns = max(1, self.model.columnCount())
        width = max(38, min(54, self.table.viewport().width() // columns))
        self.table.horizontalHeader().setDefaultSectionSize(width)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_columns()

    def open_large_view(self):
        if self._large_view is not None:
            self._large_view.show()
            self._large_view.raise_()
            return
        dialog = QDialog(self.window())
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle('原始采样值 · 当前帧与阶段同步')
        dialog.resize(700, 480)
        layout = QVBoxLayout(dialog)
        controls = QHBoxLayout()
        for source in (self.component, self.radix):
            combo = QComboBox()
            for index in range(source.count()):
                combo.addItem(source.itemText(index))
            combo.setCurrentIndex(source.currentIndex())
            combo.currentIndexChanged.connect(source.setCurrentIndex)
            source.currentIndexChanged.connect(combo.setCurrentIndex)
            controls.addWidget(combo)
        controls.addStretch()
        layout.addLayout(controls)
        summary = QLabel(self.summary.text())
        summary.setWordWrap(True)
        self.context_changed.connect(summary.setText)
        layout.addWidget(summary)
        table = QTableView()
        table.setObjectName('large_sample_table')
        table.setModel(self.model)
        table.horizontalHeader().setDefaultSectionSize(60)
        layout.addWidget(table)
        self._large_view = dialog
        dialog.finished.connect(self._large_view_closed)
        dialog.show()

    def _large_view_closed(self, *_):
        self._large_view = None
