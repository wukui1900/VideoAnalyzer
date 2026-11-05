"""Validated frame ordering shared by playback, seeking and navigation widgets."""
from dataclasses import dataclass


@dataclass(frozen=True)
class FrameNavigation:
    decode_to_display: tuple[int | None, ...]
    display_to_decode: tuple[int, ...]

    @classmethod
    def from_entries(cls, entries):
        entries = tuple(entries)
        values = tuple(e.display_order for e in entries)
        valid = bool(entries) and all(type(v) is int for v in values)
        valid = valid and sorted(values) == list(range(len(entries)))
        valid = valid and all(e.decode_order == i for i, e in enumerate(entries))
        ordered = tuple(e.decode_order for e in sorted(entries, key=lambda e: e.display_order)) if valid else ()
        return cls(values, ordered)

    @property
    def display_ready(self):
        return bool(self.display_to_decode)

    def position(self, decode_order):
        if not self.display_ready or not 0 <= decode_order < len(self.decode_to_display):
            raise ValueError('显示顺序映射不完整，无法按显示序导航')
        return self.decode_to_display[decode_order]

    def decode_at(self, position):
        if not self.display_ready:
            raise ValueError('显示顺序映射不完整，无法按显示序导航')
        if not 0 <= position < len(self.display_to_decode):
            return None
        return self.display_to_decode[position]
