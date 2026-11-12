"""容器与基本流模型。

``ElementaryStream`` 是跨标准的统一契约（章程 III）：后续标准只扩展
``codec`` / ``format`` 的取值，消费它的 ``syntax/`` 与 ``adapters/``
签名不变。
"""

from __future__ import annotations

from fractions import Fraction
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from video_analyzer.models.enums import AvailabilityState, ContainerKind, SourceKind
from video_analyzer.models.issues import AnalysisIssue


class TrackInfo(BaseModel):
    """容器中的一条轨道。"""

    model_config = {"frozen": True}

    index: int = Field(ge=0)
    track_id: int | None = Field(default=None, description="TS 场景为 PID")
    codec: str
    codec_type: str = "video"
    width: int | None = None
    height: int | None = None
    frame_rate: Fraction | None = None
    time_base: Fraction | None = None
    profile: str | None = None
    level: str | None = None
    pixel_format: str | None = None
    bit_depth: int | None = None
    nb_frames: int | None = Field(default=None, description="容器未记录时为 None")
    is_supported: bool = False

    @property
    def resolution_zh(self) -> str:
        if self.width is None or self.height is None:
            return "未知"
        return f"{self.width}x{self.height}"

    @property
    def frame_rate_str(self) -> str:
        return str(self.frame_rate) if self.frame_rate else "-"


class MediaSource(BaseModel):
    """用户打开的输入文件。"""

    model_config = {"frozen": True}

    path: Path
    container: ContainerKind
    size_bytes: int = Field(ge=0)
    duration_sec: float | None = Field(default=None, description="裸流为 None，不伪造")
    tracks: tuple[TrackInfo, ...] = ()
    source: SourceKind = SourceKind.FFMPEG_PROBE
    issues: tuple[AnalysisIssue, ...] = ()

    @property
    def video_tracks(self) -> list[TrackInfo]:
        return [t for t in self.tracks if t.codec_type == "video"]

    def default_video_track(self) -> TrackInfo | None:
        """首个受支持的视频轨；无则返回首个视频轨；再无则 None。"""
        vids = self.video_tracks
        for t in vids:
            if t.is_supported:
                return t
        return vids[0] if vids else None


@dataclass(frozen=True, slots=True)
class PacketTimestamp:
    """One selected-stream demux record, not an asserted decoded picture."""
    ordinal: int
    pts: int | None = None
    dts: int | None = None
    duration: int | None = None
    byte_offset: int | None = None
    size_bytes: int | None = None
    kind: Literal['packet', 'empty_or_flush'] = 'packet'


class StreamTimestamps(BaseModel):
    """Original timing evidence. Packet/list positions never imply frame identity."""

    model_config = {"frozen": True}

    availability: AvailabilityState = AvailabilityState.UNAVAILABLE_NOT_LOADED
    schema_version: Literal['2.0'] = '2.0'
    records: tuple[PacketTimestamp, ...] | None = None
    time_base: Fraction | None = None
    provider: Literal['ffprobe', 'pyav', 'ivf', 'legacy', 'unknown'] = 'unknown'
    record_unit: Literal['container_packet', 'ivf_frame_record', 'legacy_arrays', 'unknown'] = 'unknown'
    source_path: Path | None = None
    stream_index: int | None = Field(default=None, ge=0)
    track_id: int | None = None
    video_ordinal: int | None = Field(default=None, ge=0)
    frame_mapping: Literal['unverified'] = 'unverified'
    legacy_pts_list: tuple[int | None, ...] | None = None
    legacy_dts_list: tuple[int | None, ...] | None = None
    legacy_declared_time_base: str | None = None
    reason_zh: str = ""

    @model_validator(mode='before')
    @classmethod
    def migrate_legacy_arrays(cls, value):
        if isinstance(value, dict) and ('pts_list' in value or 'dts_list' in value or
                value.get('schema_version') in ('1.0', '1.1') or
                ('schema_version' not in value and 'records' not in value and
                 'provider' not in value and 'time_base' in value)):
            value = dict(value)
            # The old arrays may already have lost different missing positions.
            # Retain them independently; inventing packet pairs cannot repair it.
            value.update(schema_version='2.0', records=None, provider='legacy', record_unit='legacy_arrays',
                legacy_pts_list=value.pop('pts_list', None), legacy_dts_list=value.pop('dts_list', None),
                legacy_declared_time_base=str(value['time_base']) if value.get('time_base') is not None else None,
                time_base=None, frame_mapping='unverified')
            value['reason_zh'] = ((value.get('reason_zh')+'；') if value.get('reason_zh') else '') + \
                '旧记录缺少包关联和真实时间基证据；保留原数组，不能按下标赋给帧'
        return value

    @model_validator(mode='after')
    def validate_records(self):
        if self.time_base is not None and self.time_base <= 0:
            raise ValueError('时间基必须为正数或未知')
        if self.records is not None:
            for i, record in enumerate(self.records):
                if record.ordinal != i:raise ValueError('原始记录序号必须连续，不能丢弃缺失字段的位置')
                if any(value is not None and type(value) is not int for value in
                       (record.ordinal, record.pts, record.dts, record.duration, record.byte_offset, record.size_bytes)):
                    raise ValueError('时间记录只能包含原始整数或缺失值')
                if record.kind not in ('packet', 'empty_or_flush'):raise ValueError('记录类别无效')
                if record.byte_offset is not None and record.byte_offset < 0:raise ValueError('记录字节位置无效')
                if record.size_bytes is not None and record.size_bytes < 0:raise ValueError('记录大小无效')
        return self

    @property
    def pts_list(self):
        return tuple(row.pts for row in self.records) if self.records is not None else self.legacy_pts_list

    @property
    def dts_list(self):
        return tuple(row.dts for row in self.records) if self.records is not None else self.legacy_dts_list

    @property
    def frame_reason_zh(self):
        if not self.availability.ok:return self.reason_zh or '没有可用的原始时间戳'
        if self.provider == 'legacy':return self.reason_zh
        return ('原始时间记录尚未验证与 ES/AU/图像的关联；帧 PTS/DTS 未知' +
                ('；时间基也未知' if self.time_base is None else ''))

    def to_contract_dict(self):
        return dict(schema_version=self.schema_version, availability=self.availability.value,
            time_base=str(self.time_base) if self.time_base is not None else None,
            provider=self.provider, record_unit=self.record_unit,
            source_path=str(self.source_path) if self.source_path is not None else None,
            stream_index=self.stream_index, track_id=self.track_id, video_ordinal=self.video_ordinal,
            frame_mapping=self.frame_mapping, reason_zh=self.reason_zh or None,
            records=[asdict(row) for row in self.records] if self.records is not None else None,
            legacy_pts_list=list(self.legacy_pts_list) if self.legacy_pts_list is not None else None,
            legacy_dts_list=list(self.legacy_dts_list) if self.legacy_dts_list is not None else None,
            legacy_declared_time_base=str(self.legacy_declared_time_base) if self.legacy_declared_time_base is not None else None)

    @classmethod
    def unavailable(cls, reason_zh: str) -> "StreamTimestamps":
        return cls(
            availability=AvailabilityState.UNAVAILABLE_UNSUPPORTED,
            reason_zh=reason_zh,
        )

    def pts_at(self, index: int) -> int | None:
        """Compatibility lookup into raw records; never use as a frame timestamp."""
        if not self.availability.ok:return None
        if self.records is not None:
            return self.records[index].pts if 0 <= index < len(self.records) else None
        if self.legacy_pts_list is not None and 0 <= index < len(self.legacy_pts_list):
            return self.legacy_pts_list[index]
        return None

    def dts_at(self, index: int) -> int | None:
        if not self.availability.ok:return None
        if self.records is not None:
            return self.records[index].dts if 0 <= index < len(self.records) else None
        if self.legacy_dts_list is not None and 0 <= index < len(self.legacy_dts_list):
            return self.legacy_dts_list[index]
        return None


class ElementaryStream(BaseModel):
    """抽取出的视频基本流 —— 跨标准统一契约（章程 III）。"""

    model_config = {"frozen": True}

    codec: str = Field(description="h264（v0.1）；后续扩展 hevc/av1/vvc")
    format: str = Field(default="annexb", description="annexb 或 obu")
    data_path: Path
    size_bytes: int = Field(ge=0)
    extradata: bytes | None = Field(default=None, description="原容器 extradata，保留原始形态")
    timestamps: StreamTimestamps = Field(default_factory=StreamTimestamps)
    origin_track: int | None = None
    container_issues: tuple[AnalysisIssue, ...] = ()

    def read_bytes(self) -> bytes:
        return self.data_path.read_bytes()
