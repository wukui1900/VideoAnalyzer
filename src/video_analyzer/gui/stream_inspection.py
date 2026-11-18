"""Navigation to backend-evidenced reference pictures and AVC buffers."""
from collections import defaultdict
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHeaderView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout
from video_analyzer.gui.workers import Worker
from video_analyzer.models.enums import SourceKind


class StreamInspectionMixin:
    def _build_stream_inspection(self, menu):
        self._reference_origin = None
        self._reference_lookup = None
        self._cpb_dialog = None
        self._dpb_dialog = None
        self.blocks_panel.reference_frames.activated.connect(self._follow_block_reference)
        menu.addAction('返回引用起点', self._return_from_block_reference)
        menu.addAction('参考图像 / DPB…', self._show_reference_inventory)
        menu.addAction('HRD / CPB 缓冲…', self._show_cpb)

    def _reference_target(self, current, poc):
        if poc is None:
            return None
        index = self.session.index
        if self._reference_lookup is None or self._reference_lookup[0] is not index:
            from video_analyzer.syntax.registry import get

            reset_types = get(self.session.es.codec).reference_reset_nal_types
            resets = {nal.index for nal in getattr(index.parse_result, 'nals', ()) if nal.nal_type in reset_types}
            by_poc = defaultdict(list)
            scopes = {}
            start = 0
            for entry in index.entries:
                if resets.intersection(entry.nal_indices):
                    start = entry.decode_order
                scopes[entry.decode_order] = start
                if entry.poc is not None:
                    by_poc[start, entry.poc].append(entry)
            self._reference_lookup = index, by_poc, scopes
        _, by_poc, scopes = self._reference_lookup
        candidates = by_poc.get((scopes.get(current), poc), ())
        if len(candidates) == 1 and candidates[0].decode_order < current:
            return candidates[0].decode_order
        return None

    def _vvc_reference_target(self, current, poc):
        index = self.session.index
        entry = index.entry(current)
        identity = entry.picture_identity if entry else None
        if identity is None or identity.status != 'derived' or poc is None:
            return None
        if getattr(self, '_vvc_ref_index', None) is not index:
            self._vvc_ref_index = index
            self._vvc_ref_frames = defaultdict(list)
            for candidate in index.entries:
                evidence = candidate.picture_identity
                if evidence is not None and evidence.status == 'derived':
                    self._vvc_ref_frames[evidence.layer_id, evidence.domain, evidence.poc].append(candidate.decode_order)
        candidates = self._vvc_ref_frames.get((identity.layer_id, identity.domain, poc), ())
        return candidates[0] if len(candidates) == 1 and candidates[0] < current else None

    def _show_block_references(self, block):
        combo = self.blocks_panel.reference_frames
        combo.clear()
        combo.addItem('跳到选块参考帧…')
        if block is None:
            combo.hide()
            return
        seen = set()
        for mv in block.motion_vectors:
            descriptor = mv.list_idx, mv.ref_idx, mv.ref_poc
            if descriptor in seen:
                continue
            seen.add(descriptor)
            resolver = {SourceKind.LIBDE265: self._reference_target,
                        SourceKind.VTM_TRACE: self._vvc_reference_target}.get(block.source)
            target = resolver(self.state.current_frame, mv.ref_poc) if resolver else None
            title = f'L{mv.list_idx} · 索引 {mv.ref_idx if mv.ref_idx is not None else "—"}'
            if resolver is not None and mv.ref_poc is not None:
                title += f' · POC {mv.ref_poc}'
            combo.addItem(title + (f' → D{target}' if target is not None else ' · 帧身份未确认'), target)
            combo.model().item(combo.count()-1).setEnabled(target is not None)
        combo.setVisible(bool(seen))

    def _follow_block_reference(self, position):
        target = self.blocks_panel.reference_frames.itemData(position)
        if target is not None:
            self._reference_origin = self.session, self.state.current_frame, self._selected_pixel
            self._jump_to_decode(target)

    def _return_from_block_reference(self):
        origin = self._reference_origin
        self._reference_origin = None
        if origin is not None and origin[0] is self.session:
            frame, pixel = origin[1:]
            self._jump_to_decode(frame)
            if pixel is not None:
                self._pending_click = (frame, *pixel, self.state.show_chroma_tree)

    def _show_reference_inventory(self):
        if self.session is None:
            return
        session, frame = self.session, self.state.current_frame
        if self._dpb_dialog is not None:
            self._dpb_dialog.close()
        dialog = self._dpb_dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(f'参考图像 / DPB · D{frame}')
        dialog.resize(730, 360)
        layout = QVBoxLayout(dialog)
        status = QLabel('正在获取该帧的解码器数据…')
        status.setWordWrap(True)
        layout.addWidget(status)
        table = QTableWidget(0, 7)
        table.setHorizontalHeaderLabels(['槽位', 'POC', '引用状态', '待输出', '当前帧', '解码完成', '完整性'])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)
        self._invalidate('dpb')
        def closed(_):
            if self._dpb_dialog is dialog:
                self._dpb_dialog = None
                self._invalidate('dpb')
        dialog.finished.connect(closed)
        dialog.show()

        if session.es.format == 'obu':
            from video_analyzer.adapters.ffmpeg.av1_references import reference_inventory

            table.setColumnCount(3)
            table.setHorizontalHeaderLabels(['解码帧', 'Order hint', '参考槽位 / 类型'])

            def show_slots(rows):
                status.setText('AV1 参考槽位由与源 OBU 核对过的帧头重建。无确认映射的参考类型留空。双击行跳转。')
                table.setRowCount(len(rows))
                for row, (picture, role) in enumerate(rows):
                    for col, value in enumerate((picture.decode_order, picture.order_hint, role)):
                        table.setItem(row, col, QTableWidgetItem('—' if value is None else str(value)))

            table.cellDoubleClicked.connect(lambda row, _: self._jump_to_decode(int(table.item(row, 0).text()))
                                            if self.session is session else None)
            self._submit(Worker(reference_inventory, session, frame), 'dpb', show_slots, failed=status.setText)
            return

        from video_analyzer.syntax.registry import get
        inventory = get(session.es.codec).reference_inventory
        if inventory is not None:
            table.setColumnCount(5)
            table.setHorizontalHeaderLabels(['解码帧', 'POC', '引用状态 / 列表', 'frame_num', '当前帧'])

            def show_inventory(result):
                pictures, lists = result
                rows = [(p, '短期参考' if p.long_term is None else f'长期参考 {p.long_term}') for p in pictures]
                rows.extend((p, f'NAL {nal} · L{lane}[{i}]') for nal, lane, values in lists
                            for i, p in enumerate(values))
                status.setText('AVC 切片语法重建的参考标记与可确认的切片参考列表。待输出队列未纳入。双击行跳转。')
                table.setRowCount(len(rows))
                for row, (picture, role) in enumerate(rows):
                    values = (picture.decode_order, picture.poc, role, picture.frame_num,
                              '是' if picture.decode_order == frame else '否')
                    for col, value in enumerate(values):
                        table.setItem(row, col, QTableWidgetItem('—' if value is None else str(value)))

            table.cellDoubleClicked.connect(lambda row, _: self._jump_to_decode(int(table.item(row, 0).text()))
                                            if self.session is session else None)
            self._submit(Worker(inventory, session.index, frame), 'dpb', show_inventory, failed=status.setText)
            return

        def read(*, cancel=None):
            return session.blocks(frame, cancel=cancel)

        resolver = self._reference_target

        def show(blocks):
            nonlocal resolver
            if not blocks.ok:
                status.setText(blocks.unavailable_reason_zh)
                return
            if blocks.dpb is None:
                status.setText('该帧的完整 DPB 快照不可用。需支持 DPB 导出的解码器及可确认的 POC。')
                return
            backend = 'VTM' if blocks.source is SourceKind.VTM_TRACE else 'libde265'
            if blocks.source is SourceKind.VTM_TRACE:
                resolver = self._vvc_reference_target
            status.setText(f'{backend} 解码完成时的 DPB 快照。解码进度单独标注。')
            table.setRowCount(len(blocks.dpb))
            for row, item in enumerate(blocks.dpb):
                values = (str(item.slot), str(item.poc), item.reference,
                          '是' if item.pending_output else '否', '是' if item.current else '否',
                          '是' if item.decoded else '否', '完整' if item.intact else '不完整')
                for column, value in enumerate(values):
                    table.setItem(row, column, QTableWidgetItem(value))

        def follow(row, _):
            if session is self.session:
                poc = int(table.item(row, 1).text())
                target = resolver(frame, poc)
                if target is not None:
                    self._jump_to_decode(target)
        table.cellDoubleClicked.connect(follow)
        self._submit(Worker(read), 'dpb', show, failed=status.setText)

    def _show_cpb(self):
        if self.session is None:
            return
        from video_analyzer.syntax.registry import get
        syntax = get(self.session.es.codec)
        backend = syntax.cpb_analysis
        source = self.session.index
        if self.session.es.format == 'obu':
            from video_analyzer.adapters.ffmpeg.av1_cpb import analyze_cpb

            backend, source = analyze_cpb, self.session
        elif syntax.native_cpb:
            from video_analyzer.adapters.vtm.cpb import analyze_cpb

            backend, source = analyze_cpb, self.session
        if self._cpb_dialog is not None:
            self._cpb_dialog.close()
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._cpb_dialog = dialog
        dialog.setWindowTitle('HRD / CPB 缓冲')
        dialog.resize(900, 480)
        layout = QVBoxLayout(dialog)
        status = QLabel('正在检查码流缓冲时序…')
        status.setWordWrap(True)
        layout.addWidget(status)
        table = QTableWidget(0, 7)
        table.setHorizontalHeaderLabels(['解码帧', '到达开始 s', '到达完成 s', '移除 s', '移除前 bit', '移除后 bit', '判定'])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)
        session = self.session
        table.cellDoubleClicked.connect(lambda row, _: self._jump_to_decode(int(table.item(row, 0).text()))
                                        if session is self.session else None)
        def closed(_):
            if self._cpb_dialog is dialog:
                self._cpb_dialog = None
                self._invalidate('cpb')
        dialog.finished.connect(closed)
        dialog.show()
        self._invalidate('cpb')
        if backend is None:
            status.setText('当前编码的 HRD 缓冲重建不可用。')
            return
        index = session.index
        if index.is_light:
            from PySide6.QtWidgets import QPushButton

            prepare = QPushButton('建立完整帧映射')
            layout.addWidget(prepare)
            prepare.clicked.connect(self._request_full_analysis)
            status.setText('缓冲重建需要完整索引。映射完成后重新打开本面板。')
            return

        def show(result):
            rate, capacity, rows = result
            mode = 'Annex E 平滑缓冲' if session.es.format == 'obu' else 'NAL HRD'
            status.setText(f'{session.es.codec.upper()} {mode} · {rate:,} bit/s · CPB {capacity:,} bit · {len(rows):,} 帧。'
                           + (' 表格显示前 5,000 帧。' if len(rows) > 5000 else ' 双击行跳转。'))
            import pyqtgraph as pg

            plot = pg.PlotWidget(background='#171c23')
            plot.setLabel('left', 'CPB 占用', units='bit')
            plot.setLabel('bottom', '解码时间', units='s')
            plot.addLegend()
            visible_rows = rows[:5000]
            times = [0.0]
            levels = [0.0]
            # Arrival starts and ends are required to show VBR idle intervals.
            edges = ((t, change) for _, start, end, *_ in rows for t, change in ((start, 1), (end, -1)))
            next_edge = next(edges, None)
            arriving = 0
            for _, _, _, removal, before, after, *_ in visible_rows:
                while next_edge is not None and next_edge[0] <= removal:
                    edge, change = next_edge
                    times.append(edge)
                    levels.append(levels[-1] + (edge-times[-2])*rate*arriving)
                    arriving += change
                    next_edge = next(edges, None)
                times.extend((removal, removal))
                levels.extend((before, after))
            plot.plot(times, levels, pen='#6ed9e9', name='占用')
            plot.addItem(pg.InfiniteLine(pos=capacity, angle=0, pen='#f2c277', label='CPB 容量'))
            events = pg.ScatterPlotItem(x=[r[3] for r in visible_rows], y=[r[4] for r in visible_rows],
                data=[r[0] for r in visible_rows], size=6, pen=None, brush='#ebbe63')
            events.sigClicked.connect(lambda _, points, *_args: self._jump_to_decode(points[0].data())
                                      if points and self.session is session else None)
            plot.addItem(events)
            layout.insertWidget(1, plot)
            table.setRowCount(len(visible_rows))
            for i, (frame, start, end, removal, before, after, underflow, overflow) in enumerate(visible_rows):
                values = (str(frame), f'{start:.6f}', f'{end:.6f}', f'{removal:.6f}', f'{before:.0f}',
                          f'{after:.0f}', '、'.join(label for label, bad in (('下溢', underflow), ('上溢', overflow)) if bad) or '正常')
                for column, value in enumerate(values):
                    table.setItem(i, column, QTableWidgetItem(value))

        self._submit(Worker(backend, source), 'cpb', show, failed=lambda reason: status.setText(f'缓冲重建不可用 · {reason}'))
