"""Three native component grids with synchronized viewports and sample selection."""
import json

from PySide6.QtCore import QPointF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QGridLayout, QHBoxLayout,
    QLabel, QPushButton, QSizePolicy, QTableView, QVBoxLayout, QHeaderView)

from video_analyzer.core.stage_comparison import PAIRS, PAIR_LABELS
from video_analyzer.core.stages import STAGE_LABELS
from video_analyzer.gui.views.picture_view import PictureView
from video_analyzer.gui.views.sample_view import SampleModel


class ComparisonView(PictureView):
    viewport_changed=Signal()

    def __init__(self,parent=None):
        super().__init__(parent)
        self.pin=None
        self.setMinimumSize(80,100)
        # Stable viewport geometry prevents deferred scrollbar appearance from
        # shifting one pane's center after the synchronized transform is applied.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setBackgroundBrush(QColor('#0b121b'))
        self.show_grid=True

    def scrollContentsBy(self,dx,dy):
        super().scrollContentsBy(dx,dy)
        self.viewport_changed.emit()

    def wheelEvent(self,event):
        super().wheelEvent(event)
        self.viewport_changed.emit()

    def drawForeground(self,painter,rect):
        super().drawForeground(painter,rect)
        if self.pin is not None:
            x,y=self.pin
            painter.save()
            painter.setPen(QPen(QColor('#ffcf58'),0))
            painter.drawRect(x,y,1,1)
            painter.drawLine(QPointF(x+.5,y-3),QPointF(x+.5,y+4))
            painter.drawLine(QPointF(x-3,y+.5),QPointF(x+4,y+.5))
            painter.restore()


class StageComparisonDialog(QDialog):
    render_requested=Signal()
    refresh_requested=Signal()
    cancel_requested=Signal()
    point_selected=Signal(int,int)
    region_selected=Signal(object)

    def __init__(self,parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('阶段对照 · 同坐标原始采样')
        self.resize(min(1240,max(760,parent.width()-60)) if parent else 1180,
                    min(760,max(600,parent.height()-60)) if parent else 720)
        self.snapshot=None
        self.position=None
        self.luma_region=None
        self.rendered=False
        self.statistics=None
        self._syncing=False
        self._fit=True
        self._view_shape=None
        self._render_component=None
        self._viewport=None
        self.header=QLabel('阶段对照')
        self.header.setWordWrap(True)
        self.header.setTextFormat(Qt.TextFormat.PlainText)
        self.status=QLabel('正在准备…')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout=QVBoxLayout(self)
        layout.addWidget(self.header)
        layout.addWidget(self.status)
        controls=QHBoxLayout()
        self.mode=QComboBox()
        self.mode.addItem('重建算式','reconstruction')
        self.mode.addItem('相邻阶段变化','difference')
        self.pair=QComboBox()
        for pair,label in zip(PAIRS,PAIR_LABELS):
            self.pair.addItem(label,pair)
        self.component=QComboBox()
        self.component.addItems(['Y','U','V'])
        self.gain=QComboBox()
        for gain in (1,4,16,64):
            self.gain.addItem(f'{gain}×',gain)
        self.gain.setCurrentIndex(1)
        for widget in (self.mode,self.pair,QLabel('分量'),self.component,QLabel('有符号预览'),self.gain):
            controls.addWidget(widget)
        controls.addStretch()
        self.fit_button=QPushButton('同步适应')
        self.fit_button.clicked.connect(self.fit_views)
        actual=QPushButton('1:1')
        actual.clicked.connect(self.actual_size)
        controls.addWidget(self.fit_button)
        controls.addWidget(actual)
        layout.addLayout(controls)
        self.domain_note=QLabel()
        self.domain_note.setWordWrap(True)
        layout.addWidget(self.domain_note)
        grids=QGridLayout()
        grids.setColumnStretch(0,1)
        grids.setColumnStretch(1,1)
        grids.setColumnStretch(2,1)
        self.titles=[]
        self.views=[]
        self.models=[]
        self.tables=[]
        self.values=[]
        for i in range(3):
            title=QLabel()
            title.setWordWrap(True)
            title.setObjectName('comparison_title')
            grids.addWidget(title,0,i)
            view=ComparisonView(self)
            view.setObjectName(f'comparison_view_{i}')
            grids.addWidget(view,1,i)
            value=QLabel('未固定样本')
            value.setWordWrap(True)
            grids.addWidget(value,2,i)
            model=SampleModel(self,radius=2)
            table=QTableView()
            table.setObjectName(f'comparison_samples_{i}')
            table.setModel(model)
            table.setMinimumSize(0,160)
            table.setMaximumHeight(170)
            table.horizontalHeader().setMinimumSectionSize(28)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            table.verticalHeader().setDefaultSectionSize(23)
            table.setToolTip('原始分量坐标与数值；单击样本可同步定位')
            grids.addWidget(table,3,i)
            self.titles.append(title)
            self.views.append(view)
            self.models.append(model)
            self.tables.append(table)
            self.values.append(value)
            view.scale_changed.connect(lambda _,v=view:self._view_changed(v))
            view.viewport_changed.connect(lambda v=view:self._view_changed(v))
            view.block_clicked.connect(self._component_clicked)
            view.region_selected.connect(self._region_changed)
            table.clicked.connect(lambda index,m=model:self._component_clicked(m.origin[0]+index.column(),m.origin[1]+index.row()))
        grids.setRowStretch(1,3)
        grids.setRowStretch(3,1)
        layout.addLayout(grids,1)
        self.formula=QLabel('单击任一画面或采样表固定同一坐标')
        self.formula.setWordWrap(True)
        self.formula.setObjectName('comparison_formula')
        self.formula.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.formula)
        self.delta_summary=QLabel()
        self.delta_summary.setWordWrap(True)
        layout.addWidget(self.delta_summary)
        footer=QHBoxLayout()
        help_text=QLabel('Ctrl+滚轮缩放 · 拖动平移 · Shift 拖动选区 · 三视图与采样表同步')
        help_text.setWordWrap(True)
        help_text.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        footer.addWidget(help_text,1)
        self.copy_button=QPushButton('复制样本报告')
        self.copy_button.clicked.connect(self.copy_report)
        self.copy_button.setEnabled(False)
        self.retry=QPushButton('重新获取')
        self.retry.clicked.connect(self.refresh_requested)
        self.cancel=QPushButton('取消采集')
        self.cancel.clicked.connect(self.cancel_requested)
        clear=QPushButton('清除选区')
        clear.clicked.connect(lambda:self.region_selected.emit(None))
        for button in (clear,self.copy_button,self.retry,self.cancel):
            footer.addWidget(button)
        layout.addLayout(footer)
        self.mode.currentIndexChanged.connect(self._options_changed)
        self.pair.currentIndexChanged.connect(self._options_changed)
        self.component.currentIndexChanged.connect(self._options_changed)
        self.gain.currentIndexChanged.connect(self._options_changed)
        self._update_titles()

    def _update_titles(self):
        reconstruction=self.mode.currentData()=='reconstruction'
        self.pair.setVisible(not reconstruction)
        titles=('预测 P · 编码域','有符号残差 R','重建 clip(P + R) · 逆 LMCS 前') if reconstruction else (
            'A · '+STAGE_LABELS[self.pair.currentData()[0]],'B · '+STAGE_LABELS[self.pair.currentData()[1]],'阶段差分 Δ = B − A')
        for label,text in zip(self.titles,titles):
            label.setText(text)
        if reconstruction:
            note='同一编码域：预测 + 残差经位深裁剪得到重建；亮度尚未逆 LMCS。'
        elif self.pair.currentIndex()==0:
            note='跨逆 LMCS：亮度由编码域转到输出域。Δ 仅显示阶段数值变化，不表示滤波参数或编码残差。'
        else:
            note='Δ = B − A，仅表示同一输出域的阶段变化；滤波原因需原生事件数据。'
        self.domain_note.setText(note+' 有符号预览零值为中灰，增益不改变下方原始采样值。')

    def _options_changed(self,*_):
        self._update_titles()
        self.copy_button.setEnabled(False)
        self.render_requested.emit()

    def clear_data(self,message,*,busy=False):
        self.snapshot=None
        self.clear_render(message)
        self.cancel.setVisible(busy)

    def clear_render(self,message):
        if self.rendered:
            source=self.views[0]
            self._viewport=(source.scale_factor,source.mapToScene(source.viewport().rect().center()))
        self.rendered=False
        self.statistics=None
        self.status.setText(message)
        self.copy_button.setEnabled(False)
        self.formula.setText('单击任一画面或采样表固定同一坐标')
        self.delta_summary.clear()
        self._syncing=True
        for view,model,label in zip(self.views,self.models,self.values):
            view.clear()
            view.pin=None
            model.set_plane(None)
            label.setText('待就绪')
        self._syncing=False

    def set_snapshot(self,snapshot):
        self.snapshot=snapshot
        self.cancel.hide()
        for i in range(self.component.count()):
            self.component.model().item(i).setEnabled(self.component.itemText(i) in snapshot.components)
        if self.component.currentText() not in snapshot.components:
            with QSignalBlocker(self.component):
                self.component.setCurrentText('Y')

    def show_render(self,frames,images,statistics):
        if self.snapshot is None:
            return
        self._syncing=True
        shape=frames[0].planes[0].shape
        reset=shape!=self._view_shape
        self._view_shape=shape
        for view,frame,image in zip(self.views,frames,images):
            view.set_frame(frame,image=image)
            view.sample_component='Y'
            if not reset and not self._fit and self._viewport is not None:
                scale,center=self._viewport
                view.set_scale(scale)
                view.centerOn(center)
        self._syncing=False
        self.rendered=True
        self._render_component=self.component.currentText()
        self.statistics=statistics
        self.status.setText(f'已就绪 · 原始 {self.component.currentText()} 平面 {shape[1]} × {shape[0]} · '
                            f'{self.snapshot.bit_depth} bit · 源自已核对的 VTM 阶段数据')
        self.set_position(self.position)
        self.set_region(self.luma_region)
        if reset or self._fit:
            self.fit_views()
        if statistics:
            self.delta_summary.setText(f"{'选区' if self.luma_region else '整幅分量'} {statistics['rect']} · "
                f"变化 {statistics['changed']:,} / {statistics['count']:,} 样本 · "
                f"Δ min {statistics['minimum']} / max {statistics['maximum']} · "
                f"平均 {statistics['mean']:.4f} · 平均绝对变化 {statistics['mean_absolute']:.4f}")

    def set_position(self,position):
        self.position=position
        if not self.rendered or self.snapshot is None or self._render_component!=self.component.currentText():
            return
        component=self.component.currentText()
        point=self.snapshot.component_point(component,*position) if position is not None else None
        for view,model,table,label in zip(self.views,self.models,self.tables,self.values):
            plane=view._sample_frame.planes[0]
            x,y=point if point is not None else (0,0)
            model.set_plane(plane,x,y)
            table.horizontalHeader().setDefaultSectionSize(max(28,min(54,table.viewport().width()//max(1,model.columnCount()))))
            view.pin=point
            view.viewport().update()
            table.clearSelection()
            if point is not None:
                table.setCurrentIndex(model.index(y-model.origin[1],x-model.origin[0]))
                label.setText(f'{component} ({x}, {y}) = {int(plane[y,x])} · 原始整数')
            else:
                label.setText('单击画面或采样表固定样本')
        self.copy_button.setEnabled(position is not None)
        if position is None:
            self.formula.setText('单击任一画面或采样表固定同一坐标')
            return
        row=self.snapshot.sample(component,*position)
        prefix=f"D{row['decode_order']} / S{row['display_order'] if row['display_order'] is not None else '—'} / POC {row['poc']} · "
        prefix+=f'亮度坐标 {position} → {component} 分量坐标 {point}\n'
        if self.mode.currentData()=='reconstruction':
            values=row['stages']
            self.formula.setText(prefix+f"clip({values['prediction']} + ({values['residual']}), 0, {(1<<row['bit_depth'])-1}) "
                f"= clip({row['total']}) = {row['clipped']}；实际重建 {values['reconstruction']} · "
                f"{'样本一致' if row['matched'] else '样本不一致'} · 裁剪修正 {row['clip_adjustment']:+d}")
        else:
            a,b=self.pair.currentData()
            av,bv=row['stages'][a],row['stages'][b]
            self.formula.setText(prefix+f'Δ = B − A = {bv} − ({av}) = {bv-av:+d} · 阶段差分，原始整数')

    def set_region(self,rect):
        self.luma_region=rect
        if self.snapshot is not None and self.rendered and self._render_component==self.component.currentText():
            component_rect=self.snapshot.component_rect(self.component.currentText(),rect) if rect is not None else None
            for view in self.views:
                view.set_region(component_rect)

    def _component_clicked(self,x,y):
        if self.snapshot is not None and self.rendered:
            self.point_selected.emit(*self.snapshot.luma_point(self.component.currentText(),x,y))

    def _region_changed(self,rect):
        if self.snapshot is not None and self.rendered:
            self.region_selected.emit(self.snapshot.luma_rect(self.component.currentText(),rect))

    def _view_changed(self,source):
        if self._syncing or not self.rendered:
            return
        self._fit=False
        self._syncing=True
        center=source.mapToScene(source.viewport().rect().center())
        for target in self.views:
            if target is not source:
                with QSignalBlocker(target), QSignalBlocker(target.horizontalScrollBar()), QSignalBlocker(target.verticalScrollBar()):
                    target.set_scale(source.scale_factor)
                    target.centerOn(center)
        self._syncing=False

    def fit_views(self):
        if not self.rendered:
            return
        self._syncing=True
        frame=self.views[0]._sample_frame
        scale=min(min(v.viewport().width()/frame.width,v.viewport().height()/frame.height) for v in self.views)*.98
        for view in self.views:
            view.set_scale(scale)
            view.centerOn(frame.width/2,frame.height/2)
        self._syncing=False
        self._fit=True

    def actual_size(self):
        if self.rendered:
            self.views[0].zoom_actual()
            self._view_changed(self.views[0])

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if getattr(self,'_fit',False):
            QTimer.singleShot(0,self.fit_views)

    def copy_report(self):
        if self.snapshot is None or self.position is None or not self.rendered:
            return
        report=self.snapshot.sample(self.component.currentText(),*self.position)
        report.update(mode=self.mode.currentData(),source='vtm_trace',preview_gain=self.gain.currentData(),
            context=self.header.text(),domain=self.domain_note.text(),report_type='native_stage_sample',schema_version='1.0',
            width=self.snapshot.width,height=self.snapshot.height,luma_region=self.luma_region)
        if self.mode.currentData()=='difference':
            a,b=self.pair.currentData()
            report.update(before=a,after=b,stage_difference=report['stages'][b]-report['stages'][a],
                difference_source='derived',statistics=self.statistics)
        QApplication.clipboard().setText(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
