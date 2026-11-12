"""按需取单元格的帧表；排序和筛选始终保留实际解码序号。"""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QTableView, QVBoxLayout, QWidget

from video_analyzer.gui.i18n import labels


class FrameTableModel(QAbstractTableModel):
    HEADERS = ("解码序", "显示序", "类型", "POC", "大小 / B", "QP", "切片", "ES 字节偏移", "PTS", "DTS")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []
        self.rows_by_decode = {}

    def set_entries(self, entries):
        self.beginResetModel()
        self.entries = list(entries)
        self.rows_by_decode = {e.decode_order: i for i, e in enumerate(self.entries)}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent=QModelIndex()):
        return len(self.HEADERS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.entries):
            return None
        e = self.entries[index.row()]
        values = (e.decode_order, e.display_order, e.label_zh(), e.poc, e.size_bytes,
                  e.slice_qp, e.slice_count, e.byte_offset,
                  e.pts if e.timestamp_status == 'verified' else None,
                  e.dts if e.timestamp_status == 'verified' else None)
        value = values[index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return "—" if value is None else value
        if role == Qt.ItemDataRole.UserRole:
            # A fixed type per column makes numeric sorting reliable, including missing fields.
            return ("" if value is None else value) if index.column() == 2 else (-float('inf') if value is None else value)
        if role == Qt.ItemDataRole.ForegroundRole and index.column() == 2:
            return QColor(*labels.frame_type_color(e.frame_type))
        if role == Qt.ItemDataRole.ToolTipRole:
            if index.column() in (1,2,3) and e.picture_identity is not None:
                p = e.picture_identity
                return f"{p.status} · {p.access_point.upper()} · 原始 POC LSB {p.poc_lsb}\n{p.reason_zh}"
            if index.column() in (8, 9):
                proof = e.timestamp_association
                return e.timestamp_reason_zh + (f"\n时间基 {proof.time_base} 秒/tick；轨道 {proof.stream_index}；原始包 {proof.packet_ordinal}"
                                                if proof is not None else '')
            return "数据来自帧索引；— 表示不可用。PTS / DTS 为原始时间戳，不推测时间基。"
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None


class FrameFilter(QSortFilterProxyModel):
    frame_type = ""
    query = ""

    def filterAcceptsRow(self, source_row, source_parent):
        e = self.sourceModel().entries[source_row]
        if self.frame_type == "IDR" and not e.is_idr:
            return False
        if self.frame_type and self.frame_type != "IDR" and e.frame_type.value != self.frame_type:
            return False
        return not self.query or self.query in f"{e.decode_order} {e.display_order} {e.poc} {e.label_zh()} {e.byte_offset}".lower()


class FrameTablePanel(QWidget):
    frame_selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.model = FrameTableModel(self)
        self.proxy = FrameFilter(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.search = QLineEdit()
        self.search.setPlaceholderText("查找帧号、POC 或字节偏移…")
        self.search.setClearButtonEnabled(True)
        self.kind = QComboBox()
        self.kind.addItems(["全部类型", "I", "P", "B", "IDR"])
        self.count = QLabel("0 帧")
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.clicked.connect(self._activate)
        self.table.activated.connect(self._activate)
        self.search.textChanged.connect(self._filter)
        self.kind.currentTextChanged.connect(self._filter)
        controls = QHBoxLayout()
        controls.addWidget(self.search, 1)
        controls.addWidget(self.kind)
        controls.addWidget(self.count)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addLayout(controls)
        layout.addWidget(self.table)

    def set_entries(self, entries):
        self.model.set_entries(entries)
        self._filter()

    def _filter(self, *_):
        modern = hasattr(self.proxy, 'beginFilterChange') and hasattr(self.proxy, 'endFilterChange')
        if modern:
            self.proxy.beginFilterChange()
        self.proxy.query = self.search.text().strip().lower()
        self.proxy.frame_type = "" if self.kind.currentIndex() == 0 else self.kind.currentText()
        if modern:
            self.proxy.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.proxy.invalidateFilter()
        self.count.setText(f"{self.proxy.rowCount()} / {self.model.rowCount()} 帧")

    def _activate(self, index):
        source = self.proxy.mapToSource(index)
        if source.isValid():
            self.frame_selected.emit(self.model.entries[source.row()].decode_order)

    def set_current(self, decode_order):
        row = self.model.rows_by_decode.get(decode_order)
        if row is None:
            return
        index = self.proxy.mapFromSource(self.model.index(row, 0))
        if index.isValid():
            self.table.selectRow(index.row())
            self.table.scrollTo(index)
        else:
            self.table.clearSelection()
