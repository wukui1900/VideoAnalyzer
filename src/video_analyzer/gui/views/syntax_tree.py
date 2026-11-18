"""语法树视图（T080、FR-010/013、章程 VI.1）。

用 QAbstractItemModel 而非 QTreeWidget：语法树在长流上可能有数十万节点，
必须**惰性构造** —— QTreeWidget 会一次性建全部 item 对象。

树结构：AU → NAL → 语法结构 → 元素。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt, Signal, QSignalBlocker, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                              QSizePolicy, QTabWidget, QToolButton, QTreeView, QVBoxLayout, QWidget)

from video_analyzer.gui.i18n import labels
from video_analyzer.models.enums import ParseState, SourceKind
from video_analyzer.models.syntax import NalUnit, SyntaxNode
from video_analyzer.gui.canvas_controls import ContextLabel

COL_NAME, COL_VALUE, COL_OFFSET, COL_LENGTH, COL_DESC = range(5)


@dataclass
class _Row:
    """树中一行。惰性建 —— 只在父节点展开时创建子行。"""

    label: str
    value: str = ""
    bit_offset: int | None = None
    bit_length: int | None = None
    descriptor: str = ""
    nal_index: int | None = None
    node: SyntaxNode | None = None
    nal: NalUnit | None = None
    parent: "_Row | None" = None
    row_in_parent: int = 0
    _children: "list[_Row] | None" = None
    child_source: object = None

    def children(self) -> "list[_Row]":
        if self._children is None:
            self._children = self._build_children()
        return self._children

    def _build_children(self) -> "list[_Row]":
        out: list[_Row] = []
        if self.node is not None:
            for i, child in enumerate(self.node.children):
                out.append(_row_from_node(child, self, i))
        elif isinstance(self.child_source, list):
            for i, item in enumerate(self.child_source):
                if isinstance(item, NalUnit):
                    out.append(_row_from_nal(item, self, i))
        return out

    @property
    def has_children(self) -> bool:
        if self._children is not None:
            return bool(self._children)
        if self.node is not None:
            return bool(self.node.children)
        if isinstance(self.child_source, list):
            return bool(self.child_source)
        return False


def _format_value(node: SyntaxNode) -> str:
    if node.value is None:
        return ""
    if isinstance(node.value, bytes):
        head = node.value[:12].hex(" ")
        return f"{head}…" if len(node.value) > 12 else head
    if isinstance(node.value, list):
        return f"[{len(node.value)} 项]"
    return str(node.value)


def _row_from_node(node: SyntaxNode, parent: _Row, index: int) -> _Row:
    return _Row(
        label=node.name,
        value=_format_value(node),
        bit_offset=node.bit_offset,
        bit_length=node.bit_length,
        descriptor=node.descriptor or "",
        node=node,
        nal_index=parent.nal_index,
        parent=parent,
        row_in_parent=index,
    )


def _row_from_nal(nal: NalUnit, parent: _Row, index: int) -> _Row:
    state = ""
    if nal.parse_state is ParseState.FAILED:
        state = " [解析失败]"
    elif nal.parse_state is ParseState.PARTIAL:
        state = " [部分解析]"
    elif nal.parse_state is ParseState.SKIPPED_UNKNOWN:
        state = " [未解析]"
    row = _Row(
        label=f"NAL #{nal.index} {nal.label_zh}{state}",
        value=f"type={nal.nal_type}",
        bit_offset=nal.payload_offset * 8,
        bit_length=nal.length_bytes * 8,
        nal_index=nal.index,
        node=nal.syntax_root,
        nal=nal,
        parent=parent,
        row_in_parent=index,
    )
    return row


class SyntaxTreeModel(QAbstractItemModel):
    """按访问单元组织的语法树模型（FR-010）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._roots: list[_Row] = []
        self.au_rows = {}
        self.nal_rows = {}
        self.by_au = {}
        self.by_nal = {}

    def set_nals(self, nals: list[NalUnit]) -> None:
        self.beginResetModel()
        by_au: dict[int, list[NalUnit]] = {}
        for nal in nals:
            by_au.setdefault(nal.au_index, []).append(nal)
        self._roots = []
        self.au_rows = {}
        self.nal_rows = {}
        self.by_au = by_au
        self.by_nal = {n.index:n for n in nals}
        self.nal_by_root = {id(n.syntax_root): n.index for n in nals if n.syntax_root is not None}
        for i, au in enumerate(sorted(by_au)):
            self.au_rows[au] = i
            group = by_au[au]
            issues = sum(len(n.issues) for n in group)
            suffix = f"  ⚠ {issues}" if issues else ""
            row = _Row(
                label=f"AU {au}" if au >= 0 else "未归属 NAL",
                value=f"{len(group)} NAL{suffix}",
                child_source=group,
                row_in_parent=i,
            )
            self._roots.append(row)
            for j,nal in enumerate(group):
                self.nal_rows[nal.index]=(au,j)
        self.endResetModel()

    def clear(self) -> None:
        self.beginResetModel()
        self._roots = []
        self.au_rows = {}
        self.nal_rows = {}
        self.by_au = {}
        self.by_nal = {}
        self.endResetModel()

    def frame_nals(self, indices):
        """Use indexed slice associations, not an assumed AU == decode ordinal."""
        selected={}
        aus=set()
        for number in indices:
            nal=self.by_nal.get(number)
            if nal is not None:
                if nal.au_index>=0:
                    aus.add(nal.au_index)
                else:
                    selected[nal.index]=nal
        for au in aus:
            selected.update((n.index,n) for n in self.by_au[au])
        return tuple(selected[n] for n in sorted(selected))

    def index_for_hit(self, hit):
        location=self.nal_rows.get(hit.nal_index)
        if location is None or location[0]!=hit.au_index:
            return QModelIndex()
        au,number=location
        index=self.index(number,0,self.index(self.au_rows[au],0))
        for child in hit.path:
            index=self.index(child,0,index)
            if not index.isValid():
                return index
        row=index.internalPointer()
        if row.node is None or row.node.name[:512]!=hit.name:
            return QModelIndex()
        return index

    # -------------------------------------------------- QAbstractItemModel

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if not parent.isValid():
            return len(self._roots)
        row: _Row = parent.internalPointer()
        return len(row.children())

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 5

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, self._roots[row])
        parent_row: _Row = parent.internalPointer()
        children = parent_row.children()
        if row < len(children):
            return self.createIndex(row, column, children[row])
        return QModelIndex()

    def parent(self, index: QModelIndex) -> QModelIndex:
        if not index.isValid():
            return QModelIndex()
        row: _Row = index.internalPointer()
        if row.parent is None:
            return QModelIndex()
        return self.createIndex(row.parent.row_in_parent, 0, row.parent)

    def hasChildren(self, parent: QModelIndex = QModelIndex()) -> bool:
        if not parent.isValid():
            return bool(self._roots)
        row: _Row = parent.internalPointer()
        return row.has_children

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row: _Row = index.internalPointer()

        if role == Qt.ItemDataRole.DisplayRole:
            col = index.column()
            if col == COL_NAME:
                return row.label
            if col == COL_VALUE:
                return row.value
            if col == COL_OFFSET:
                return "" if row.bit_offset is None else str(row.bit_offset)
            if col == COL_LENGTH:
                return "" if row.bit_length is None else str(row.bit_length)
            if col == COL_DESC:
                return row.descriptor
            return None

        if role == Qt.ItemDataRole.ForegroundRole:
            if row.nal is not None and row.nal.issues:
                return QColor(220, 120, 90)
            if row.descriptor == "derived" or (row.node is not None and row.node.source is SourceKind.DERIVED):
                # 推导值与码流直读值视觉上要能区分（章程 I.2）
                return QColor(150, 150, 190)
            return None

        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip(row)

        if role == Qt.ItemDataRole.UserRole:
            return row
        return None

    def _tooltip(self, row: _Row) -> str:
        parts = [row.label]
        if row.bit_offset is not None:
            byte = row.bit_offset // 8
            parts.append(f"比特偏移 {row.bit_offset}（字节 {byte}）")
        if row.bit_length:
            parts.append(f"长度 {row.bit_length} 比特")
        if row.descriptor == "derived":
            parts.append("推导值（不占码流比特）")
        if row.node is not None:
            parts.append(f'来源：{row.node.source.value}')
        if row.nal is not None and row.nal.issues:
            parts.extend(f"⚠ {i.message_zh}" for i in row.nal.issues[:3])
        return "\n".join(parts)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ):
        if (
            orientation is Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
        ):
            return labels.SYNTAX_TREE_HEADERS[section]
        return None


class SyntaxTreePanel(QWidget):
    """语法树面板 —— 树 + 选中节点的十六进制上下文（FR-013）。"""

    node_selected = Signal(object)
    search_invalidated = Signal()
    search_requested = Signal(str)
    full_analysis_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.model = SyntaxTreeModel(self)
        self.tree = QTreeView(self)
        self.tree.setModel(self.model)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)  # 大树的渲染优化
        self.tree.setColumnWidth(COL_NAME, 280)
        self.tree.setColumnWidth(COL_VALUE, 90)
        self.model_generation=0
        self.scope_token=None
        self.scope_nals=()
        self.scope_light=False
        self.file_name=''
        self.hits=()
        self._result=None
        self._current_hit=-1
        self.scope_label=QLabel('当前帧语法 · 请先打开码流')
        self.scope_label.setTextFormat(Qt.TextFormat.PlainText)
        self.scope_label.setWordWrap(True)
        self.search=QLineEdit()
        self.search.setObjectName('syntax_search')
        self.search.setPlaceholderText('当前 AU：字段名 / 数值，空格组合条件')
        self.search.setToolTip('按字段名、值预览和描述符进行文字匹配；空格分词须同时匹配。长数组/字节只搜索预览，不使用正则表达式。')
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(256)
        self.search.setEnabled(False)
        self.search.textChanged.connect(self._schedule_search)
        self.search.returnPressed.connect(self.find_next)
        self._search_timer=QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(lambda:self.search_requested.emit(self.search.text()))
        controls=QHBoxLayout()
        controls.setContentsMargins(0,0,0,0)
        controls.addWidget(self.search,1)
        self.previous=QToolButton()
        self.previous.setText('↑')
        self.previous.setToolTip('上一匹配（Shift+F3）')
        self.previous.clicked.connect(lambda:self.find_next(-1))
        self.next=QToolButton()
        self.next.setText('↓')
        self.next.setToolTip('下一匹配（F3 / Enter）')
        self.next.clicked.connect(lambda:self.find_next(1))
        self.copy=QToolButton()
        self.copy.setText('复制')
        self.copy.setToolTip('复制当前字段位置、路径和值预览（JSON）')
        self.copy.clicked.connect(self.copy_hit)
        for button in (self.previous,self.next,self.copy):
            button.setEnabled(False)
            controls.addWidget(button)
        self.result_choice=QComboBox()
        self.result_choice.setObjectName('syntax_search_results')
        self.result_choice.setMinimumContentsLength(15)
        self.result_choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.result_choice.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self.result_choice.setMaxVisibleItems(12)
        self.result_choice.activated.connect(self.activate_hit)
        self.result_choice.hide()
        self.search_status=QLabel('只搜索当前帧关联 AU 中已解析的字段，不自动追溯参数集')
        self.search_status.setWordWrap(True)
        self.breadcrumb=ContextLabel()
        self.breadcrumb.setTextFormat(Qt.TextFormat.PlainText)
        self.breadcrumb.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self.breadcrumb.setMinimumHeight(self.fontMetrics().height()+6)
        self.breadcrumb.hide()
        self.prepare=QToolButton()
        self.prepare.setText('建立完整帧映射以搜索语法')
        self.prepare.clicked.connect(self.full_analysis_requested)
        self.prepare.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.search_header = QWidget(self)
        header = QVBoxLayout(self.search_header)
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(self.scope_label)
        self.parameter_sets = QComboBox()
        self.parameter_sets.addItem('本帧参数集不可用')
        self.parameter_sets.setEnabled(False)
        self.parameter_sets.activated.connect(self._open_parameter_set)
        header.addWidget(self.parameter_sets)
        header.addLayout(controls)
        header.addWidget(self.result_choice)
        header.addWidget(self.search_status)
        header.addWidget(self.breadcrumb)
        header.addWidget(self.prepare)
        layout.addWidget(self.search_header)
        from video_analyzer.gui.views.nal_table import NalTablePanel
        self.nal_table = NalTablePanel(self)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('syntax_tabs')
        self.tabs.addTab(self.tree, '字段树')
        self.tabs.addTab(self.nal_table, 'NAL 列表 / 导出')
        self._tab_vertical_policies = {page:page.sizePolicy().verticalPolicy()
                                       for page in (self.tree, self.nal_table)}
        self.tabs.currentChanged.connect(self._update_tab_geometry)
        self._update_tab_geometry(0)
        layout.addWidget(self.tabs)

        self.tree.selectionModel().selectionChanged.connect(self._on_selection)

    def _update_tab_geometry(self, index):
        self.search_header.setVisible(index == 0)
        # QStackedLayout otherwise includes the hidden NAL page's controls in
        # its minimum height, forcing the whole window taller during search.
        for page, original in self._tab_vertical_policies.items():
            policy = page.sizePolicy()
            policy.setVerticalPolicy(original if page is self.tabs.currentWidget()
                                     else QSizePolicy.Policy.Ignored)
            page.setSizePolicy(policy)
        self.tabs.updateGeometry()

    def set_nals(self, nals: list[NalUnit]) -> None:
        self._search_timer.stop()
        self.model_generation+=1
        self.scope_token=None
        self.scope_nals=()
        self.search_invalidated.emit()
        self.clear_search('等待当前帧语法就绪')
        self.model.set_nals(nals)
        self.nal_table.set_catalog()

    def set_parameter_sets(self, sets):
        with QSignalBlocker(self.parameter_sets):
            self.parameter_sets.clear()
            self.parameter_sets.addItem('本帧参数集…' if sets else '本帧参数集不可用')
            for kind, key, index, root in sets:
                if index is None:
                    index = self.model.nal_by_root.get(id(root))
                if index is not None:
                    self.parameter_sets.addItem(f'{kind} {key[0]} · v{key[1]}', index)
            self.parameter_sets.setEnabled(self.parameter_sets.count() > 1)

    def _open_parameter_set(self, position):
        number = self.parameter_sets.itemData(position)
        if number is None or number not in self.model.nal_rows:
            return
        au, row = self.model.nal_rows[number]
        parent = self.model.index(self.model.au_rows[au], 0)
        index = self.model.index(row, 0, parent)
        self.tabs.setCurrentWidget(self.tree)
        self.tree.expand(parent)
        self.tree.expand(index)
        self.tree.setCurrentIndex(index)
        self.tree.scrollTo(index)

    def set_frame_scope(self, entry, token, *, light=False, file_name=''):
        identity=(token,entry.decode_order if entry is not None else None)
        if self.scope_token==identity:
            return
        self.scope_token=identity
        self.scope_light=light
        self.file_name=file_name
        self.scope_label.setToolTip(file_name)
        self.scope_nals=self.model.frame_nals(entry.nal_indices) if entry is not None and not light else ()
        self.prepare.setVisible(light)
        self.search.setEnabled(bool(self.scope_nals) and not light)
        if entry is None:
            self.scope_label.setText('当前帧没有可靠的语法关联')
        else:
            aus=sorted({n.au_index for n in self.scope_nals})
            label=', '.join(str(n) if n>=0 else '未归属' for n in aus)
            self.scope_label.setText(f'D{entry.decode_order} / S{entry.display_order if entry.display_order is not None else "—"} / '
                                    f'POC {entry.poc if entry.poc is not None else "—"} · AU {label or "—"}')
            if aus:
                self.select_access_unit(aus[0])
        self._schedule_search()

    def clear_search(self, message):
        self.hits=()
        self._result=None
        self._current_hit=-1
        with QSignalBlocker(self.result_choice):
            self.result_choice.clear()
        self.result_choice.hide()
        self.breadcrumb.hide()
        self.search_status.setText(message)
        for button in (self.previous,self.next,self.copy):
            button.setEnabled(False)

    def _schedule_search(self,*_):
        self._search_timer.stop()
        self.search_invalidated.emit()
        message=('轻量索引未提供完整语法，请先建立完整帧映射' if self.scope_light else
                 '当前帧没有可搜索的语法关联' if not self.scope_nals else
                 '正在搜索当前 AU 的已解析字段…' if self.search.text().strip() else
                 '输入字段名或数值；只搜索当前关联 AU 的已解析字段')
        self.clear_search(message)
        if getattr(self,'search_suspended',False):
            self.search_status.setText('播放中暂停语法搜索；暂停后搜索当前帧')
        elif self.search.isEnabled() and self.search.text().strip():
            self._search_timer.start()

    def show_search_result(self, result):
        self._result=result
        self.hits=result.hits
        with QSignalBlocker(self.result_choice):
            self.result_choice.clear()
            for hit in result.hits:
                self.result_choice.addItem(f'{hit.name} = {hit.value}')
        self.result_choice.setVisible(bool(result.hits))
        if result.hits:
            self.activate_hit(0)
        else:
            self._update_search_status()

    def _update_search_status(self):
        result=self._result
        if result is None:
            return
        amount=(f'{self._current_hit+1} / {len(self.hits)}' if self._current_hit>=0 else
                f'共 {len(self.hits)} 个匹配 · 当前树选择未激活匹配' if self.hits else '0 个匹配')
        notes=[]
        if 'results' in result.limits:
            notes.append('超过 200 个匹配，仅显示前 200')
        if 'nodes' in result.limits:
            notes.append('达到节点预算，未搜索完')
        if 'depth' in result.limits:
            notes.append('深层结构未全部搜索')
        if result.unparsed_nals:
            notes.append(f'{result.unparsed_nals} 个单元未解析')
        self.search_status.setText(amount+' · 当前 AU 已解析字段'+(' · '+'；'.join(notes) if notes else ''))

    def activate_hit(self, number):
        self.tabs.setCurrentWidget(self.tree)
        if not 0<=number<len(self.hits):
            return
        hit=self.hits[number]
        index=self.model.index_for_hit(hit)
        if not index.isValid():
            self.clear_search('结果路径已变化，请重新搜索')
            return
        parents=[]
        parent=index.parent()
        while parent.isValid():
            parents.append(parent)
            parent=parent.parent()
        for parent in reversed(parents):
            self.tree.expand(parent)
        with QSignalBlocker(self.tree.selectionModel()):
            self.tree.setCurrentIndex(index)
        self.tree.scrollTo(index,QTreeView.ScrollHint.PositionAtCenter)
        self._set_active_hit(number)
        self.node_selected.emit(index.internalPointer())

    def _set_active_hit(self,number):
        self._current_hit=number
        with QSignalBlocker(self.result_choice):
            self.result_choice.setCurrentIndex(number)
        if number>=0:
            hit=self.hits[number]
            self.result_choice.setToolTip(hit.breadcrumb)
            location=f'ES bit {hit.bit_offset} / {hit.bit_length} bit' if hit.bit_offset is not None else '推导值或无有效比特范围'
            self.breadcrumb.set_context(f'{hit.breadcrumb} · {hit.source} · {location}')
            self.breadcrumb.show()
        else:
            self.result_choice.setToolTip('选择匹配字段')
            self.breadcrumb.hide()
        self.previous.setEnabled(bool(self.hits))
        self.next.setEnabled(bool(self.hits))
        self.copy.setEnabled(number>=0)
        self._update_search_status()

    def find_next(self, direction=1):
        if self._search_timer.isActive() or not self.hits:
            self._search_timer.stop()
            if self.search.isEnabled() and self.search.text().strip():
                self.search_requested.emit(self.search.text())
        else:
            target=(self._current_hit+direction)%len(self.hits) if self._current_hit>=0 else (0 if direction>0 else len(self.hits)-1)
            self.activate_hit(target)

    def copy_hit(self):
        if 0<=self._current_hit<len(self.hits):
            import json
            report=self.hits[self._current_hit].as_dict()
            report.update(context=self.scope_label.text(),query=self.search.text(),
                          file=self.file_name,report_type='syntax_field_location',schema_version='1.0')
            QApplication.clipboard().setText(json.dumps(report,ensure_ascii=False,indent=2))

    def select_access_unit(self, decode_order):
        """帧导航同步 AU，不触发用户选中语法字段的字节读取。"""
        row = self.model.au_rows.get(decode_order)
        if row is None:
            return
        index = self.model.index(row, 0)
        with QSignalBlocker(self.tree.selectionModel()):
            self.tree.setCurrentIndex(index)
        self.tree.scrollTo(index)

    def clear(self) -> None:
        self.set_nals([])
        self.search.setEnabled(False)
        self.prepare.hide()
        self.scope_label.setText('当前帧语法 · 请先打开码流')

    def _on_selection(self, *_args) -> None:
        indexes = self.tree.selectionModel().selectedIndexes()
        if not indexes:
            self._set_active_hit(-1)
            return
        row = indexes[0].internalPointer()
        path=[]
        parent=row
        while parent.parent is not None and parent.nal is None:
            path.append(parent.row_in_parent)
            parent=parent.parent
        path=tuple(reversed(path))
        number=next((i for i,hit in enumerate(self.hits)
                     if hit.nal_index==row.nal_index and hit.path==path),-1)
        self._set_active_hit(number)
        self.node_selected.emit(row)
