"""Runtime readiness and result ownership for native stage sampling."""
from video_analyzer.core.features import stage_readiness
from video_analyzer.models.features import FeatureState as S, FeatureStatus
from video_analyzer.gui.workers import Worker


class CapabilitiesMixin:
    def _start_stage_probe(self):
        self._invalidate('stage_probe')
        self._stage_results = {}
        self._stage_backend = None
        from video_analyzer.adapters.registry import stage_probe_for
        probe_stage_backend=stage_probe_for(self.session.track.codec)
        if probe_stage_backend is None:
            return
        def ready(status):
            self._stage_backend = status
            self._sync_workbench()
            self._refresh_stage_comparison()
            if self.state.stage != 'final' and self._displayed_frame is None:
                self.goto_frame(self.state.current_frame)
        def failed(message):
            ready(FeatureStatus(S.PROBE_FAILED, f'阶段后端检查失败：{message}'))
        self._submit(Worker(probe_stage_backend), 'stage_probe', ready, failed=failed,
                     cancelled=lambda: ready(FeatureStatus(S.CANCELLED, '阶段后端检查已取消；重新打开码流可重试')))

    def _stage_status(self, stage):
        session = self.session
        if session is None:
            return stage_readiness(codec='', stage=stage)
        entry = session.index.entry(self.state.current_frame) if session.index else None
        result = getattr(self, '_stage_results', {}).get((id(session.index), self.state.current_frame, stage))
        return stage_readiness(codec=session.track.codec, stage=stage,
            width=session.track.width or 0, height=session.track.height or 0,
            light=getattr(session.index, 'is_light', True), poc=getattr(entry, 'poc', None),
            backend=getattr(self, '_stage_backend', None), result=result)

    def _record_stage_status(self, status):
        # Retain only current-frame evidence; it is not a stream-wide support claim.
        if self.session is not None:
            self._stage_results = {(id(self.session.index), self.state.current_frame, self.state.stage): status}
        self._sync_workbench()

    def _cancel_feature_capture(self):
        self._invalidate('frame')
        self._cancel_stage_frame()

    def _cancel_stage_frame(self):
        self._record_stage_status(FeatureStatus(S.CANCELLED, '当前帧采集已取消；可切换阶段重新请求', retry_allowed=True))
        self._flow_update('status', 'set_status', '采集已取消，可切换阶段重试')
        self.picture.clear()
        self.playback.pause()

    def _retry_stage_probe(self):
        self._start_stage_probe()
        self._sync_workbench()

    def _prepare_feature_index(self):
        self._analysis_cancelled = False
        self._request_full_analysis()

    def _analysis_status(self, kind=None):
        session = self.session
        if session is None:
            return FeatureStatus(S.NOT_LOADED, '请先打开码流')
        from video_analyzer.adapters.registry import block_capability
        cap=block_capability(session.track.codec,kind)
        registry = getattr(self, '_registry', None)
        info = registry.capabilities.get(cap) if registry is not None and cap else None
        if info is not None and not info.ok:
            return FeatureStatus(S.BACKEND_MISSING, info.reason_zh or '对应逐块后端未就绪；像素解码不代表块数据可用')
        if session.index is None or session.index.is_light:
            return FeatureStatus(S.NEED_INDEX, '选择分析模式后自动建立完整帧映射；可取消')
        observed = getattr(self, '_analysis_observation', None)
        signature = frozenset(self.state.overlays)
        if observed and observed[:2] == (self.state.current_frame, signature) and (kind is None or kind.value in signature):
            return observed[2]
        visible = getattr(self, '_visible_blocks', None)
        if visible is not None and not signature:
            return FeatureStatus(S.DECODED if visible.ok else S.UNAVAILABLE,
                f'已取得当前帧块信息，来源 {visible.source.value}' if visible.ok else visible.unavailable_reason_zh)
        return FeatureStatus(S.READY, '逐块字段将按需读取；缺失字段按未知显示，不推断为零')
