"""Probe registered stage channels, not just the presence of a DecoderApp binary."""
import re

from video_analyzer.adapters.ffmpeg.runner import run
from video_analyzer.adapters.vtm.blockdata import find_decoder, VtmUnavailable
from video_analyzer.models.cache import LruCache
from video_analyzer.models.features import FeatureState as S, FeatureStatus

_CACHE = LruCache(max_items=8)


def _probe(path=None, *, cancel=None):
    if cancel is not None:
        cancel.raise_if_cancelled()
    try:
        path = (path or find_decoder()).resolve()
        stat = path.stat()
    except (OSError, VtmUnavailable) as exc:
        return FeatureStatus(S.BACKEND_MISSING, f'未找到可用 VTM 阶段后端：{exc}'), set()
    key = (str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    # VTM lists channels before rejecting the intentionally absent input file (exit 1).
    result = run([str(path), '--TraceChannelsList'], cancel=cancel, timeout=5, check=False)
    if result.returncode not in (0, 1):
        return FeatureStatus(S.PROBE_FAILED, f'阶段后端检查异常退出：{result.returncode}'), set()
    text = result.stdout + result.stderr
    channels = set(re.findall(r'^D_[A-Z0-9_]+\s*$', text, flags=re.MULTILINE))
    channels = {channel.strip() for channel in channels}
    if not {'D_VA_STAGE', 'D_VA_SIGNALS'} <= channels:
        status = FeatureStatus(S.BACKEND_INCOMPATIBLE,
            '已找到 VTM，但缺少阶段采集通道；请运行 scripts/build_vtm.sh 更新分析后端')
    else:
        version = re.search(r'Decoder Version\s+([^\s]+)', text)
        stop = '支持目标帧完整停止' if 'D_VA_COMPLETE' in channels else '旧后端需解完整流，更新后可加速'
        status = FeatureStatus(S.READY, f'VTM {version.group(1) if version else "版本未标明"} 具备预测/残差与环路采集通道；{stop}；工具组合仍需逐帧核对')
    _CACHE.put(key, (status, channels))
    return status, channels


def probe_stage_backend(*, cancel=None):
    return _probe(cancel=cancel)[0]


def supports_stage_stop(decoder, *, cancel=None):
    status, channels = _probe(decoder, cancel=cancel)
    return status.state is S.READY and 'D_VA_COMPLETE' in channels


def supports_block_session(decoder, *, cancel=None):
    status, channels = _probe(decoder, cancel=cancel)
    return status.state is S.READY and 'D_VA_BLOCK_SESSION' in channels


def supports_idr_access(decoder, *, cancel=None):
    status, channels = _probe(decoder, cancel=cancel)
    return status.state is S.READY and {'D_VA_BLOCK_SESSION', 'D_VA_IDR_ACCESS'} <= channels
