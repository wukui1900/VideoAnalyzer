"""Shared Widgets/Quick preparation pipeline, with no Qt dependency."""
from dataclasses import dataclass
from pathlib import Path
from video_analyzer.core.session import AnalysisSession
from video_analyzer.core.statistics import compute_statistics
from video_analyzer.core.timeline_metrics import rolling_bitrate


@dataclass(frozen=True)
class PreparedSession:
    session: AnalysisSession
    statistics: object
    tools: object
    bitrate: tuple[dict[int, int], str] | None = None


def prepare_session(path: Path, *, cancel):
    cancel.raise_if_cancelled()
    session = AnalysisSession.open(path, cancel=cancel)
    try:
        yield from session.iter_build_index(cancel=cancel)
        cancel.raise_if_cancelled()
        index = session.require_index()
        stats = compute_statistics(index, frame_rate=session.track.frame_rate)
        tools = None if index.is_light else session.tools()
        cancel.raise_if_cancelled()
        bitrate = rolling_bitrate(index.entries, session.track.frame_rate, cancel=cancel)
        return PreparedSession(session, stats, tools, bitrate)
    except BaseException as failure:
        try:session.close()
        except BaseException as cleanup_failure:
            raise BaseExceptionGroup('准备会话失败且资源未能清理', [failure, cleanup_failure]) from None
        raise


def prepare_full_analysis(session, *, cancel, progress=None):
    index = session.ensure_full_index(cancel=cancel, progress=progress)
    stats = compute_statistics(index, frame_rate=session.track.frame_rate)
    tools = session.tools()
    cancel.raise_if_cancelled()
    bitrate = rolling_bitrate(index.entries, session.track.frame_rate, cancel=cancel)
    return PreparedSession(session, stats, tools, bitrate)
