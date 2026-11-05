"""只显示有界、真实的 ES 字节；选择比特范围映射到所覆盖的十六进制字节。"""
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QFontDatabase, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget


class HexPanel(QWidget):
    offset_requested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.summary = QLabel("选择语法元素，定位原始 ES 字节")
        self.summary.setWordWrap(True)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self._context = None
        controls = QHBoxLayout()
        self.previous = QPushButton('上一页')
        self.next = QPushButton('下一页')
        self.offset = QLineEdit()
        self.offset.setPlaceholderText('ES 字节偏移：十进制或 0x…')
        self.offset.setToolTip('可输入 64 位文件字节偏移；不是容器偏移')
        self.previous.clicked.connect(lambda: self._page(-1))
        self.next.clicked.connect(lambda: self._page(1))
        self.offset.returnPressed.connect(self._seek)
        controls.addWidget(self.previous)
        controls.addWidget(self.next)
        controls.addWidget(self.offset)
        layout.addLayout(controls)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        layout.addWidget(self.summary)
        layout.addWidget(self.text)

    def clear(self, message="选择语法元素，定位原始 ES 字节"):
        self.summary.setText(message)
        self._context = None
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.offset.clear()
        self.text.clear()

    def _page(self, direction):
        if self._context is None:
            return
        target = max(0, self._context.offset + direction * 256)
        if target < self._context.file_size:
            self.offset_requested.emit(target)

    def _seek(self):
        try:
            text = self.offset.text().strip()
            value = int(text, 16 if text.lower().startswith('0x') else 10)
            if not 0 <= value < 2**63:
                raise ValueError()
        except ValueError:
            self.summary.setText('请输入有效的非负字节偏移（十进制或 0x 十六进制）')
            return
        self.offset_requested.emit(value)

    def show_context(self, context):
        self._context = context
        self.offset.setText(str(context.offset))
        self.previous.setEnabled(context.offset > 0)
        self.next.setEnabled(context.offset + len(context.data) < context.file_size)
        self.summary.setText(
            f"ES 比特偏移 {context.bit_offset} · 长度 {context.bit_length} bit\n"
            f"真实文件字节 · 窗口 {context.offset}–{context.offset + len(context.data) - 1}"
            " · 高亮包含所选比特的字节"
        )
        if not context.selected:
            self.summary.setText(f'ES 原始字节 · 窗口 {context.offset}–{context.offset + len(context.data) - 1} · 文件 {context.file_size:,} 字节')
        self.text.setPlainText(context.text())
        start_byte = context.bit_offset // 8
        end_byte = (context.bit_offset + max(1, context.bit_length) + 7) // 8
        selections = []
        # Highlight only the visible hex column, preserving addresses and ASCII.
        for line in range((len(context.data) + 15) // 16 if context.selected else 0):
            row_start = context.offset + line * 16
            left = max(start_byte, row_start)
            right = min(end_byte, row_start + 16, context.offset + len(context.data))
            if right <= left:
                continue
            block = self.text.document().findBlockByNumber(line)
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(block)
            selection.cursor.setPosition(block.position() + 14 + (left - row_start) * 3)
            selection.cursor.setPosition(block.position() + 14 + (right - row_start) * 3 - 1,
                                         QTextCursor.MoveMode.KeepAnchor)
            selection.format = QTextCharFormat()
            selection.format.setBackground(QColor("#245e83"))
            selection.format.setForeground(QColor("#ffffff"))
            selections.append(selection)
        self.text.setExtraSelections(selections)
