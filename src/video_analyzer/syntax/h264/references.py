"""AVC progressive reference picture marking and default slice lists (8.2.4–5)."""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ReferencePicture:
    decode_order: int
    poc: int | None
    frame_num: int
    long_term: int | None = None


def _operations(root):
    if root is None or not root.get_int('adaptive_ref_pic_marking_mode_flag'):
        return ()
    operations = []
    for node in root.children:
        if node.name == 'memory_management_control_operation':
            if node.value == 0:
                return operations
            operations.append((node.value, {}))
        elif operations:
            operations[-1][1][node.name] = node.value
    raise ValueError('AVC 自适应参考标记缺少结束操作')


def _reorder(root, lane, default, short_by_num, long_by_num, frame_num, max_frame_num):
    node = root.find(f'ref_pic_list_modification_l{lane}')
    if node is None:
        return default
    result = list(default)
    predictor = frame_num
    insert_at = 0
    fields = iter(node.children)
    for field in fields:
        op = field.value
        if field.name != 'modification_of_pic_nums_idc':
            raise ValueError('AVC 参考列表修改语法不完整')
        if op == 3:
            return result
        param = next(fields, None)
        if op in (0, 1) and param is not None and param.name == 'abs_diff_pic_num_minus1':
            delta = param.value + 1
            predictor = (predictor + (-delta if op == 0 else delta)) % max_frame_num
            number = predictor - max_frame_num if predictor > frame_num else predictor
            picture = short_by_num.get(number)
        elif op == 2 and param is not None and param.name == 'long_term_pic_num':
            picture = long_by_num.get(param.value)
        else:
            raise ValueError('AVC 参考列表修改命令不受支持')
        if picture is None:
            raise ValueError('AVC 列表修改指向未确认的参考图像')
        result[insert_at:] = [picture, *(p for p in result[insert_at:] if p != picture)]
        insert_at += 1
    raise ValueError('AVC 参考列表修改缺少结束标记')


def reference_inventory(index, target, *, cancel):
    """Return reference-marked pictures after target, and known input lists."""
    parsed = index.parse_result
    if parsed is None or index.is_light:
        raise ValueError('AVC 参考图像需要完整切片索引')
    reset = next((n for n in range(target, -1, -1) if index.entries[n].is_idr), None)
    if reset is None:
        raise ValueError('当前帧之前没有可确认的 IDR 起点')
    headers = {s.nal_index: s for s in parsed.slices}
    nals = {n.index: n for n in parsed.nals}
    state = []
    active_sps = None
    last_reference_num = None
    long_limit = -1
    input_lists = ()
    for n in range(reset, target + 1):
        cancel.raise_if_cancelled()
        entry = index.entries[n]
        slices = [headers.get(i) for i in entry.nal_indices]
        if not slices or any(s is None for s in slices):
            raise ValueError('AVC 图像的切片关联不完整')
        header = slices[0].header
        first = nals[slices[0].nal_index]
        is_ref = first.nal_ref_idc != 0
        sps = parsed.store.sps_versions.get(entry.sps_ref)
        if sps is None or not sps.frame_mbs_only_flag or sps.separate_colour_plane_flag:
            raise ValueError('AVC 参考重建目前支持逐行、共用颜色平面的图像')
        if active_sps is not None and entry.sps_ref != active_sps:
            raise ValueError('IDR 域内切换 SPS，参考状态不可确认')
        active_sps = entry.sps_ref
        marking = header.root.find('dec_ref_pic_marking')
        identity = (header.frame_num, header.field_pic_flag, bool(first.nal_ref_idc), marking)
        for s in slices[1:]:
            h = s.header
            m = h.root.find('dec_ref_pic_marking')
            # Syntax offsets differ among slices. Compare only names and values.
            fields = lambda node: [(x.name, x.value) for x in node.walk()] if node is not None else []
            if ((h.frame_num, h.field_pic_flag, bool(nals[s.nal_index].nal_ref_idc)) != identity[:3]
                    or fields(m) != fields(marking)):
                raise ValueError('同一 AVC 图像的切片参考标记不一致')

        if not 4 <= sps.log2_max_frame_num <= 16 or not 0 <= sps.max_num_ref_frames <= 16:
            raise ValueError('AVC SPS 参考缓冲参数越界')
        max_frame_num = 1 << sps.log2_max_frame_num
        frame_num = header.frame_num
        if is_ref and last_reference_num is not None and frame_num != (last_reference_num+1) % max_frame_num:
            raise ValueError('参考 frame_num 跳变，可能存在缺失或非现存图像')
        if entry.is_idr:
            state.clear()
            if not is_ref or marking is None:
                raise ValueError('IDR 参考标记缺失')
            long_limit = 0 if marking.get_int('long_term_reference_flag') else -1
            state.append(ReferencePicture(n, entry.poc, frame_num, 0 if long_limit == 0 else None))
            last_reference_num = frame_num
            continue

        def pic_num(picture):
            return picture.frame_num - (max_frame_num if picture.frame_num > frame_num else 0)

        short = [p for p in state if p.long_term is None]
        long = sorted((p for p in state if p.long_term is not None), key=lambda p: p.long_term)
        if n == target:
            lists = []
            for s in slices:
                h = s.header
                base = h.slice_type_raw % 5
                if base in (0, 3):
                    defaults = (sorted(short, key=pic_num, reverse=True) + long,)
                elif base == 1 and entry.poc is not None and all(p.poc is not None and p.poc != entry.poc for p in short):
                    before = sorted((p for p in short if p.poc < entry.poc), key=lambda p: p.poc, reverse=True)
                    after = sorted((p for p in short if p.poc > entry.poc), key=lambda p: p.poc)
                    l0, l1 = before + after + long, after + before + long
                    if len(l1) > 1 and l0 == l1:
                        l1[:2] = reversed(l1[:2])
                    defaults = l0, l1
                else:
                    continue
                for lane, default in enumerate(defaults):
                    count = (h.num_ref_idx_l0_active, h.num_ref_idx_l1_active)[lane]
                    try:
                        resolved = _reorder(h.root, lane, default, {pic_num(p): p for p in short},
                                            {p.long_term: p for p in long}, frame_num, max_frame_num)
                    except ValueError:
                        continue
                    if len(resolved) >= count:
                        lists.append((s.nal_index, lane, tuple(resolved[:count])))
            input_lists = tuple(lists)
        if not is_ref:
            continue
        if marking is None:
            raise ValueError('AVC 参考帧缺少标记语法')
        current = ReferencePicture(n, entry.poc, frame_num)
        if marking.get_int('adaptive_ref_pic_marking_mode_flag'):
            for op, args in _operations(marking):
                if op in (1, 3):
                    wanted = frame_num - args['difference_of_pic_nums_minus1'] - 1
                    match = next((p for p in state if p.long_term is None and pic_num(p) == wanted), None)
                    if match is None:
                        raise ValueError('AVC MMCO 指向未确认的短期参考')
                    state.remove(match)
                    if op == 3:
                        slot = args['long_term_frame_idx']
                        if not 0 <= slot <= long_limit:
                            raise ValueError('AVC MMCO 长期参考索引越界')
                        state = [p for p in state if p.long_term != slot]
                        state.append(replace(match, long_term=slot))
                elif op == 2:
                    slot = args['long_term_pic_num']
                    if not any(p.long_term == slot for p in state):
                        raise ValueError('AVC MMCO 指向未确认的长期参考')
                    state = [p for p in state if p.long_term != slot]
                elif op == 4:
                    long_limit = args['max_long_term_frame_idx_plus1'] - 1
                    state = [p for p in state if p.long_term is None or p.long_term <= long_limit]
                elif op == 5:
                    state.clear()
                    long_limit = -1
                    current = replace(current, frame_num=0)
                elif op == 6:
                    slot = args['long_term_frame_idx']
                    if not 0 <= slot <= long_limit:
                        raise ValueError('AVC MMCO 长期参考索引越界')
                    state = [p for p in state if p.long_term != slot]
                    current = replace(current, long_term=slot)
                else:
                    raise ValueError(f'AVC MMCO 操作 {op} 不支持')
        elif len(state) == max(1, sps.max_num_ref_frames):
            if not short:
                raise ValueError('AVC 滑动窗口缺少可移除的短期参考')
            state.remove(min(short, key=pic_num))
        state.append(current)
        if len(state) > max(1, sps.max_num_ref_frames):
            raise ValueError('AVC 参考标记超出 SPS 容量')
        last_reference_num = current.frame_num

    return tuple(state), input_lists
