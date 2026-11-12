"""容器 → ElementaryStream（T032、FR-001/003/004/005）。

产出物是**跨标准的统一契约**（章程 III）：后续标准只扩展 codec 取值，
`syntax/` 与 `adapters/` 的签名不变。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from video_analyzer.adapters.backend import (
    extract_annexb,
    probe_packet_timestamps,
    probe_media,
    supported_codecs,
)
from video_analyzer.adapters.ffmpeg.runner import CancelToken, ExternalToolError
from video_analyzer.models.enums import (
    AvailabilityState,
    ContainerKind,
    Severity,
)
from video_analyzer.models.issues import AnalysisIssue
from video_analyzer.models.stream import (
    ElementaryStream,
    MediaSource,
    StreamTimestamps,
    TrackInfo,
    PacketTimestamp,
    ExtractionLineage,
)

class UnsupportedInput(Exception):
    """输入不受支持（退出码 3 对应的情形）。"""

    def __init__(self, message_zh: str) -> None:
        super().__init__(message_zh)
        self.message_zh = message_zh


def _copy_raw_stream(source: Path, target: Path, cancel: CancelToken | None) -> None:
    """Keep raw offsets intact without allocating the entire compressed stream.

    A separate file remains important: session cleanup owns the extracted path,
    and a source edited while analysis is running must not mutate that snapshot.
    """
    if source.resolve() == target.resolve() or (target.exists() and source.samefile(target)):
        raise ValueError("抽取目标不能覆盖输入码流")
    if cancel is not None:
        cancel.raise_if_cancelled()
    try:
        with source.open("rb") as reader, target.open("wb") as writer:
            while True:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
        if cancel is not None:
            cancel.raise_if_cancelled()
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def extract_es(
    source: MediaSource,
    track: TrackInfo,
    *,
    out_path: Path | None = None,
    cancel: CancelToken | None = None,
) -> ElementaryStream:
    """抽取指定轨道的 ES 为 Annex-B 文件。

    :param out_path: 不指定则写入临时目录（会话结束时清理）
    """
    if track.codec not in supported_codecs():
        raise UnsupportedInput(f"暂不支持的编码：{track.codec or '未知'}")

    if out_path is None:
        fd, name = tempfile.mkstemp(suffix=f".{track.codec}", prefix="va_es_")
        os.close(fd)
        Path(name).unlink(missing_ok=True)
        out_path = Path(name)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    issues: list[AnalysisIssue] = []
    lineage = ExtractionLineage()

    if source.container is ContainerKind.RAW_ANNEXB:
        # 裸流直接复制，不经 ffmpeg —— 保证字节完全一致，
        # 使所有偏移量与原文件对齐（章程 I.3）
        _copy_raw_stream(source.path, out_path, cancel)
        timestamps = StreamTimestamps.unavailable("裸流无容器时间戳")
    elif source.container is ContainerKind.IVF:
        # IVF 自己解 —— 格式极简（32B 文件头 + 每帧 12B 头），
        # 少一次子进程，且 PTS 可直接从帧头取
        from video_analyzer.demux.ivf import extract_obu_stream, iter_frames

        raw = source.path.read_bytes()
        obu_data, ivf_warnings = extract_obu_stream(raw)
        out_path.write_bytes(obu_data)
        for msg in ivf_warnings:
            issues.append(
                AnalysisIssue(
                    severity=Severity.WARNING,
                    code="INPUT_IVF_ANOMALY",
                    message_zh=msg,
                )
            )
        records = []
        from video_analyzer.demux.ivf import parse_header
        position = parse_header(raw).header_size
        for ordinal, (pts, payload) in enumerate(iter_frames(raw)):
            if cancel is not None:cancel.raise_if_cancelled()
            records.append(PacketTimestamp(ordinal, pts, None, None, position, len(payload)))
            position += 12 + len(payload)
        if records:
            from fractions import Fraction

            from video_analyzer.demux.ivf import parse_header

            hdr = parse_header(raw)
            # IVF 帧头的 PTS 以文件头声明的帧率为单位 → time_base = den/num
            time_base = (
                Fraction(hdr.frame_rate_den, hdr.frame_rate_num)
                if hdr.frame_rate_num and hdr.frame_rate_den
                else None
            )
            timestamps = StreamTimestamps(
                availability=AvailabilityState.AVAILABLE,
                records=tuple(records),
                time_base=time_base,
                provider='ivf', record_unit='ivf_frame_record', source_path=source.path.resolve(),
                stream_index=track.index, track_id=track.track_id, video_ordinal=0,
                reason_zh="",
            )
        else:
            timestamps = StreamTimestamps.unavailable("IVF 未取到帧时间戳")
    else:
        try:
            extraction = extract_annexb(
                source.path,
                track.index,
                track.codec,
                out_path,
                cancel=cancel,
            )
        except ExternalToolError as exc:
            raise UnsupportedInput(f"抽取 ES 失败：{exc.message_zh}") from exc
        if extraction is not None:
            timestamps, lineage = extraction.timestamps, extraction.lineage
        else:
            # CLI extraction has no same-pass byte lineage. Independently
            # probed records remain useful, but must not acquire PyAV spans.
            timestamps = _collect_timestamps(source, track, cancel=cancel, issues=issues)

    if source.container is ContainerKind.MPEGTS:
        from video_analyzer.demux.ts_continuity import check_continuity

        issues.extend(check_continuity(source.path))

    return ElementaryStream(
        codec=track.codec,
        # AV1 的 ES 是 OBU 流，不是 Annex-B。契约的 format 枚举
        # （stream-analysis.v1.schema.json）v0.1 已预留 "obu" 这个取值。
        # 硬编码 "annexb" 会让 AV1 的 ES 契约描述与实际字节格式不符。
        format="obu" if track.codec == "av1" else "annexb",
        data_path=out_path,
        size_bytes=out_path.stat().st_size,
        timestamps=timestamps,
        origin_track=track.index,
        extraction_lineage=lineage,
        container_issues=tuple(issues),
    )


def _collect_timestamps(
    source: MediaSource,
    track: TrackInfo,
    *,
    cancel: CancelToken | None,
    issues: list[AnalysisIssue],
) -> StreamTimestamps:
    """取逐帧时间戳。缺失时如实标记，不填 0（FR-005、章程 I.1）。"""
    try:
        # Probe APIs select a video ordinal, whereas TrackInfo.index is the
        # absolute stream index (audio streams can occur before video).
        video_index = next(i for i, candidate in enumerate(source.video_tracks)
                           if candidate.index == track.index)
        result = probe_packet_timestamps(source.path, track_index=video_index, cancel=cancel)
        if result.stream_index != track.index:
            raise ValueError('时间记录轨道与当前选择的真实 stream index 不一致')
    except (ExternalToolError, OSError, ValueError) as exc:
        issues.append(
            AnalysisIssue(
                severity=Severity.WARNING,
                code="INPUT_TIMESTAMP_PROBE_FAILED",
                message_zh=f"时间戳探测失败：{getattr(exc, 'message_zh', str(exc))}",
            )
        )
        return StreamTimestamps(
            availability=AvailabilityState.UNAVAILABLE_TOOL_MISSING,
            reason_zh="时间戳探测失败",
        )

    return result


def open_source(path: Path, *, cancel: CancelToken | None = None) -> MediaSource:
    """探测输入（FR-001/002）。

    :raises UnsupportedInput: 文件无视频轨或格式不支持
    """
    if not path.exists():
        raise FileNotFoundError(path)
    try:
        source = probe_media(path, cancel=cancel)
    except ExternalToolError as exc:
        # 区分「工具坏了」与「输入格式不认识」：ffprobe 能跑但报错 →
        # 是输入问题（退出码 3）；ffprobe 根本启动不了 → 工具问题（退出码 5）
        if "无法启动" in exc.message_zh:
            raise
        raise UnsupportedInput(f"无法识别输入格式：{exc.message_zh}") from exc

    if not source.video_tracks:
        raise UnsupportedInput("输入不含视频轨道")
    return source
