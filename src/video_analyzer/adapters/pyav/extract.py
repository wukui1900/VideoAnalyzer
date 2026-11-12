"""ES 抽取（PyAV 实现）。

替代 ``ffmpeg -c copy -bsf h264_mp4toannexb`` 子进程。
实测三种容器（MP4/TS/MKV）产出的字节与子进程实现**完全一致**。
"""

from __future__ import annotations

from pathlib import Path
from hashlib import sha256

from video_analyzer.models.stream import ExtractionLineage, ExtractionTiming, PacketESSpan

_BSF_BY_CODEC = {
    "h264": "h264_mp4toannexb",
    "hevc": "hevc_mp4toannexb",
    # AV1 的 OBU 在容器里已是标准形式，无需 bsf 转换 ——
    # 但需要一个占位以通过 supported_codecs 检查
    "av1": None,
    "vvc": "vvc_mp4toannexb",
}


class ExtractError(Exception):
    def __init__(self, message_zh: str) -> None:
        super().__init__(message_zh)
        self.message_zh = message_zh


def supported_codecs() -> frozenset[str]:
    return frozenset(_BSF_BY_CODEC)


def extract_annexb(
    source_path: Path,
    track_index: int,
    codec: str,
    out_path: Path,
    *,
    cancel=None,
) -> ExtractionTiming:
    """Write ES and collect packet timing/byte spans in the same demux pass.

    Only immediate, one-input/one-output transforms with unchanged timing are
    eligible for packet spans. This is evidence for later AU validation, never
    evidence that a packet corresponds to a decoded picture.
    """
    from av.bitstream import BitStreamFilterContext
    from video_analyzer.adapters.ffmpeg.runner import Cancelled
    from video_analyzer.adapters.pyav.probe import (
        _open_container, _packet_record, _timestamp_evidence, _codec_name,
    )

    if source_path.resolve() == out_path.resolve() or (
            out_path.exists() and source_path.samefile(out_path)):
        raise ValueError('抽取目标不能覆盖输入码流')
    bsf_name = _BSF_BY_CODEC[codec]
    output_started = False
    try:
        with _open_container(source_path, cancel) as container:
            videos = [s for s in container.streams if s.type == 'video']
            stream = next((s for s in videos if s.index == track_index), None)
            if stream is None or _codec_name(stream.codec_context) != codec:
                raise ExtractError(f'输入中不存在所选编码的视频轨道 {track_index}')
            bsf = BitStreamFilterContext(bsf_name, in_stream=stream) if bsf_name else None
            records = []
            spans = []
            digest = sha256()
            position = 0
            eligible = True
            reason = ''
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open('wb') as writer:
                output_started = True
                def write_outputs(outputs):
                    nonlocal position
                    for output in outputs:
                        if cancel is not None:
                            cancel.raise_if_cancelled()
                        payload = bytes(output)
                        writer.write(payload)
                        digest.update(payload)
                        position += len(payload)

                for ordinal, packet in enumerate(container.demux(stream)):
                    if cancel is not None:
                        cancel.raise_if_cancelled()
                    if packet.stream.index != stream.index:
                        raise ExtractError('解封装混入其他轨道的数据包')
                    # Snapshot BEFORE filter(): BSF can consume the input packet.
                    record = _packet_record(packet, ordinal)
                    packet_clock = packet.time_base
                    records.append(record)
                    # Zero-sized emissions do not carry bytes. Retain them as
                    # timing evidence; drain the BSF explicitly after demux.
                    if packet.size == 0:
                        continue
                    outputs = list(bsf.filter(packet)) if bsf else [packet]
                    start = position
                    direct = len(outputs) == 1 and outputs[0].size > 0 and (
                        outputs[0].pts == record.pts and outputs[0].dts == record.dts and
                        outputs[0].duration == record.duration and outputs[0].time_base == packet_clock and
                        packet_clock == stream.time_base)
                    write_outputs(outputs)
                    if direct:
                        spans.append(PacketESSpan(ordinal, start, position - start))
                    else:
                        eligible = False
                        reason = '变换出现延迟、拆分、时间字段或时钟变化，不能确认包/ES 范围'
                if cancel is not None:
                    cancel.raise_if_cancelled()
                if bsf:
                    flushed = list(bsf.filter(None))
                    if any(packet.size for packet in flushed):
                        eligible = False
                        reason = '变换在 flush 时输出延迟数据，不能确认其来源包'
                    write_outputs(flushed)
            if cancel is not None:
                cancel.raise_if_cancelled()
            timestamps = _timestamp_evidence(source_path, stream, videos.index(stream), records)
            recorded = eligible and bool(spans) and position > 0
            lineage = ExtractionLineage(
                status='recorded' if recorded else 'unavailable', provider='pyav',
                transform=bsf_name or 'identity', stream_index=stream.index,
                es_sha256=digest.hexdigest(), es_size_bytes=position,
                spans=tuple(spans) if recorded else (),
                reason_zh='同次抽取记录包到 ES 的直接变换范围；AU/图像归属尚未验证' if recorded else
                    (reason or '没有可关联的输出载荷'))
            return ExtractionTiming(timestamps, lineage)
    except BaseException as exc:
        if output_started:
            out_path.unlink(missing_ok=True)
        if isinstance(exc, (Cancelled, ExtractError)) or not isinstance(exc, Exception):
            raise
        raise ExtractError(f'抽取 ES 失败：{exc}') from exc
