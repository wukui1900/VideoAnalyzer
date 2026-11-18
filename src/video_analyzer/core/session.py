"""分析会话 —— 状态中枢（T064）。

持有 ES、语法树、索引、缓存，向上层（CLI 与 GUI）提供按需接口。
**GUI 与 CLI 共用同一个 Session** —— 这是章程 V 的落点：
所有分析能力先在此实现，GUI 只是消费者。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator
from threading import RLock
from functools import wraps
from time import perf_counter

from video_analyzer.adapters.ffmpeg.runner import CancelToken
from video_analyzer.models.cache import (
    LruCache,
    block_set_sizeof,
    scale_for_resolution,
    numpy_frame_sizeof,
)
from video_analyzer.core.config import Config
from video_analyzer.core.lifetime import SessionLifetime, session_operation
from video_analyzer.core.frame_locator import gop_of
from video_analyzer.core.index_builder import (
    IndexProgress,
    StreamIndex,
    build_index_iter,
)
from video_analyzer.models.blocks import BlockInfoSet
from video_analyzer.models.enums import AvailabilityState, OverlayKind, SourceKind
from video_analyzer.models.frame import DecodedFrame, FrameIndexEntry
from video_analyzer.models.stream import ElementaryStream, MediaSource, TrackInfo
from video_analyzer.models.syntax import NalUnit
from video_analyzer.models.tools import CodingToolSet


def _serialized(lock_name):
    """Serialize mutable decoder/provider state, with cancellable lock waiting."""
    def decorate(fn):
        @wraps(fn)
        def call(self, *args, **kwargs):
            cancel = kwargs.get('cancel')
            lock = getattr(self, lock_name)
            measured = lock_name == '_provider_lock' and fn.__name__ == 'blocks'
            started = perf_counter() if measured else None
            while not lock.acquire(timeout=0.05):
                if cancel:
                    cancel.raise_if_cancelled()
            try:
                if cancel:
                    cancel.raise_if_cancelled()
                if measured:self._last_block_lock_wait = perf_counter()-started
                return fn(self, *args, **kwargs)
            finally:
                lock.release()
        return call
    return decorate


@dataclass
class AnalysisSession:
    """一次分析会话。构造后需调用 build_index 或 iter_build_index。"""

    source: MediaSource
    track: TrackInfo
    es: ElementaryStream
    config: Config = field(default_factory=Config)

    index: StreamIndex | None = None
    _tools: CodingToolSet | None = field(default=None, repr=False)
    _blocks_provider: object | None = field(default=None, repr=False)
    _pixel_decoder: object | None = field(default=None, init=False, repr=False)
    _frame_cache: LruCache[int, DecodedFrame] = field(init=False, repr=False)
    _block_cache: LruCache[int, BlockInfoSet] = field(init=False, repr=False)

    _stage_cache: LruCache = field(default_factory=lambda: LruCache(
        max_items=4, max_bytes=192 * 1024**2,
        sizeof=lambda stages: sum(numpy_frame_sizeof(frame) for frame in stages.values())),
        init=False, repr=False)
    _stage_metrics: dict = field(default_factory=lambda: dict(disk_hits=0, writes=0, captures=0), init=False, repr=False)
    _stage_last: dict = field(default_factory=dict, init=False, repr=False)
    _stage_source_stamp: tuple | None = field(default=None, init=False, repr=False)
    _stage_lock: object = field(default_factory=RLock, init=False, repr=False)
    _pixel_lock: object = field(default_factory=RLock, init=False, repr=False)
    _provider_lock: object = field(default_factory=RLock, init=False, repr=False)
    _last_block_profile: dict = field(default_factory=dict, init=False, repr=False)
    _lifetime: SessionLifetime = field(default_factory=SessionLifetime, init=False, repr=False)
    _owned_directory: Path | None = field(default=None, init=False, repr=False)
    _owned_directory_identity: tuple | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        from video_analyzer.adapters.vtm.stage_store import file_stamp
        try:
            self._stage_source_stamp = file_stamp(self.es.data_path)
        except OSError:
            pass
        # 上限按分辨率缩放 —— 固定上限对 UHD 不成立（见 scale_for_resolution）
        frame_bytes, block_bytes = scale_for_resolution(
            self.config.cache.max_frame_bytes,
            self.config.cache.max_block_bytes,
            width=self.track.width,
            height=self.track.height,
        )
        self._frame_cache = LruCache(
            max_items=self.config.cache.max_frames,
            max_bytes=frame_bytes,
            sizeof=numpy_frame_sizeof,
        )
        # 字节上限与 sizeof 是 v0.5 的核心修复 —— 此前只限项数，
        # 而逐块数据比像素还大（1080p 26MB vs 11.4MB），96 项能涨到 2.5GB
        self._block_cache = LruCache(
            max_items=self.config.cache.max_block_sets,
            max_bytes=block_bytes,
            sizeof=block_set_sizeof,
        )

    # ------------------------------------------------------------ 构造

    @classmethod
    def open(
        cls,
        path: Path,
        *,
        track_index: int | None = None,
        config: Config | None = None,
        es_out: Path | None = None,
        cancel: CancelToken | None = None,
    ) -> "AnalysisSession":
        """打开文件并抽取 ES（不建索引 —— 那一步可能耗时，需进度回报）。"""
        import tempfile

        from video_analyzer.demux.ffmpeg_demux import extract_es
        from video_analyzer.demux.probe import open_and_select

        source, track = open_and_select(path, track_index, cancel=cancel)
        owned = Path(tempfile.mkdtemp(prefix='va_')).resolve() if es_out is None else None
        try:
            identity = (owned.stat().st_dev, owned.stat().st_ino) if owned else None
            es = extract_es(source, track, out_path=(owned / f'es.{track.codec}') if owned else es_out, cancel=cancel)
            if cancel is not None:cancel.raise_if_cancelled()
            result = cls(source=source, track=track, es=es, config=config or Config())
            result._owned_directory, result._owned_directory_identity = owned, identity
            return result
        except BaseException as failure:
            if owned is not None:
                import shutil
                try:shutil.rmtree(owned)
                except BaseException as cleanup_failure:
                    raise BaseExceptionGroup('打开会话失败且临时资源未能清理', [failure, cleanup_failure]) from None
            raise

    def lease(self):
        """External multi-step consumers must hold this until all ES reads finish."""
        return self._lifetime.lease()

    def reserve(self):
        return self._lifetime.reserve()

    @property
    def closed(self):
        return self._lifetime.closed

    @property
    def owns_snapshot(self):
        return self._owned_directory is not None

    def __enter__(self):
        with self.lease():pass
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        """Retire once, wait for consumers, then delete only our own snapshot."""
        def cleanup():
            self._clear_caches()
            self.index = None
            self._tools = self._blocks_provider = None
            owned = self._owned_directory
            if owned is not None and (owned.exists() or owned.is_symlink()):
                import shutil
                stat = owned.stat()
                if owned.is_symlink() or (stat.st_dev, stat.st_ino) != self._owned_directory_identity:
                    raise RuntimeError('会话临时目录身份改变，拒绝删除替换后的目录')
                shutil.rmtree(owned)
        self._lifetime.close(cleanup)

    # ------------------------------------------------------------ 索引

    @session_operation
    def iter_build_index(
        self, *, cancel: CancelToken | None = None
    ) -> Iterator[IndexProgress]:
        """建索引并 yield 进度（FR-041）。完成后 self.index 可用。"""
        for item in build_index_iter(self.es, cancel=cancel):
            if isinstance(item, StreamIndex):
                self.index = item
            else:
                yield item

    @session_operation
    def build_index(self, *, cancel: CancelToken | None = None) -> StreamIndex:
        for _ in self.iter_build_index(cancel=cancel):
            pass
        assert self.index is not None
        return self.index

    @session_operation
    @_serialized("_stage_lock")
    @_serialized("_pixel_lock")
    @_serialized("_provider_lock")
    def ensure_full_index(self, *, cancel=None, progress=None):
        """Upgrade atomically; cancelled analysis leaves the light index intact."""
        if self.index is not None and not self.index.is_light:
            return self.index
        completed = None
        for item in build_index_iter(self.es, light=False, cancel=cancel):
            if isinstance(item, StreamIndex):
                completed = item
            elif progress is not None:
                progress(item)
        if cancel is not None:
            cancel.raise_if_cancelled()
        if completed is None:
            raise RuntimeError('完整索引未完成')
        self.clear_caches()
        self._tools = None
        self.index = completed
        return completed

    @session_operation
    @_serialized("_stage_lock")
    def stage_frame(self, decode_order, stage='final', *, cancel=None):
        """Return actual native samples, or an explicit unavailable result."""
        from video_analyzer.core.stages import STAGE_LABELS
        if stage not in STAGE_LABELS:
            raise ValueError('未知解码阶段')
        if stage == 'final':
            return self.frame(decode_order, cancel=cancel)
        if self.es.codec != 'vvc':
            return DecodedFrame.failed(decode_order, '中间解码阶段目前仅支持带分析补丁的 VTM / VVC')
        entry = self.require_index().entry(decode_order)
        identity_error = self._vvc_identity_error(decode_order)
        if identity_error:
            return DecodedFrame.failed(decode_order,identity_error)
        if entry is None or entry.poc is None:
            return DecodedFrame.failed(decode_order, '该帧没有可靠 POC，无法核对阶段数据')
        if (self.track.width or 0) > 4096 or (self.track.height or 0) > 2160:
            return DecodedFrame.failed(decode_order, '中间阶段暂限 4096 × 2160 以内的画面')
        from video_analyzer.adapters.vtm.stages import decode_stages
        from video_analyzer.adapters.vtm.blockdata import find_decoder, VtmUnavailable
        from video_analyzer.adapters.vtm.stage_store import StageStore, file_stamp
        from video_analyzer.adapters.ffmpeg.runner import Cancelled, ExternalToolError
        import numpy as np
        published = None
        try:
            decoder = find_decoder()
            stamp = (file_stamp(self.es.data_path), file_stamp(decoder))
            if self._stage_source_stamp is not None and self._stage_source_stamp != stamp[0]:
                raise ValueError('分析输入已变化，请重新打开码流以重建索引')
            key = (id(self.index), decode_order, stamp)
            stages = self._stage_cache.get(key)
            if stages is not None and stage in stages:
                self._stage_last = dict(frame=decode_order, origin='memory')
                return stages[stage]
            final = self.frame(decode_order, cancel=cancel)
            if not final.ok:
                return DecodedFrame.failed(decode_order, '无法取得最终像素，不能核对中间阶段')

            def matches_final(snapshots):
                native = snapshots['alf']
                return (final.bit_depth == native.bit_depth and len(final.planes) == len(native.planes) and
                    all(a.shape == b.shape and np.array_equal(a, b) for a, b in zip(final.planes, native.planes)))

            signals = stage in ('prediction', 'residual')
            stores = []
            # Full captures also satisfy a loop-only request; never downgrade them.
            for include_signals in ((True,) if signals else (True, False)):
                try:
                    stores.append(StageStore.for_frame(self.es.data_path, decoder, decode_order,
                        entry.poc, final, signals=include_signals, cancel=cancel))
                except OSError:
                    pass  # Storage/fingerprint access is optional; decoding may still work.
            stages = None
            for store in stores:
                candidate = store.load(cancel=cancel)
                if candidate is not None:
                    if matches_final(candidate):
                        stages = candidate
                        self._stage_metrics['disk_hits'] += 1
                        self._stage_last = dict(frame=decode_order, origin='disk', final_rechecked=True)
                        break
                    store.discard()  # Reject stale/corrupt results, then recapture transparently.
            if stages is None:
                diagnostics = {}
                self._stage_metrics['captures'] += 1
                stages = decode_stages(self.es.data_path, decode_order, entry.poc, signals=signals,
                                       cancel=cancel, decoder=decoder, diagnostics=diagnostics)
                geometry = self._vvc_geometry(entry)
                if geometry is not None and geometry.cropped:
                    for name, value in stages.items():
                        if cancel:
                            cancel.raise_if_cancelled()
                        # Release each coded allocation as it is trimmed; avoid
                        # retaining two full dictionaries of stage planes.
                        stages[name] = geometry.crop_native_frame(value)
                if not matches_final(stages):
                    return DecodedFrame.failed(decode_order,
                        'VTM 阶段输出与最终像素不一致（可能含裁剪、多层或不支持的输出映射），已拒绝显示')
                stages = {name: value.model_copy(update={'pixel_format': final.pixel_format})
                          for name, value in stages.items()}
                if stamp != (file_stamp(self.es.data_path), file_stamp(decoder)):
                    raise ValueError('采集期间码流或后端发生变化，请重新打开码流')
                if cancel:
                    cancel.raise_if_cancelled()
                # Only the new native completion protocol may publish persistent results.
                store = next((s for s in stores if s.identity['signals'] == signals), None)
                if diagnostics.get('complete') and store is not None and store.save(stages, cancel=cancel):
                    published = store
                    self._stage_metrics['writes'] += 1
                self._stage_last = dict(frame=decode_order, origin='native', **diagnostics)
            if cancel:
                cancel.raise_if_cancelled()
            if stamp != (file_stamp(self.es.data_path), file_stamp(decoder)):
                raise ValueError('码流或后端发生变化，请重新打开码流')
            self._stage_cache.put(key, stages)
            return stages[stage]
        except Cancelled:
            if published is not None:
                published.discard()
            raise
        except (OSError, ValueError, RuntimeError, ExternalToolError, VtmUnavailable) as exc:
            return DecodedFrame.failed(decode_order, f'解码阶段不可用：{exc}')

    @session_operation
    @_serialized("_stage_lock")
    def stage_snapshot(self, decode_order, *, signals=True, cancel=None):
        """Share one verified, immutable frame set; never recapture per comparison pane."""
        from video_analyzer.core.stage_comparison import StageSnapshot
        from video_analyzer.adapters.vtm.stage_store import file_stamp
        from video_analyzer.adapters.vtm.blockdata import find_decoder
        frame = self.stage_frame(decode_order, 'prediction' if signals else 'reconstruction', cancel=cancel)
        if not frame.ok:
            raise ValueError(frame.error_zh)
        key = (id(self.index), decode_order, (file_stamp(self.es.data_path), file_stamp(find_decoder())))
        stages = self._stage_cache.peek(key)
        if stages is None:
            raise ValueError('采集输入或后端发生变化，请重新获取阶段对照')
        entry = self.require_index().entry(decode_order)
        return StageSnapshot(decode_order, entry.poc, entry.display_order, stages)

    @property
    def frame_count(self) -> int:
        return self.index.frame_count if self.index else 0

    @session_operation
    def require_index(self) -> StreamIndex:
        if self.index is None:
            raise RuntimeError("索引尚未建立，请先调用 build_index()")
        return self.index

    # ------------------------------------------------------------ 语法层

    @property
    @session_operation
    def nals(self) -> list[NalUnit]:
        idx = self.require_index()
        return idx.parse_result.nals if idx.parse_result else []

    @session_operation
    def nal(self, nal_index: int) -> NalUnit | None:
        for n in self.nals:
            if n.index == nal_index:
                return n
        return None

    @session_operation
    def tools(self) -> CodingToolSet:
        """工具清单（惰性计算并缓存）。"""
        if self._tools is None:
            from video_analyzer.syntax import registry as syntax_registry

            idx = self.require_index()
            if idx.parse_result is None:
                return CodingToolSet(codec=self.track.codec, tools=())
            backend = syntax_registry.get(self.track.codec)
            self._tools = backend.analyze_tools(idx.parse_result)
        return self._tools

    def _vvc_identity_error(self, decode_order):
        if self.es.codec != 'vvc':
            return None
        idx = self.index
        if idx is None:
            return 'VVC 图像索引尚未建立'
        entry = idx.entry(decode_order)
        if entry is None:
            return 'VVC 帧号超出索引范围'
        identity = entry.picture_identity
        if (identity is None or identity.status != 'derived' or identity.poc != entry.poc or
                identity.decode_order != decode_order or entry.decode_order != decode_order or entry.poc is None or
                entry.nal_indices != (identity.nal_index,) or identity.layer_id != 0 or entry.display_order is None):
            return 'VVC 图像身份不可用：' + (identity.reason_zh if identity is not None else '旧索引没有身份核验记录')
        try:
            stat = self.es.data_path.stat()
            stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        except OSError:
            return 'VVC 索引快照已不可用，请重新打开输入'
        if stamp != idx.source_stamp:
            return 'VVC 分析输入已变化，请重新打开码流以重建索引'
        return None

    def _validate_vvc_blocks(self, result, decode_order):
        if self.es.codec == 'vvc' and result.ok:
            entry = self.require_index().entry(decode_order)
            if result.source != SourceKind.VTM_TRACE or result.poc != entry.poc or result.frame_decode_order != decode_order:
                return BlockInfoSet.unavailable(decode_order,AvailabilityState.UNAVAILABLE_DECODE_FAILED,
                    'VVC 原生块的来源、解码序号或完整 POC 与索引不一致，已拒绝关联')
        return result

    # ------------------------------------------------------------ 帧

    @session_operation
    def entry(self, decode_order: int) -> FrameIndexEntry | None:
        return self.require_index().entry(decode_order)

    @session_operation
    @_serialized("_pixel_lock")
    def frame(
        self, decode_order: int, *, cancel: CancelToken | None = None
    ) -> DecodedFrame:
        """取解码帧（按需解码 + 缓存，章程 VI.2）。"""
        identity_error = self._vvc_identity_error(decode_order)
        if identity_error:
            return DecodedFrame.failed(decode_order,identity_error,state=AvailabilityState.UNAVAILABLE_UNSUPPORTED)
        cached = self._frame_cache.get(decode_order)
        if cached is not None:
            return cached

        idx = self.require_index()
        entry = idx.entry(decode_order)
        if entry is None:
            return DecodedFrame.failed(
                decode_order,
                f"帧号超出范围（0–{idx.frame_count - 1}）",
                state=AvailabilityState.UNAVAILABLE_UNSUPPORTED,
            )

        width, height = self._dimensions(entry)
        if width is None or height is None:
            return DecodedFrame.failed(
                decode_order, "无法确定图像尺寸（参数集缺失）"
            )

        from video_analyzer.adapters.backend import pixel_frame_bytes
        from video_analyzer.core.frame_locator import MAX_BATCH_BYTES
        pix_fmt = self._pix_fmt(entry)
        estimated_bytes = pixel_frame_bytes(pix_fmt, width, height)
        budget = min(MAX_BATCH_BYTES, self._frame_cache.max_bytes or MAX_BATCH_BYTES)
        batch = max(1, min(self.config.decode.batch_frames,
                           self._frame_cache.max_items, budget // max(1, estimated_bytes)))
        output_order = entry.display_order
        if output_order is None:
            if not idx.is_light:
                return DecodedFrame.failed(decode_order, "无法确定该访问单元的显示顺序，不能匹配像素与块信息")
            # Light browsing exposes output ordinals until full analysis is requested.
            output_order = decode_order
        start = max(0, output_order - batch // 2)
        # Return as soon as the requested output exists. Decoding the forward
        # half of a batch delayed the first picture (and every cold seek) by up
        # to 15 unrelated pictures. The persistent decoder continues next time.
        count = output_order - start + 1
        from video_analyzer.adapters.backend import create_pixel_decoder
        if self._pixel_decoder is None:
            self._pixel_decoder = create_pixel_decoder(self.es.data_path)
        position = getattr(self._pixel_decoder, 'position', None)
        if position is not None and start < position <= output_order:
            # Earlier outputs already passed through this decoder. Do not rewind
            # merely to refill the backward half of the prefetch window.
            start = position
            count = output_order - start + 1
        frames = self._pixel_decoder.decode_range(
            start_frame=start, count=count, width=width, height=height,
            pix_fmt=pix_fmt, cancel=cancel,
        )
        requested = None
        for frame in frames:
            owner = (idx.entry(frame.decode_order) if idx.is_light
                     else idx.by_display_order(frame.decode_order))
            if owner is None:
                continue
            frame = frame.model_copy(update={'decode_order': owner.decode_order})
            if self.es.codec == 'vvc' and frame.ok and (frame.width, frame.height) != (width, height):
                frame = DecodedFrame.failed(owner.decode_order,
                    'VVC 解码输出尺寸与已核对的显示窗口不一致，已拒绝关联')
            if owner.decode_order == decode_order:
                requested = frame
            self._frame_cache.put(owner.decode_order, frame)
        return (self._frame_cache.get(decode_order) or requested
                or DecodedFrame.failed(decode_order, "解码未产出该帧"))

    @session_operation
    def _dimensions(self, entry: FrameIndexEntry) -> tuple[int | None, int | None]:
        """从该帧引用的参数集版本取显示尺寸 —— 不是用轨道信息。

        VVC 固定右/下裁剪使用可见尺寸，编码块坐标仍保留原点。

        分辨率中途变化的流里，轨道信息只反映首个 SPS。
        """
        idx = self.require_index()
        geometry = self._vvc_geometry(entry)
        if geometry is not None:
            return geometry.width, geometry.height
        if idx.parse_result and entry.sps_ref:
            sps = idx.parse_result.store.sps_versions.get(entry.sps_ref)
            if sps is not None:
                return sps.width, sps.height
        return self.track.width, self.track.height

    def _vvc_geometry(self, entry):
        if self.es.codec != 'vvc' or self.index is None or self.index.parse_result is None:
            return None
        store = self.index.parse_result.store
        sps = store.sps_versions.get(entry.sps_ref)
        pps = store.pps_versions.get(entry.pps_ref)
        if sps is None or pps is None:
            return None
        from video_analyzer.core.vvc_geometry import resolve_vvc_geometry
        return resolve_vvc_geometry(sps, pps)

    def parameter_sets_for_frame(self, entry):
        if entry is None or self.index is None or self.index.parse_result is None:
            return ()
        store = getattr(self.index.parse_result, 'store', None)
        association = entry.timestamp_association
        refs = [('vps', association.vps_ref if association else None),
                ('sps', entry.sps_ref), ('pps', entry.pps_ref)]
        if entry.sps_ref and refs[0][1] is None and entry.nal_indices:
            sps = getattr(store, 'sps_versions', {}).get(entry.sps_ref)
            vps_id = getattr(sps, 'sps_video_parameter_set_id', None)
            candidates = [(ordinal, key) for key, ordinal in getattr(store, 'vps_nal_index', {}).items()
                          if key[0] == vps_id and ordinal < entry.nal_indices[0]]
            if candidates:
                refs[0] = ('vps', max(candidates)[1])
        result = []
        for kind, key in refs:
            if key is not None:
                obj = getattr(store, kind + '_versions', {}).get(key)
                ordinal = getattr(store, kind + '_nal_index', {}).get(key)
                if obj is not None:
                    from video_analyzer.syntax.registry import get

                    label = get(self.es.codec).sps_label if kind == 'sps' else kind.upper()
                    result.append((label, key, ordinal, getattr(obj, 'root', None)))
        return tuple(result)

    @session_operation
    def coding_unit_at(self, decode_order: int, x: int, y: int) -> tuple[str, int, int, int] | None:
        """Return the containing CTU, superblock or macroblock in coded coordinates."""
        from video_analyzer.syntax.registry import get

        unit = get(self.es.codec).coding_unit
        if unit is None:
            return None
        name, size = unit
        if isinstance(size, str):
            index = self.index
            entry = index.entry(decode_order) if index is not None else None
            parsed = index.parse_result if index is not None else None
            if parsed is None or entry is None or entry.sps_ref is None:
                return None
            sps = parsed.store.sps_versions.get(entry.sps_ref)
            size = getattr(sps, size, None)
            if not size:
                return None
        return name, x // size * size, y // size * size, size

    @session_operation
    def _pix_fmt(self, entry: FrameIndexEntry) -> str:
        idx = self.require_index()
        if idx.parse_result and entry.sps_ref:
            sps = idx.parse_result.store.sps_versions.get(entry.sps_ref)
            if sps is not None:
                from video_analyzer.core.video_format import VideoFormatDescriptor

                return VideoFormatDescriptor.from_parameter_set(
                    self.track.codec, sps
                ).pixel_format
        return self.track.pixel_format or "yuv420p"

    @session_operation
    def gop_range(self, decode_order: int) -> tuple[int, int]:
        return gop_of(self.require_index(), decode_order)

    # ------------------------------------------------------------ 逐块

    @session_operation
    @_serialized("_provider_lock")
    def blocks(
        self, decode_order: int, *, cancel: CancelToken | None = None
    ) -> BlockInfoSet:
        """取逐块数据（按需 + 缓存）。

        不可用时返回 unavailable 的 BlockInfoSet 而非抛异常 ——
        「这一帧拿不到逐块数据」是正常状态（FR-031、章程 I.1）。
        """
        profile = dict(frame=decode_order, provider_lock_wait_s=self._last_block_lock_wait, completed=False)
        self._last_block_profile = profile
        started = perf_counter()
        identity_error = self._vvc_identity_error(decode_order)
        if identity_error:
            return BlockInfoSet.unavailable(decode_order,AvailabilityState.UNAVAILABLE_UNSUPPORTED,identity_error)
        if self.require_index().is_light:
            return BlockInfoSet.unavailable(decode_order,
                AvailabilityState.UNAVAILABLE_NOT_LOADED,
                '当前为轻量浏览，需建立完整帧映射后才能匹配块信息')
        cached = self._block_cache.get(decode_order)
        if cached is not None:
            self._last_block_profile = dict(profile, completed=True, mode='session_memory_cache',
                                            elapsed_s=perf_counter()-started)
            return self._validate_vvc_blocks(cached,decode_order)

        provider = self._block_provider()
        if provider is None:
            result = BlockInfoSet.unavailable(
                decode_order,
                AvailabilityState.UNAVAILABLE_TOOL_MISSING,
                "未配置当前编码的块统计后端，请查看能力检测",
            )
        else:
            number = self._block_output_order(provider, decode_order)
            if number is None:
                return BlockInfoSet.unavailable(decode_order,
                    AvailabilityState.UNAVAILABLE_NOT_LOADED, '无法确定显示顺序，块数据不能与图像匹配')
            cancellable = getattr(provider, 'get_blocks_cancellable', None)
            result = (cancellable(self.es, number, cancel=cancel)
                      if cancellable is not None and cancel is not None
                      else provider.get_blocks(self.es, number))
            extracted = perf_counter()
            if result.dpb is not None:
                entry = self.index.entry(decode_order)
                current = tuple(row for row in result.dpb if row.current and row.intact)
                if entry is None or entry.poc is None or len(current) != 1 or current[0].poc != entry.poc:
                    result = result.model_copy(update={'dpb': None})
            result = self._validate_vvc_blocks(result,decode_order)
            result = result.model_copy(update={'frame_decode_order': decode_order})
            result = self._enrich_blocks(result, decode_order)
            self._last_block_profile = dict(profile, provider=type(provider).__name__,
                extraction_s=extracted-started, enrich_s=perf_counter()-extracted,
                native=dict(getattr(provider, 'last_execution', {})))

        if cancel is not None:
            cancel.raise_if_cancelled()
        self._block_cache.put(decode_order, result)
        self._last_block_profile = dict(self._last_block_profile, completed=True,
            elapsed_s=perf_counter()-started, block_count=len(result.blocks), availability=result.availability.value)
        return result

    @session_operation
    @_serialized("_provider_lock")
    def blocks_for_overlay(
        self, decode_order: int, kind: OverlayKind, *, cancel=None
    ) -> BlockInfoSet:
        """取适合该叠加层的逐块数据。

        多数叠加层用 `blocks()` 即可。两个 VVC 特有的叠加层不同：

        * **GPM / 仿射** —— 数据只在 VTM 的 `_ALL` 通道输出，
          需 provider 的 `get_geometry`（会触发一次额外解码）
        * **色度树** —— 由 `chroma_blocks()` 单独取

        **按能力而非按 codec 判断**（用 `hasattr`）——
        `core/` 不该写 `if codec == "vvc"`，那会让每加一个标准
        就改一次 core（SC-204/206 度量的正是这一点）。
        """
        identity_error = self._vvc_identity_error(decode_order)
        if identity_error:
            return BlockInfoSet.unavailable(decode_order,AvailabilityState.UNAVAILABLE_UNSUPPORTED,identity_error)
        if kind in (OverlayKind.GEO_PARTITION, OverlayKind.AFFINE_CONTROL):
            provider = self._block_provider()
            getter = getattr(provider, "get_geometry", None)
            if getter is None:
                return BlockInfoSet.unavailable(
                    decode_order,
                    AvailabilityState.UNAVAILABLE_TOOL_MISSING,
                    "该编码标准无几何划分/仿射数据",
                )
            cancellable = getattr(provider, 'get_geometry_cancellable', None)
            result = (cancellable(self.es, decode_order, cancel=cancel)
                      if cancellable is not None and cancel is not None else getter(self.es, decode_order))
            return self._validate_vvc_blocks(result,decode_order)
        return self.blocks(decode_order, cancel=cancel)

    @session_operation
    @_serialized("_provider_lock")
    def chroma_blocks(self, decode_order: int, *, cancel=None) -> BlockInfoSet:
        """取色度树的逐块数据（VVC 双树特有，P7 的分量切换用）。

        与 `blocks()` 并列而非加参数：其余三个标准没有独立的色度树，
        给 `blocks()` 加一个恒为 None 的分量参数会污染通用接口。
        provider 不支持时如实返回 unavailable。
        """
        identity_error = self._vvc_identity_error(decode_order)
        if identity_error:
            return BlockInfoSet.unavailable(decode_order,AvailabilityState.UNAVAILABLE_UNSUPPORTED,identity_error)
        provider = self._block_provider()
        getter = getattr(provider, "get_chroma_blocks", None)
        if getter is None:
            return BlockInfoSet.unavailable(
                decode_order,
                AvailabilityState.UNAVAILABLE_TOOL_MISSING,
                "该编码标准无独立的色度划分树",
            )
        cancellable = getattr(provider, 'get_chroma_blocks_cancellable', None)
        result = (cancellable(self.es, decode_order, cancel=cancel)
                  if cancellable is not None and cancel is not None else getter(self.es, decode_order))
        return self._validate_vvc_blocks(result,decode_order)

    def _block_output_order(self, provider, decode_order):
        if getattr(provider, 'frame_order', 'decode') == 'display':
            entry = self.require_index().entry(decode_order)
            return entry.display_order if entry is not None else None
        return decode_order

    def _block_provider(self):
        """按 codec 选逐块数据来源。

        H.264 走 FFmpeg side data（子进程 + PyAV），
        HEVC 走 libde265（进程内 C API），AV1 走 libaom inspect（子进程 JSON），
        VVC 走 VTM 的 VTMBMS trace（子进程文本）—— 四种形态完全不同
        但满足同一协议（v0.2 SC-206 的检验点，v0.4 第三次检验）。
        """
        if self._blocks_provider is not None:
            return self._blocks_provider

        codec = self.track.codec
        if codec == "hevc":
            from video_analyzer.adapters.libde265.blockdata import (
                Libde265BlockDataProvider,
            )

            self._blocks_provider = Libde265BlockDataProvider(self.es.data_path)
            return self._blocks_provider

        if codec == "av1":
            from video_analyzer.adapters.libaom.blockdata import (
                LibaomBlockDataProvider,
            )

            # OBU→IVF 封装需要尺寸 —— 从序列头取（章程 I.1：不猜）
            width = height = None
            if self.index and self.index.parse_result:
                headers = getattr(
                    self.index.parse_result, "sequence_headers", None
                )
                if headers:
                    width, height = headers[0].width, headers[0].height
            self._blocks_provider = LibaomBlockDataProvider(
                self.es.data_path, width=width, height=height
            )
            return self._blocks_provider

        if codec == "vvc":
            from video_analyzer.adapters.vtm.blockdata import (
                VtmBlockDataProvider,
            )

            from video_analyzer.adapters.vtm.access import IdrAccessPlan
            self._blocks_provider = VtmBlockDataProvider(self.es.data_path,
                access_plan=IdrAccessPlan.from_index(self.index))
            return self._blocks_provider

        from video_analyzer.adapters.ffmpeg.blockdata import (
            FfmpegBlockDataProvider,
        )

        self._blocks_provider = FfmpegBlockDataProvider(self.es.data_path)
        return self._blocks_provider

    def _enrich_blocks(self, blocks: BlockInfoSet, decode_order: int) -> BlockInfoSet:
        """补充逐块来源拿不到但语法层已知的信息。

        目前只有 slice_index，且**只有 H.264 需要**：
        FFmpeg side data 不含切片归属，须从 slice header 的
        first_mb_in_slice 推导。

        HEVC 不走这条路 —— libde265 的 ctb_slice_index 直接给出切片归属，
        比从语法层推导更可靠（它是解码器的内部状态）。
        """
        if not blocks.ok or self.index is None:
            return blocks
        if self.track.codec != "h264":
            return blocks
        entry = self.index.entry(decode_order)
        if entry is None or entry.slice_count <= 1:
            return blocks

        idx = self.require_index()
        if idx.parse_result is None:
            return blocks
        starts = sorted(
            s.header.first_mb_in_slice
            for s in idx.parse_result.slices
            if s.nal_index in entry.nal_indices
        )
        if len(starts) <= 1:
            return blocks

        mb_w = blocks.mb_width or 0
        if not mb_w:
            return blocks

        import bisect

        enriched = tuple(
            b.model_copy(
                update={
                    "slice_index": bisect.bisect_right(
                        starts, (b.y // 16) * mb_w + (b.x // 16)
                    )
                    - 1
                }
            )
            for b in blocks.blocks
        )
        return blocks.model_copy(update={"blocks": enriched})

    @session_operation
    def overlay(
        self, decode_order: int, kind, *, opacity: float = 0.6
    ):
        """构造指定叠加层（FR-027）。"""
        from video_analyzer.core.overlay_builder import build_overlay

        return build_overlay(kind, self.blocks(decode_order), opacity=opacity)

    # ------------------------------------------------------------ 诊断

    @session_operation
    def cached_frame(self, frame_no: int):
        """Non-blocking presentation lookup; never starts decoding."""
        if self._vvc_identity_error(frame_no):
            return None
        return self._frame_cache.peek(frame_no)

    @session_operation
    def cached_blocks(self, frame_no: int):
        """Non-blocking luma lookup; chroma snapshots are held by the presenter."""
        if self._vvc_identity_error(frame_no):
            return None
        result = self._block_cache.peek(frame_no)
        return self._validate_vvc_blocks(result,frame_no) if result is not None else None

    @session_operation
    def stage_cache_status_zh(self, number):
        last = self._stage_last
        if last.get('frame') != number:
            return '首次采集需读取目标帧之前的参考画面，可随时取消。'
        if last.get('origin') == 'memory':
            return '来自内存缓存 · 复用此前核对通过的阶段平面'
        if last.get('origin') == 'disk':
            return '来自磁盘缓存 · 本次已重新核对 ALF 与最终像素'
        endpoint = last.get('endpoint')
        if endpoint:
            return (f"原生采集在 D{endpoint['frame']} / POC {endpoint['poc']} 完成后停止 · "
                    f"本次完成 {endpoint['completed_frames']} 帧")
        return '旧后端已采集完整码流 · 更新阶段后端后可在目标帧停止'

    @session_operation
    def cache_summary_zh(self) -> str:
        return (
            f"帧缓存 {len(self._frame_cache)} 项 / "
            f"{self._frame_cache.current_bytes / 1024 / 1024:.0f} MB，"
            f"{self._frame_cache.stats.summary_zh()}；"
            f"块缓存 {len(self._block_cache)} 项 / "
            f"{self._block_cache.current_bytes / 1024 / 1024:.0f} MB，"
            f"{self._block_cache.stats.summary_zh()}；"
            f"阶段缓存 {len(self._stage_cache)} 项 / "
            f"{self._stage_cache.current_bytes / 1024 / 1024:.0f} MB，"
            f"{self._stage_cache.stats.summary_zh()}；"
            f"阶段磁盘命中 {self._stage_metrics['disk_hits']} / 写入 {self._stage_metrics['writes']} / "
            f"原生采集 {self._stage_metrics['captures']}"
        )

    @session_operation
    @_serialized("_stage_lock")
    @_serialized("_pixel_lock")
    @_serialized("_provider_lock")
    def clear_caches(self) -> None:
        self._clear_caches()

    def _clear_caches(self) -> None:
        errors = []
        if self._pixel_decoder is not None:
            try:
                self._pixel_decoder.close()
                self._pixel_decoder = None
            except Exception as exc:errors.append(exc)
        self._frame_cache.clear()
        self._block_cache.clear()
        self._stage_cache.clear()
        # provider 的二级缓存与常驻解码器也要放 —— 否则 session 清了
        # 缓存而 provider 仍握着文件句柄与解码器状态（v0.6）。
        # 按能力调用：只有需要常驻解码器的 provider 才有 close()。
        provider = self._blocks_provider
        for name in ("clear_caches", "close"):
            fn = getattr(provider, name, None)
            if fn is not None:
                try:fn()
                except Exception as exc:errors.append(exc)
        if errors:raise ExceptionGroup('释放会话解码资源失败，可重试关闭', errors)
