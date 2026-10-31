"""Codec parameter sets adapted to a common, validated pixel format."""
from dataclasses import dataclass


@dataclass(frozen=True)
class VideoFormatDescriptor:
    width: int
    height: int
    bit_depth: int
    chroma_format: int

    @classmethod
    def from_parameter_set(cls, codec: str, sps) -> 'VideoFormatDescriptor':
        chroma_key, depth_key = {
            'h264': ('chroma_format_idc', 'bit_depth_luma'),
            'hevc': ('chroma_format_idc', 'bit_depth_luma'),
            'av1': ('chroma_format_idc', 'bit_depth_luma'),
            'vvc': ('sps_chroma_format_idc', 'bit_depth'),
        }[codec]
        result = cls(sps.width, sps.height, getattr(sps, depth_key), getattr(sps, chroma_key))
        # Validate here, not only when the consumer asks for pixel_format.
        result.pixel_format
        return result

    @property
    def pixel_format(self) -> str:
        if self.chroma_format not in (0, 1, 2, 3):
            raise ValueError(f'Unsupported chroma format: {self.chroma_format}')
        if self.bit_depth not in (8, 9, 10, 12, 14, 16):
            raise ValueError(f'Unsupported bit depth: {self.bit_depth}')
        base = ('gray', 'yuv420p', 'yuv422p', 'yuv444p')[self.chroma_format]
        return base if self.bit_depth == 8 else f'{base}{self.bit_depth}le'
