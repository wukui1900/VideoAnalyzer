"""Feature readiness is distinct from decoding success or codec recognition."""
from dataclasses import dataclass
from enum import Enum


class FeatureState(str, Enum):
    NOT_LOADED = 'not_loaded'
    PROBING = 'probing'
    NEED_INDEX = 'need_index'
    BACKEND_MISSING = 'backend_missing'
    BACKEND_INCOMPATIBLE = 'backend_incompatible'
    PROBE_FAILED = 'probe_failed'
    UNSUPPORTED = 'unsupported'
    READY = 'ready_unverified'
    VERIFIED = 'verified'
    DECODED = 'decoded'
    RUNNING = 'running'
    CANCELLED = 'cancelled'
    UNAVAILABLE = 'unavailable'


FEATURE_LABELS = {
    FeatureState.NOT_LOADED: '未加载', FeatureState.PROBING: '检查后端',
    FeatureState.NEED_INDEX: '需完整映射', FeatureState.BACKEND_MISSING: '后端缺失',
    FeatureState.BACKEND_INCOMPATIBLE: '后端需更新', FeatureState.PROBE_FAILED: '检查失败', FeatureState.UNSUPPORTED: '不支持',
    FeatureState.READY: '待逐帧验证', FeatureState.VERIFIED: '已核对', FeatureState.DECODED: '已解码',
    FeatureState.RUNNING: '采集中', FeatureState.CANCELLED: '已取消',
    FeatureState.UNAVAILABLE: '数据不可用',
}


@dataclass(frozen=True)
class FeatureStatus:
    state: FeatureState
    reason: str
    retry_allowed: bool = False

    @property
    def label(self):
        return FEATURE_LABELS[self.state]

    @property
    def can_request(self):
        return self.state in (FeatureState.READY, FeatureState.VERIFIED, FeatureState.DECODED) or (
            self.retry_allowed and self.state in (FeatureState.CANCELLED, FeatureState.UNAVAILABLE))
