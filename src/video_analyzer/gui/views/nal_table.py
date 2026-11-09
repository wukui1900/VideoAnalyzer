"""Virtual NAL table. Metadata comes from the existing scanner, never GUI file reads."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal, QSignalBlocker
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel,
    QPushButton, QTableView, QVBoxLayout, QWidget)
from video_analyzer.export.nal_export import NalRange
from video_analyzer.models.enums import nal_type_label_zh


HEVC_NAMES = {
    0: 'TRAIL_N', 1: 'TRAIL_R', 2: 'TSA_N', 3: 'TSA_R',
    4: 'STSA_N', 5: 'STSA_R', 6: 'RADL_N', 7: 'RADL_R',
    8: 'RASL_N', 9: 'RASL_R', 16: 'BLA_W_LP', 17: 'BLA_W_RADL',
    18: 'BLA_N_LP', 19: 'IDR_W_RADL', 20: 'IDR_N_LP', 21: 'CRA',
    32: 'VPS', 33: 'SPS', 34: 'PPS', 35: 'AUD', 36: 'EOS',
    37: 'EOB', 38: 'FD', 39: 'PREFIX_SEI', 40: 'SUFFIX_SEI',
}
VVC_NAMES = {0:'TRAIL',1:'STSA',2:'RADL',3:'RASL',7:'IDR_W_RADL',8:'IDR_N_LP',9:'CRA',10:'GDR',12:'OPI',13:'DCI',14:'VPS',15:'SPS',16:'PPS',17:'PREFIX_APS',18:'SUFFIX_APS',19:'PH',20:'AUD',21:'EOS',22:'EOB',23:'PREFIX_SEI',24:'SUFFIX_SEI',25:'FD'}


def type_label(codec, number):
    if codec == 'h264':
        return nal_type_label_zh(number)
    return (HEVC_NAMES if codec == 'hevc' else VVC_NAMES).get(number, f'{codec.upper()} type {number}')


class NalTableModel(QAbstractTableModel):
    headers = ('NAL #', 'AU', '类型', 'ES 起始码位置 / B', 'NAL 头位置 / B',
               '载荷长度 / B', '导出长度 / B', 'TID', 'Layer', '参数集版本（首次定义）', '解析状态')

    def __init__(self, parent=None):
        super().__init__(parent)
        self.raw = ()
        self.by_index = {}
        self.parsed = {}
        self.versions = {}
        self.codec = ''
        self.es_size = 0

    def set_catalog(self, nals=(), raw=(), codec='', es_size=0, store=None):
        self.beginResetModel()
        self.raw = tuple(raw)
        self.by_index = {n.index:i for i,n in enumerate(self.raw)}
        self.parsed = {n.index:n for n in nals}
        self.codec, self.es_size = codec, es_size
        self.versions = {}
        for kind in ('vps', 'sps', 'pps'):
            for key, number in getattr(store, kind + '_nal_index', {}).items():
                self.versions[number] = f'{kind.upper()} id={key[0]} v{key[1]}'
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.raw)

    def columnCount(self, parent=QModelIndex()):
        return len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.headers[section]

    def range_at(self, row):
        raw = self.raw[row]
        end = self.raw[row+1].start_code_offset if row+1 < len(self.raw) else self.es_size
        return NalRange(raw.index, raw.start_code_offset, end-raw.start_code_offset, raw.start_code_length)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        raw = self.raw[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return raw.nal_type
        if role == Qt.ItemDataRole.ToolTipRole:
            return '位置是抽取后 ES 的绝对字节坐标，不是容器偏移。导出长度含原始起始码及到下一单元前的尾随字节；集合不保证独立解码。'
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        col = index.column()
        parsed = self.parsed.get(raw.index)
        values = (raw.index, raw.au_index if raw.au_index >= 0 else '—',
            f'{raw.nal_type} · {type_label(self.codec, raw.nal_type)}',
            raw.start_code_offset, raw.payload_offset, raw.payload_length,
            self.range_at(index.row()).size,
            raw.temporal_id if self.codec in ('hevc', 'vvc') else '—',
            raw.nuh_layer_id if self.codec in ('hevc', 'vvc') else '—',
            self.versions.get(raw.index, '—'), parsed.parse_state.value if parsed else '未解析')
        return str(values[col])


class NalFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.nal_type = None

    def set_type(self, number):
        if hasattr(self, 'endFilterChange'):
            self.beginFilterChange()
            self.nal_type = number
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:  # Qt 6.6–6.9 compatibility
            self.nal_type = number
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        return self.nal_type is None or self.sourceModel().raw[row].nal_type == self.nal_type


class NalTablePanel(QWidget):
    nal_selected = Signal(object)
    export_requested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('nal_table_panel')
        self.model = NalTableModel(self)
        self.proxy = NalFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setObjectName('nal_table')
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        for column, width in enumerate((60, 60, 160, 130, 130, 110, 110, 45, 50, 200, 110)):
            self.table.setColumnWidth(column, width)
        self.type_filter = QComboBox()
        self.type_filter.setObjectName('nal_type_filter')
        self.type_filter.addItem('全部 NAL 类型', None)
        self.type_filter.currentIndexChanged.connect(self._filter)
        self.parameters = QComboBox()
        self.parameters.setObjectName('nal_parameter_versions')
        self.parameters.addItem('跳转到已记录的参数集版本', None)
        self.parameters.activated.connect(self._jump_parameter)
        self.export_button = QPushButton('导出选中 NAL…')
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(lambda: self.export_requested.emit(self.selected_ranges()))
        self.status = QLabel('未加载 Annex-B NAL')
        note = QLabel('全流 NAL 列表 · ES 字节坐标 · Ctrl/Shift 多选；导出保持源码流顺序，不保证独立解码。版本仅显示后端明确记录的首次定义。')
        note.setWordWrap(True)
        controls = QHBoxLayout()
        controls.addWidget(self.type_filter)
        controls.addWidget(self.export_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(note)
        layout.addLayout(controls)
        layout.addWidget(self.parameters)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.selectionModel().currentRowChanged.connect(self._current_changed)

    def set_catalog(self, nals=(), raw=(), codec='', es_size=0, store=None):
        self.model.set_catalog(nals, raw, codec, es_size, store)
        with QSignalBlocker(self.type_filter):
            self.type_filter.clear()
            self.type_filter.addItem('全部 NAL 类型', None)
            for number in sorted({n.nal_type for n in self.model.raw}):
                self.type_filter.addItem(f'{number} · {type_label(codec, number)}', number)
        self.parameters.clear()
        self.parameters.addItem('跳转到已记录的参数集版本', None)
        for number, label in sorted(self.model.versions.items()):
            if number in self.model.by_index:
                self.parameters.addItem(f'{label} → NAL #{number}', number)
        self.parameters.setEnabled(self.parameters.count() > 1)
        self._filter()

    def _filter(self):
        self.table.clearSelection()  # hidden rows must never be silently exported
        self.proxy.set_type(self.type_filter.currentData())
        self._selection_changed()

    def selected_ranges(self):
        return tuple(self.model.range_at(self.proxy.mapToSource(index).row())
            for index in self.table.selectionModel().selectedRows())

    def _selection_changed(self, *_):
        count = len(self.table.selectionModel().selectedRows())
        self.export_button.setEnabled(count > 0)
        text = f'{self.proxy.rowCount()} / {self.model.rowCount()} NAL · 已选 {count}'
        if self.model.codec and self.model.codec not in ('h264', 'hevc', 'vvc'):
            text = '当前编码不提供 Annex-B NAL 列表与集合导出'
        self.status.setText(text)

    def _current_changed(self, current, previous):
        if current.isValid():
            raw = self.model.raw[self.proxy.mapToSource(current).row()]
            self.nal_selected.emit(raw)

    def _jump_parameter(self, index):
        number = self.parameters.itemData(index)
        if number is None:
            return
        self.type_filter.setCurrentIndex(0)
        source = self.model.index(self.model.by_index[number], 0)
        mapped = self.proxy.mapFromSource(source)
        self.table.setCurrentIndex(mapped)
        self.table.scrollTo(mapped)
