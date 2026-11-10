"""On-demand current-frame statistics, kept separate from stream header plots."""
import json
from PySide6.QtCore import QAbstractTableModel,QModelIndex,Qt,Signal
from PySide6.QtWidgets import QApplication,QComboBox,QHBoxLayout,QLabel,QPushButton,QTableView,QVBoxLayout,QWidget

CATEGORIES=(('预测类型（粗分类）','prediction'),('适配器块类型枚举','block_type'),
            ('编码块尺寸','size'),('量化值及缺失粒度','quantizer'),('MV 长度/列表','motion'))


from video_analyzer.core.block_statistics import format_statistics_summary as statistics_summary


class DistributionModel(QAbstractTableModel):
    headers=('分组','次数','次数占比 %','记录面积 / 像素','面积占比 %')
    def __init__(self,parent=None):
        super().__init__(parent);self.rows=[]
    def set_rows(self,rows):
        self.beginResetModel();self.rows=rows;self.endResetModel()
    def rowCount(self,parent=QModelIndex()):return 0 if parent.isValid() else len(self.rows)
    def columnCount(self,parent=QModelIndex()):return len(self.headers)
    def headerData(self,section,orientation,role=Qt.ItemDataRole.DisplayRole):
        if orientation==Qt.Orientation.Horizontal and role==Qt.ItemDataRole.DisplayRole:return self.headers[section]
    def data(self,index,role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():return None
        row=self.rows[index.row()];key=('value','count','count_percent','area','area_percent')[index.column()]
        value=row[key]
        if role in (Qt.ItemDataRole.DisplayRole,Qt.ItemDataRole.ToolTipRole):
            return '不可用' if value is None else f'{value:.3f}' if key.endswith('percent') else str(value)


class BlockStatisticsPanel(QWidget):
    requested=Signal();cancel_requested=Signal();export_requested=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self.report=None
        self.setObjectName('frame_block_statistics_content')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.summary=QLabel('按需统计当前帧的真实块数据，不代表全流结果。')
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.refresh=QPushButton('统计当前帧');self.refresh.clicked.connect(self.requested)
        self.cancel=QPushButton('取消');self.cancel.clicked.connect(self.cancel_requested)
        self.copy=QPushButton('复制 JSON');self.copy.clicked.connect(self.copy_report)
        self.export=QPushButton('导出 JSON / CSV…');self.export.clicked.connect(self.export_requested)
        self.category=QComboBox()
        for label,key in CATEGORIES:self.category.addItem(label,key)
        self.category.currentIndexChanged.connect(self._category_changed)
        self.model=DistributionModel(self);self.table=QTableView();self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True);self.table.verticalHeader().hide()
        self.table.setColumnWidth(0,200)
        controls=QHBoxLayout()
        for button in (self.refresh,self.cancel,self.copy,self.export):controls.addWidget(button)
        layout=QVBoxLayout(self);layout.setContentsMargins(8,8,8,8)
        layout.addLayout(controls);layout.addWidget(self.summary);layout.addWidget(self.category);layout.addWidget(self.table)
        self.clear()
    def clear(self,text='按需统计当前帧的真实块数据，不代表全流结果。',*,busy=False):
        self.report=None;self.summary.setText(text);self.model.set_rows([])
        self.cancel.setEnabled(busy)
        self.copy.setEnabled(False);self.export.setEnabled(False)
    def show_report(self,report):
        self.report=report;self.summary.setText(statistics_summary(report))
        self.cancel.setEnabled(False)
        self.summary.setToolTip('\n'.join(report['notes']))
        self.copy.setEnabled(True);self.export.setEnabled(True);self._category_changed()
    def _category_changed(self,*_):
        self.model.set_rows(self.report['groups'][self.category.currentData()] if self.report else [])
    def copy_report(self):
        if self.report is not None:QApplication.clipboard().setText(json.dumps(self.report,ensure_ascii=False,allow_nan=False,indent=2))
