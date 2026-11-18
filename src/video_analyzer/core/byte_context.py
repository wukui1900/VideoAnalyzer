"""有界的原始字节上下文，直接读取文件，不解码、不全量载入。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ByteContext:
    offset: int
    data: bytes
    bit_offset: int
    bit_length: int
    file_size: int = 0
    selected: bool = True
    bit_spans: tuple[tuple[int, int], ...] = ()

    def as_dict(self):
        return dict(offset=self.offset, hex=self.data.hex(" "),
                    bit_offset=self.bit_offset, bit_length=self.bit_length,
                    source="file-bytes")

    def text(self):
        lines = []
        for start in range(0, len(self.data), 16):
            row = self.data[start:start + 16]
            ascii_text = "".join(chr(b) if 32 <= b < 127 else "." for b in row)
            lines.append(f"{self.offset + start:012X}  {row.hex(' ').upper():47}  {ascii_text}")
        return "\n".join(lines)


def read_byte_context(path: Path, bit_offset: int, bit_length: int = 0,
                      *, max_bytes: int = 256, bit_spans=()) -> ByteContext:
    """返回包含所选比特起点的上下文；不声称窗口覆盖超长字段的全部数据。"""
    if bit_offset < 0 or bit_length < 0:
        raise ValueError("比特偏移和长度不能为负数")
    if not 16 <= max_bytes <= 4096:
        raise ValueError("字节窗口必须为 16–4096 字节")
    byte = bit_offset // 8
    prefix_rows = min(2, (max_bytes - 16) // 16)
    start = max(0, (byte // 16 - prefix_rows) * 16)
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        if byte >= size:
            raise ValueError("比特偏移超出文件范围")
        stream.seek(start)
        data = stream.read(max_bytes)
    return ByteContext(start, data, bit_offset, bit_length, size, bit_spans=bit_spans)


def read_byte_window(path: Path, offset: int, *, max_bytes: int = 256) -> ByteContext:
    """Browse an exact byte window; no implicit prefix and no whole-file allocation."""
    if type(offset) is not int or not 0 <= offset < 2**63:
        raise ValueError('字节偏移无效')
    if not 16 <= max_bytes <= 4096:
        raise ValueError('字节窗口必须为 16–4096 字节')
    with path.open('rb') as stream:
        stream.seek(0, 2)
        size = stream.tell()
        if offset >= size:
            raise ValueError('字节偏移超出文件范围')
        stream.seek(offset)
        return ByteContext(offset, stream.read(max_bytes), offset * 8, 0, size, False)
