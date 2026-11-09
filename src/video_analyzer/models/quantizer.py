"""Immutable, serializable quantizer display settings (no Qt dependency)."""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class QuantizerStyle:
    preset: str = 'sequential'
    locked: bool = False
    minimum: int = 0
    maximum: int = 51
    low_color: tuple[int, int, int] = (24, 24, 24)
    high_color: tuple[int, int, int] = (255, 255, 255)

    def __post_init__(self):
        if (self.preset not in ('heat', 'sequential', 'custom') or
            type(self.locked) is not bool or
            type(self.minimum) is not int or type(self.maximum) is not int or
            not -128 <= self.minimum < self.maximum <= 255):
            raise ValueError('量化色标或范围无效（下限必须小于上限）')
        for key in ('low_color', 'high_color'):
            value = getattr(self, key)
            if (not isinstance(value, (list, tuple)) or len(value) != 3 or
                any(type(v) is not int or not 0 <= v <= 255 for v in value)):
                raise ValueError('色标颜色无效')
            object.__setattr__(self, key, tuple(value))

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or set(value) - set(cls.__dataclass_fields__):
            raise ValueError('量化色标配置无效')
        try:
            return cls(**value)
        except TypeError as exc:
            raise ValueError('量化色标配置无效') from exc

    def to_dict(self):
        return asdict(self)

    def color_options(self):
        return dict(ramp_name=self.preset, low_color=self.low_color,
                    high_color=self.high_color)
