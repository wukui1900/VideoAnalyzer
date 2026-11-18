"""CPB event accounting shared by codecs with a constant channel rate."""

def timing_payloads(nals, nal_type):
    messages = {}
    for nal in nals:
        if nal.nal_type != nal_type or nal.syntax_root is None:
            continue
        for node in nal.syntax_root.walk():
            if not node.name.startswith('sei_message['):
                continue
            kind = node.get_int('payload_type')
            data = next((child.value for child in node.children if child.name == 'sei_payload_data'), None)
            if kind in (0, 1):
                if not isinstance(data, bytes) or kind in messages:
                    raise ValueError('SEI 缺失或同一 AU 内存在重复缓冲时序消息')
                messages[kind] = data
    return messages


def occupancy_rows(timing, rate, capacity, *, cancel):
    removed = arrived = 0
    cursor = 0
    rows = []
    for number, start, end, removal, size in timing:
        cancel.raise_if_cancelled()
        while cursor < len(timing) and timing[cursor][2] <= removal:
            arrived += timing[cursor][4]
            cursor += 1
        partial = max(0, removal - timing[cursor][1]) * rate if cursor < len(timing) else 0
        fullness = arrived + partial - removed
        rows.append((number, float(start), float(end), float(removal), float(fullness),
                     float(fullness-size), end > removal, fullness > capacity))
        removed += size
    return rows
