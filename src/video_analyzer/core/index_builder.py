"""帧索引构建（T059、FR-041、章程 VI.1）。

**只扫 NAL 边界 + 解析 slice header，不解码任何像素** ——
这是「打开 UHD 长流也能几秒内看到第一帧」的关键。

以生成器形式产出进度，支持取消（FR-042）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
import mmap
import os
from typing import Any, Iterator

from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled
from video_analyzer.models.enums import FrameType
from video_analyzer.models.frame import FrameIndexEntry
from video_analyzer.models.issues import AnalysisIssue
from video_analyzer.models.stream import ElementaryStream
from video_analyzer.core.poc import assign_display_order
from video_analyzer.syntax import registry as syntax_registry

PROGRESS_STEP = 32
"""每处理多少个 AU 报一次进度。太密会拖慢，太疏则进度条不动。"""


@dataclass
class IndexProgress:
    """索引进度。"""

    done: int
    total: int
    stage_zh: str

    @property
    def fraction(self) -> float:
        return self.done / self.total if self.total else 0.0


@dataclass
class StreamIndex:
    """全流索引结果。索引完成后不可变（章程 VI 的数据流不变量 2）。"""

    entries: tuple[FrameIndexEntry, ...] = ()
    parse_result: Any | None = None
    """语法层解析结果 —— 类型随 codec 而异（h264/hevc 各有自己的 ParseResult）。"""
    issues: tuple[AnalysisIssue, ...] = ()
    source_stamp: tuple | None = None
    is_light: bool = False
    """轻量索引：poc/slice_qp/参数集引用为 None，工具识别不可用。

    UI 与 CLI 须据此提示用户「完整信息需重新以完整模式索引」，
    不能把 None 当成真实的 0（章程 I.1）。
    """

    @property
    def frame_count(self) -> int:
        return len(self.entries)

    @property
    def idr_positions(self) -> tuple[int, ...]:
        """IDR 帧的解码序号 —— 随机访问的回溯目标（FR-019）。"""
        return tuple(e.decode_order for e in self.entries if e.is_idr)

    def entry(self, decode_order: int) -> FrameIndexEntry | None:
        if 0 <= decode_order < len(self.entries):
            return self.entries[decode_order]
        return None

    @cached_property
    def _display_entries(self):
        return {e.display_order: e for e in self.entries if e.display_order is not None}

    def by_display_order(self, display_order: int) -> FrameIndexEntry | None:
        return self._display_entries.get(display_order)

    def nearest_idr_at_or_before(self, decode_order: int) -> int:
        """不晚于指定位置的最近 IDR。无 IDR 则返回 0。"""
        best = 0
        for pos in self.idr_positions:
            if pos <= decode_order:
                best = pos
            else:
                break
        return best

    def display_order_list(self) -> list[int | None]:
        return [e.display_order for e in self.entries]


LIGHT_MODE_FRAME_THRESHOLD = 600
"""超过此帧数自动启用轻量索引。

依据实测（章程 VI.1）：完整 slice header 解析在 UHD/3000 帧上耗时 21s，
而首帧可见根本不需要它。600 帧约合 24 秒素材，短流仍走完整模式
以便工具识别与 QP 立即可用。
"""


def build_index(
    es: ElementaryStream,
    *,
    cancel: CancelToken | None = None,
    light: bool | None = None,
) -> StreamIndex:
    """构建索引（阻塞式）。需要进度回报时用 build_index_iter。"""
    result = None
    for item in build_index_iter(es, cancel=cancel, light=light):
        if isinstance(item, StreamIndex):
            result = item
    assert result is not None
    return result


def build_index_iter(
    es: ElementaryStream,
    *,
    cancel: CancelToken | None = None,
    light: bool | None = None,
) -> Iterator[IndexProgress | StreamIndex]:
    """增量构建索引，yield 进度，最后 yield StreamIndex。

    :param light: 轻量模式（只预读 slice 前三个 ue(v)，不做完整 header 解析）。
        None 表示按帧数自动决定（见 LIGHT_MODE_FRAME_THRESHOLD）。
        轻量模式下 slice_qp 为 None、工具识别不可用 —— 章程 I.1：
        不可得就标 None，不猜。
    :raises Cancelled: cancel 被触发
    """
    yield IndexProgress(done=0, total=1, stage_zh="扫描 NAL 边界")
    if cancel:
        cancel.raise_if_cancelled()

    # Parsing only retains offsets and parsed fields. A read-only mapping keeps
    # opening large streams from allocating another ES-sized Python bytes copy.
    # Keep it alive until parsing/index construction completes, including early
    # generator cancellation. Empty files cannot be memory-mapped.
    with es.data_path.open("rb") as source:
        def signature(stat):
            return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

        initial_fd_signature = signature(os.fstat(source.fileno()))
        try:
            initial_path_signature = signature(es.data_path.stat())
        except OSError:
            initial_path_signature = None

        def snapshot_unchanged():
            try:
                # Windows fstat and path stat can expose different metadata
                # representations. Compare each API against its own baseline.
                if (initial_path_signature is None or
                        signature(os.fstat(source.fileno())) != initial_fd_signature or
                        signature(es.data_path.stat()) != initial_path_signature):
                    return False
                # Bind the parsed handle to the current path using two fstat
                # observations, preserving replacement detection across APIs.
                with es.data_path.open('rb') as probe:
                    return (signature(os.fstat(probe.fileno())) == initial_fd_signature and
                            signature(es.data_path.stat()) == initial_path_signature)
            except OSError:
                return False

        def publish(items):
            for item in items:
                if not isinstance(item, StreamIndex):
                    yield item
                    continue
                unchanged = snapshot_unchanged()
                if unchanged and es.codec == 'vvc':
                    # Session lookups use path stat too; never persist an fd
                    # stamp and later compare it against a different API.
                    item.source_stamp = initial_path_signature
                if not unchanged:
                    if es.codec == 'vvc':
                        item.entries = tuple(e.model_copy(update=dict(poc=None,display_order=None,
                            picture_identity=e.picture_identity.model_copy(update=dict(status='unknown',poc=None,
                                reason_zh='索引期间 VVC 输入发生变化')) if e.picture_identity is not None else None))
                            for e in item.entries)
                    item.entries = tuple(e.model_copy(update=dict(pts=None, dts=None,
                        timestamp_status='unverified' if es.timestamps.availability.ok else 'unavailable',
                        timestamp_reason_zh='索引期间 ES 文件发生变化；拒绝发布帧时间',
                        timestamp_association=None)) for e in item.entries)
                yield item
        if source.seek(0, 2) == 0:
            yield from publish(_build_index_data(es, b"", cancel=cancel, light=light))
        else:
            with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                yield from publish(_build_index_data(es, data, cancel=cancel, light=light))


def _build_index_data(es, data, *, cancel, light):
    backend = syntax_registry.get(es.codec)
    raw_nals = backend.scan_stream(data, cancel=cancel)
    if light is None:
        # VVC/AV1 currently parse the same header in both modes. Retain their
        # real mapping instead of throwing it away then parsing again on click.
        light = backend.supports_light_index and (
            sum(1 for n in raw_nals if n.is_vcl) > LIGHT_MODE_FRAME_THRESHOLD
        )

    yield IndexProgress(
        done=0, total=1, stage_zh="轻量解析语法层" if light else "解析语法层"
    )
    if cancel:
        cancel.raise_if_cancelled()

    parse_result = backend.parse_stream(
        data, slice_headers=not light, raw_nals=raw_nals, cancel=cancel
    )

    from video_analyzer.core.timestamp_association import resolve_frame_times
    if es.codec in ('h264', 'hevc') and not light and es.extraction_lineage.status == 'recorded':
        yield IndexProgress(done=0, total=1, stage_zh='核对帧时间关联')
    timing = resolve_frame_times(es, data, parse_result, light=light, cancel=cancel)
    identities = {}
    if es.codec == 'vvc':
        from video_analyzer.core.vvc_identity import resolve_vvc_identities
        identities = resolve_vvc_identities(parse_result,light=light,cancel=cancel)


    if light:
        yield from _build_light(es, parse_result, backend, cancel=cancel, timing=timing, identities=identities)
        return

    slices_by_au = parse_result.slices_by_au()
    au_indices = sorted(k for k in slices_by_au if k >= 0)
    total = len(au_indices)
    nals_by_index, au_sizes = _index_metadata(parse_result, cancel=cancel)

    entries: list[FrameIndexEntry] = []
    issues: list[AnalysisIssue] = list(parse_result.issues)
    poc_state = backend.poc_state_factory()
    pocs: list[int | None] = []

    for i, au in enumerate(au_indices):
        if cancel and i % 8 == 0:
            cancel.raise_if_cancelled()

        au_slices = slices_by_au[au]
        first = au_slices[0]
        header = first.header
        sps = parse_result.store.sps_versions.get(first.sps_key)
        pps = parse_result.store.pps_versions.get(first.pps_key)

        # IRAP 判定走 registry —— 判定依据因标准而异（H.264 看 nal_type==5、
        # HEVC 看 16–23、AV1 看 frame_type），属语法层知识
        is_idr = (getattr(backend, 'is_idr', None) or backend.is_irap)(nal_type=first.nal_type, header=header)
        if is_idr:
            # PocState 用 reset_at_idr，HevcPocState 用 reset
            reset = getattr(poc_state, "reset_at_idr", None) or poc_state.reset
            reset()

        poc: int | None = None
        if sps is not None:
            nal = nals_by_index.get(first.nal_index)
            nal_ref_idc = nal.nal_ref_idc if nal else 1
            try:
                poc = backend.compute_poc(
                    header=header,
                    sps=sps,
                    state=poc_state,
                    is_idr=is_idr,
                    nal_ref_idc=nal_ref_idc,
                    nal_type=first.nal_type,
                )
            except Exception:  # noqa: BLE001 — POC 算不出不该阻断索引
                poc = None
        if es.codec == 'vvc':
            poc = identities[au].poc
        pocs.append(poc)

        # 多 slice 时 QP 取均值；参数集缺失则为 None（不猜）
        qps = [
            s.header.slice_qp(pps) for s in au_slices
        ] if pps is not None else []
        slice_qp = sum(qps) / len(qps) if qps else None

        byte_offset = min(s.byte_offset for s in au_slices)
        size_bytes = au_sizes.get(au, 0)
        nal = nals_by_index.get(first.nal_index)

        entries.append(
            FrameIndexEntry(
                decode_order=i,
                poc=poc,
                frame_type=header.frame_type,
                is_idr=is_idr,
                is_reference=(not header.ph_non_ref_pic_flag if identities[au].status == 'derived' else None)
                    if es.codec == 'vvc' else (None if nal is None else nal.nal_ref_idc != 0),
                picture_identity=identities.get(au),
                byte_offset=byte_offset,
                size_bytes=size_bytes,
                nal_indices=tuple(s.nal_index for s in au_slices),
                slice_count=len(au_slices),
                slice_qp=slice_qp,
                **timing.for_au(au).fields(),
                sps_ref=first.sps_key,
                pps_ref=first.pps_key,
            )
        )

        if i % PROGRESS_STEP == 0 or i == total - 1:
            yield IndexProgress(done=i + 1, total=total, stage_zh="建立帧索引")

    # 显示顺序需全流 POC 齐备后才能算，且须按 IDR 分段（POC 在 IDR 处重置）
    display = assign_display_order(pocs, [e.is_idr for e in entries])
    entries = [
        e.model_copy(update={"display_order": display[i]})
        for i, e in enumerate(entries)
    ]

    yield StreamIndex(
        entries=tuple(entries),
        parse_result=parse_result,
        issues=tuple(issues),
    )


def _build_light(
    es: ElementaryStream,
    parse_result: Any,
    backend: Any,
    *,
    cancel: CancelToken | None,
    timing,
    identities,
) -> Iterator[IndexProgress | StreamIndex]:
    """轻量索引：只用 slice 前三个 ue(v) 的信息建帧索引（章程 VI.1）。

    产出的 entry 中 ``poc`` / ``slice_qp`` 为 None —— 这两项需要完整
    slice header。章程 I.1：不可得标 None，不填 0。
    显示顺序保留为 None（无 POC 无法可靠重排）。
    """
    by_au = parse_result.light_slices_by_au()
    au_indices = sorted(k for k in by_au if k >= 0)
    total = len(au_indices)
    nals_by_index, au_sizes = _index_metadata(parse_result, cancel=cancel)

    entries: list[FrameIndexEntry] = []
    for i, au in enumerate(au_indices):
        if cancel and i % 64 == 0:
            cancel.raise_if_cancelled()

        au_slices = by_au[au]
        first = au_slices[0]
        nal = nals_by_index.get(first.nal_index)
        # IRAP 判定走 registry（同 _build_full）。
        # LightSlice 无 header 属性 —— 轻量模式本就拿不到帧类型，
        # 传 None 让各标准自行处理（H.264/HEVC 只看 nal_type，不用 header）
        is_idr = (getattr(backend, 'is_idr', None) or backend.is_irap)(
            nal_type=first.nal_type, header=getattr(first, "header", None)
        )

        entries.append(
            FrameIndexEntry(
                decode_order=i,
                display_order=None,
                poc=None,
                frame_type=first.frame_type,
                is_idr=is_idr,
                is_reference=None if es.codec == 'vvc' or nal is None else nal.nal_ref_idc != 0,
                picture_identity=identities.get(au),
                byte_offset=min(s.byte_offset for s in au_slices),
                size_bytes=au_sizes.get(au, 0),
                nal_indices=tuple(s.nal_index for s in au_slices),
                slice_count=len(au_slices),
                slice_qp=None,
                **timing.for_au(au).fields(),
                sps_ref=None,
                pps_ref=None,
            )
        )

        if i % PROGRESS_STEP == 0 or i == total - 1:
            yield IndexProgress(done=i + 1, total=total, stage_zh="建立帧索引（轻量）")

    yield StreamIndex(
        entries=tuple(entries),
        parse_result=parse_result,
        issues=tuple(parse_result.issues),
        is_light=True,
    )


def _index_metadata(result: Any, *, cancel=None) -> tuple[dict, dict[int, int]]:
    """Aggregate once: per-frame full-table searches make long indexes quadratic."""
    nals_by_index = {}
    au_sizes: dict[int, int] = {}
    for i, nal in enumerate(result.nals):
        if cancel is not None and i % 256 == 0:
            cancel.raise_if_cancelled()
        nals_by_index[nal.index] = nal
    for i, raw in enumerate(result.raw_nals):
        if cancel is not None and i % 256 == 0:
            cancel.raise_if_cancelled()
        au_sizes[raw.au_index] = au_sizes.get(raw.au_index, 0) + raw.total_length
    return nals_by_index, au_sizes
