"""只显示有界、真实的 ES 字节；选择比特范围映射到所覆盖的十六进制字节。"""
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QFontDatabase, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget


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
        self.encoding = QComboBox()
        self.encoding.addItems(['HEX', 'BIN'])
        self.encoding.currentIndexChanged.connect(self._render_context)
        self.copy_bits = QPushButton('复制位')
        self.copy_bits.clicked.connect(self._copy_bits)
        self.copy_bits.setEnabled(False)
        controls.addWidget(self.encoding)
        controls.addWidget(self.copy_bits)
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
        self.copy_bits.setEnabled(False)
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
        self._render_context()

    def _relative_ranges(self):
        context = self._context
        spans = context.bit_spans or ((context.bit_offset, context.bit_length),)
        origin = context.offset * 8
        return [(start-origin, start-origin+length) for start, length in spans]

    def _copy_bits(self):
        if self.copy_bits.isEnabled() and self._context is not None:
            bits = ''.join(f'{byte:08b}' for byte in self._context.data)
            QApplication.clipboard().setText(''.join(bits[start:end] for start, end in self._relative_ranges()))

    def _render_context(self):
        context = self._context
        if context is None:
            return
        binary = self.encoding.currentIndex() == 1
        selected = self._relative_ranges()
        bit_count = len(context.data) * 8
        self.copy_bits.setEnabled(context.selected and all(0 <= lo < hi <= bit_count for lo, hi in selected))
        self.text.setPlainText(context.text() if not binary else '\n'.join(
            f'{context.offset+i:012X}  ' + ' '.join(f'{b:08b}' for b in context.data[i:i+8])
            for i in range(0, len(context.data), 8)))
        selections = []
        columns = 8 if binary else 16
        if context.selected:
            for bit_start, bit_end in selected:
                first = max(0, bit_start // (columns * 8))
                last = min(self.text.document().blockCount(), (bit_end+columns*8-1)//(columns*8))
                for row in range(first, last):
                    block = self.text.document().findBlockByNumber(row)
                    base = row * columns * 8
                    if binary:
                        segments = [(max(bit_start, i), min(bit_end, i+8, bit_count), i)
                                    for i in range(base, base+columns*8, 8)]
                        ranges = [(14 + ((i-base)//8)*9 + lo-i, 14 + ((i-base)//8)*9 + hi-i)
                                  for lo, hi, i in segments if lo < hi]
                    else:
                        lo = max(0, bit_start//8 - row*columns)
                        hi = min(columns, (bit_end+7)//8-row*columns, len(context.data)-row*columns)
                        ranges = [(14+lo*3, 14+hi*3-1)] if lo < hi else []
                    for left, right in ranges:
                        selection = QTextEdit.ExtraSelection()
                        selection.cursor = QTextCursor(block)
                        selection.cursor.setPosition(block.position() + left)
                        selection.cursor.setPosition(block.position() + right, QTextCursor.MoveMode.KeepAnchor)
                        selection.format = QTextCharFormat()
                        selection.format.setBackground(QColor("#245e83"))
                        selection.format.setForeground(QColor("#ffffff"))
                        selections.append(selection)
        self.text.setExtraSelections(selections)
