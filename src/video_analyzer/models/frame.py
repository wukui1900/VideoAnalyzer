"""帧索引与解码结果。

``FrameIndexEntry`` 由索引阶段产出（只扫 NAL + 解析 slice header，不解码），
``DecodedFrame`` 由像素层按需产出。二者分离是章程 II 与 VI 的落点。
"""

from __future__ import annotations

import numpy as np
from typing import Literal
from dataclasses import dataclass
from fractions import Fraction
from pydantic import BaseModel, ConfigDict, Field, model_validator

from video_analyzer.models.enums import AvailabilityState, FrameType, SourceKind


@dataclass(frozen=True, slots=True)
class LegacyTimestampClaim:
    pts: int | None = None
    dts: int | None = None


class FrameTimestampAssociation(BaseModel):
    """Audit reference for the bounded full-index coded-picture timing contracts."""

    model_config = {'frozen': True}

    schema_version: Literal['1.0', '1.1'] = '1.1'
    verification_contract: Literal['h264-full-progressive-v1', 'hevc-full-single-layer-progressive-v1'] = 'h264-full-progressive-v1'
    subject: Literal['primary_coded_picture'] = 'primary_coded_picture'
    provider: Literal['pyav'] = 'pyav'
    stream_index: int = Field(ge=0)
    packet_ordinal: int = Field(ge=0)
    time_base: str
    es_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    es_size_bytes: int = Field(gt=0)
    packet_es_offset: int = Field(ge=0)
    packet_es_size_bytes: int = Field(gt=0)
    au_index: int = Field(ge=0)
    nal_indices: tuple[int, ...] = Field(min_length=1)
    sps_ref: tuple[int, int]
    pps_ref: tuple[int, int]
    vps_ref: tuple[int, int] | None = None

    @model_validator(mode='after')
    def validate_binding(self):
        if self.verification_contract == 'hevc-full-single-layer-progressive-v1':
            if self.schema_version != '1.1' or self.vps_ref is None:
                raise ValueError('HEVC 时间关联需要新版 VPS 引用')
        elif self.vps_ref is not None:
            raise ValueError('H.264 时间关联不能包含 VPS 引用')
        try:
            clock = Fraction(self.time_base)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError('关联时间基无效') from exc
        if clock <= 0:
            raise ValueError('关联时间基必须为正数')
        if self.packet_es_offset + self.packet_es_size_bytes > self.es_size_bytes:
            raise ValueError('关联包范围超出 ES')
        if any(n < 0 for n in self.nal_indices) or len(set(self.nal_indices)) != len(self.nal_indices):
            raise ValueError('关联 slice 序号必须非负且不重复')
        return self


class VvcPictureIdentity(BaseModel):
    """Bounded syntax-derived identity, independently checked against native data."""

    model_config = {'frozen': True}
    schema_version: Literal['1.0'] = '1.0'
    contract: Literal['vvc-single-layer-embedded-ph-v1'] = 'vvc-single-layer-embedded-ph-v1'
    status: Literal['derived', 'unknown']
    reason_zh: str
    poc: int | None = None
    poc_lsb: int | None = None
    max_poc_lsb: int | None = None
    layer_id: int | None = None
    temporal_id: int | None = None
    access_point: Literal['idr', 'cra', 'gdr', 'none', 'unknown'] = 'unknown'
    domain: int | None = None
    decode_order: int = Field(ge=0)
    nal_index: int | None = None

    @model_validator(mode='after')
    def validate_identity(self):
        if self.status == 'unknown' and self.poc is not None:
            raise ValueError('未知图像身份不能发布完整 POC')
        if self.status == 'derived' and any(value is None for value in
                (self.poc, self.poc_lsb, self.max_poc_lsb, self.layer_id, self.temporal_id, self.domain, self.nal_index)):
            raise ValueError('推导身份缺少原始字段或作用域')
        return self


class FrameIndexEntry(BaseModel):
    """一帧（访问单元）的索引项。索引完成后不可变。"""

    model_config = {"frozen": True}

    decode_order: int = Field(ge=0)
    display_order: int | None = Field(
        default=None, description="全流索引完成后才能填（依赖 POC 排序）"
    )
    poc: int | None = None
    frame_type: FrameType = FrameType.UNKNOWN
    is_idr: bool = False
    is_reference: bool | None = None

    byte_offset: int = Field(ge=0, description="该 AU 在 ES 中的起始字节偏移")
    size_bytes: int = Field(ge=0)
    nal_indices: tuple[int, ...] = ()

    slice_count: int = Field(default=1, ge=0)
    slice_qp: float | None = Field(
        default=None, description="多 slice 时为均值；不可得为 None"
    )

    pts: int | None = None
    dts: int | None = None
    timestamp_status: Literal['unverified', 'unavailable', 'verified'] = 'unverified'
    timestamp_reason_zh: str = '尚未核对帧与原始时间记录的关联'
    legacy_timestamp_claim: LegacyTimestampClaim | None = None
    timestamp_association: FrameTimestampAssociation | None = None
    picture_identity: VvcPictureIdentity | None = None

    @model_validator(mode='before')
    @classmethod
    def retain_unverified_claim(cls, value):
        if isinstance(value, dict) and value.get('timestamp_status') != 'verified' and (
                value.get('pts') is not None or value.get('dts') is not None):
            value = dict(value)
            value['legacy_timestamp_claim'] = dict(pts=value.get('pts'), dts=value.get('dts'))
            value.update(pts=None, dts=None, timestamp_status='unverified',
                timestamp_reason_zh='旧帧时间声明未验证，原值仅保留供审计')
        return value

    sps_ref: tuple[int, int] | None = Field(
        default=None, description="(ps_id, version) —— 不是仅 ps_id"
    )
    pps_ref: tuple[int, int] | None = None

    @model_validator(mode='after')
    def validate_timestamp_association(self):
        association = self.timestamp_association
        if association is not None:
            if (self.timestamp_status == 'unverified' or association.nal_indices != self.nal_indices or
                    association.sps_ref != self.sps_ref or association.pps_ref != self.pps_ref):
                raise ValueError('时间关联与索引图像/参数集引用不一致')
            if self.timestamp_status == 'verified' and self.pts is None and self.dts is None:
                raise ValueError('无时间数值时不能声明已验证时间')
        identity = self.picture_identity
        if identity is not None:
            if identity.decode_order != self.decode_order or identity.poc != self.poc:
                raise ValueError('VVC 图像身份与帧索引不一致')
            if identity.status == 'derived' and self.nal_indices != (identity.nal_index,):
                raise ValueError('VVC 图像身份与 VCL 引用不一致')
        return self

    @property
    def is_intra(self) -> bool:
        return self.frame_type is FrameType.I

    def label_zh(self) -> str:
        kind = ' IDR' if self.is_idr else ''
        if self.picture_identity is not None and self.picture_identity.access_point in ('cra','gdr'):
            kind = ' ' + self.picture_identity.access_point.upper()
        return f"{self.frame_type.value}{kind}"


class DecodedFrame(BaseModel):
    """一帧解码结果。

    解码失败时 ``availability`` 非 available 且 ``planes`` 为空 ——
    **不返回黑帧冒充成功**（章程 I.1、FR-025）。
    """

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    decode_order: int = Field(ge=0)
    availability: AvailabilityState = AvailabilityState.UNAVAILABLE_NOT_LOADED
    width: int = 0
    height: int = 0
    bit_depth: int = 8
    pixel_format: str = ""
    sample_domain: str = "reconstruction"
    planes: tuple[np.ndarray, ...] = ()
    error_zh: str = ""
    source: SourceKind = SourceKind.FFMPEG_DECODE

    @classmethod
    def failed(
        cls,
        decode_order: int,
        error_zh: str,
        *,
        state: AvailabilityState = AvailabilityState.UNAVAILABLE_DECODE_FAILED,
    ) -> "DecodedFrame":
        return cls(decode_order=decode_order, availability=state, error_zh=error_zh)

    @property
    def ok(self) -> bool:
        return self.availability.ok and bool(self.planes)

    def pixel_yuv(self, x: int, y: int) -> tuple[int, int, int] | None:
        """取指定亮度坐标的 Y/U/V 值（FR-024）。越界或不可用返回 None。"""
        if not self.ok:
            return None
        if not (0 <= x < self.width and 0 <= y < self.height):
            return None
        luma = self.planes[0]
        yv = int(luma[y, x])
        if len(self.planes) < 3:
            return (yv, 0, 0) if self.pixel_format.startswith("gray") else (yv, 0, 0)
        # 色度按平面自身尺寸缩放，兼容 420/422/444
        u_plane, v_plane = self.planes[1], self.planes[2]
        cy = min(y * u_plane.shape[0] // self.height, u_plane.shape[0] - 1)
        cx = min(x * u_plane.shape[1] // self.width, u_plane.shape[1] - 1)
        return (yv, int(u_plane[cy, cx]), int(v_plane[cy, cx]))
