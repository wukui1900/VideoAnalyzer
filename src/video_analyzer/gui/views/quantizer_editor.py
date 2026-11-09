"""Editor for the shared immutable QP/QIndex colour configuration."""
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog,
    QDialogButtonBox, QFormLayout, QLabel, QPushButton, QSpinBox)
from video_analyzer.models.quantizer import QuantizerStyle


def edit_quantizer_style(parent, style, current_range=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle('QP / QIndex 色标与范围')
    form = QFormLayout(dialog)
    preset = QComboBox()
    for key, title in [('sequential', '顺序亮度（低暗→高亮）'), ('heat', '蓝→绿→红'), ('custom', '自定义两端渐变')]:
        preset.addItem(title, key)
    preset.setCurrentIndex(preset.findData(style.preset))
    form.addRow('配色', preset)
    colors = [style.low_color, style.high_color]
    for index, label in enumerate(('低值颜色', '高值颜色')):
        button = QPushButton(QColor(*colors[index]).name())
        def choose(checked=False, index=index, button=button):
            color = QColorDialog.getColor(QColor(*colors[index]), dialog)
            if color.isValid():
                colors[index] = color.getRgb()[:3]
                button.setText(color.name())
                preset.setCurrentIndex(preset.findData('custom'))
        button.clicked.connect(choose)
        form.addRow(label, button)
    lock = QCheckBox('跨帧使用固定范围（超范围颜色饱和，原值不变）')
    lock.setChecked(style.locked)
    form.addRow(lock)
    minimum, maximum = (style.minimum, style.maximum) if style.locked or current_range is None else current_range
    low, high = QSpinBox(), QSpinBox()
    for widget, value in ((low, minimum), (high, maximum)):
        widget.setRange(-128, 255)
        widget.setValue(value)
        widget.setEnabled(lock.isChecked())
        lock.toggled.connect(widget.setEnabled)
    form.addRow('下限', low)
    form.addRow('上限', high)
    note = QLabel('取消固定范围后恢复按编码及当前帧有效值自动确定。AV1 使用 QIndex。')
    note.setWordWrap(True)
    form.addRow(note)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    def validate():
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(low.value() < high.value())
    low.valueChanged.connect(validate)
    high.valueChanged.connect(validate)
    validate()
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return QuantizerStyle(preset.currentData(), lock.isChecked(), low.value(), high.value(), *colors)
    return None
