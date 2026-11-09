"""Exact selected Annex-B ranges, streamed and atomically published."""
from dataclasses import dataclass
from pathlib import Path
import os
import tempfile


@dataclass(frozen=True)
class NalRange:
    index: int
    offset: int
    size: int
    prefix_size: int


def export_nals(es, ranges, out_path, *, protected_paths=(), cancel=None):
    if es.format != 'annexb' or es.codec not in ('h264', 'hevc', 'vvc'):
        raise ValueError('仅支持 AVC/HEVC/VVC Annex-B NAL 原样导出')
    def check_cancel():
        if cancel is not None:
            cancel.raise_if_cancelled()
    check_cancel()
    unique = {}
    for i, entry in enumerate(ranges):
        if i % 1024 == 0:
            check_cancel()
        previous = unique.setdefault(entry.index, entry)
        if previous != entry:
            raise ValueError('同一 NAL 序号存在冲突边界')
    selected = sorted(unique.values(), key=lambda n: n.offset)
    if not selected:
        raise ValueError('请先选择至少一个 NAL')
    out_path = Path(out_path)
    for path in (es.data_path, *protected_paths):
        path = Path(path)
        if (out_path.resolve() == path.resolve() or
            (out_path.exists() and path.exists() and os.path.samefile(path, out_path))):
            raise ValueError('导出目标不能覆盖正在使用的源文件或 ES 文件')
    end = 0
    for entry in selected:
        if (entry.offset < end or entry.offset < 0 or entry.size <= entry.prefix_size or
            entry.prefix_size not in (3, 4) or entry.offset + entry.size > es.size_bytes):
            raise ValueError('NAL 边界越界或重叠')
        end = entry.offset + entry.size
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with Path(es.data_path).open('rb') as source:
            before = os.fstat(source.fileno())
            if before.st_size != es.size_bytes:
                raise ValueError('ES 大小已改变，请重新加载')
            with tempfile.NamedTemporaryFile(dir=out_path.parent, prefix='.va-nals-', delete=False) as target:
                temporary = Path(target.name)
                for entry in selected:
                    check_cancel()
                    source.seek(entry.offset)
                    prefix = source.read(entry.prefix_size)
                    if prefix != b'\x00' * (entry.prefix_size - 1) + b'\x01':
                        raise ValueError('NAL 起始码已改变，请重新加载')
                    source.seek(entry.offset)
                    remaining = entry.size
                    while remaining:
                        check_cancel()
                        chunk = source.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise ValueError('ES 已截断，NAL 导出未完成')
                        target.write(chunk)
                        remaining -= len(chunk)
            after = os.fstat(source.fileno())
            current = Path(es.data_path).stat()
            identity = lambda stat: (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            if identity(before) != identity(after) or identity(before) != identity(current):
                raise ValueError('ES 在导出期间发生变化，请重新加载')
        check_cancel()
        temporary.replace(out_path)
        return out_path
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
