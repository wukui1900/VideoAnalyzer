"""Pure readiness policy. No subprocess work or GUI dependencies."""
from video_analyzer.models.features import FeatureState as S, FeatureStatus


def stage_readiness(*, codec, stage, width=0, height=0, light=False, poc=None,
                    backend=None, result=None):
    if not codec:
        return FeatureStatus(S.NOT_LOADED, '请先打开码流')
    if stage == 'final':
        return result or FeatureStatus(S.READY, '由像素解码器按需读取；打开画面不代表中间阶段或逐块后端可用')
    if codec != 'vvc':
        return FeatureStatus(S.UNSUPPORTED, '当前中间阶段只接入 VVC；此编码仍可使用最终画面及已有语法分析')
    if width > 4096 or height > 2160:
        return FeatureStatus(S.UNSUPPORTED, '中间阶段目前限宽 ≤4096、高 ≤2160')
    if backend is None:
        return FeatureStatus(S.PROBING, '正在检查 VTM 的真实阶段采集通道')
    if backend.state is not S.READY:
        return backend
    if light:
        return FeatureStatus(S.NEED_INDEX, '请先建立完整帧映射，再核对中间阶段的帧身份')
    if poc is None:
        return FeatureStatus(S.UNAVAILABLE, '当前帧没有可靠 POC，不能核对阶段身份')
    return result or FeatureStatus(S.READY, backend.reason + '；当前帧工具组合需通过覆盖、重建与最终像素校验')
