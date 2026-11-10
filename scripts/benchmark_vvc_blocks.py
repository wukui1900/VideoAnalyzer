#!/usr/bin/env python3
"""Measure VVC requested-frame blocks, with an isolated persistent cache.

Numbers are native decode ordinals, not POCs. No OS cache flush or GUI/GPU claim.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import tempfile
from time import perf_counter

from video_analyzer.core.session import AnalysisSession
from video_analyzer.adapters.vtm import readiness


@contextmanager
def isolated_cache(root):
    name = 'VIDEO_ANALYZER_TRACE_CACHE_DIR'
    previous = os.environ.get(name)
    os.environ[name] = str(root)
    try:
        yield
    finally:
        if previous is None:os.environ.pop(name, None)
        else:os.environ[name] = previous


def benchmark(source, frames, *, mode='incremental'):
    from video_analyzer.adapters.vtm.blockdata import find_decoder
    decoder = find_decoder()
    original = readiness.supports_block_session
    rows = []
    report = dict(source=str(source.resolve()), platform=platform.platform(), python=platform.python_version(),
        decoder=str(decoder.resolve()), mode=mode, frames=rows, cache='isolated_empty_before_session',
        note='Decode ordinals; OS caches not flushed. Includes Session enrichment, excludes rendering and GUI queues.')
    from video_analyzer.adapters.vtm.trace_store import fingerprint
    report.update(source_sha256=fingerprint(source), decoder_sha256=fingerprint(decoder))
    try:
        if mode == 'legacy-stop':readiness.supports_block_session = lambda *a, **kw:False
        with tempfile.TemporaryDirectory(prefix='va-block-benchmark-') as owned:
            with isolated_cache(Path(owned)/'cache'):
                session = AnalysisSession.open(source, es_out=Path(owned)/'video.266')
                try:
                    session.build_index()
                    if session.track.codec != 'vvc':raise ValueError('This benchmark requires VVC input')
                    if session.index.is_light:session.ensure_full_index()
                    report['frame_count'] = session.frame_count
                    report['incremental_backend'] = original(decoder)
                    for number in frames:
                        if not 0 <= number < session.frame_count:raise ValueError(f'Frame {number} out of range')
                        started = perf_counter()
                        result = session.blocks(number)
                        rows.append(dict(frame=number, poc=result.poc, elapsed_s=perf_counter()-started,
                            ok=result.ok, reason=result.unavailable_reason_zh,
                            profile=dict(session._last_block_profile)))
                finally:
                    session.clear_caches()
    finally:
        readiness.supports_block_session = original
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--frames', default='0,1,2,3,1')
    parser.add_argument('--mode', choices=('incremental', 'legacy-stop'), default='incremental')
    parser.add_argument('--out', type=Path, default=Path('artifacts/vvc-blocks.json'))
    args = parser.parse_args()
    try:
        frames = [int(number) for number in args.frames.split(',')]
        report = benchmark(args.source, frames, mode=args.mode)
    except (ValueError, OSError) as exc:parser.error(str(exc))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(args.out)
    return 0 if all(row['ok'] for row in report['frames']) else 1


if __name__ == '__main__':raise SystemExit(main())
