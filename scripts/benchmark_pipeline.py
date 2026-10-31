#!/usr/bin/env python3
"""Measure analysis stages, not GUI/GPU frame time. Does not purge OS caches."""
import argparse
import importlib.metadata
import json
from pathlib import Path
import platform
import statistics
import time

from video_analyzer.core.session import AnalysisSession


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--iterations', type=int, default=5)
    parser.add_argument('--blocks', action='store_true', help='Also measure potentially full-stream block analysis')
    parser.add_argument('--output', type=Path, default=Path('artifacts/pipeline.json'))
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error('--iterations must be positive')
    results = []
    for _ in range(args.iterations):
        session = None
        row = {}
        try:
            started = time.perf_counter()
            session = AnalysisSession.open(args.input)
            row['open_s'] = time.perf_counter() - started
            started = time.perf_counter()
            session.build_index()
            row['index_s'] = time.perf_counter() - started
            started = time.perf_counter()
            frame = session.frame(0)
            row['frame_s'] = time.perf_counter() - started
            row['pixels_ok'] = frame.ok
            row['pixel_error'] = frame.error_zh
            if args.blocks:
                started = time.perf_counter()
                blocks = session.blocks(0)
                row['blocks_s'] = time.perf_counter() - started
                row['blocks_ok'] = blocks.ok
                row['block_reason'] = blocks.unavailable_reason_zh
                row['block_count'] = len(blocks.blocks)
        finally:
            if session is not None:
                session.clear_caches()
        results.append(row)
    report = dict(platform=platform.platform(), python=platform.python_version(),
                  qt=importlib.metadata.version('PySide6'), input=str(args.input),
                  file_bytes=args.input.stat().st_size, iterations=results,
                  note='New session per sample; OS caches not purged; persistent block cache may warm between samples. No GUI/GPU latency claim.')
    report['timings'] = {name: {'median_s': statistics.median(r[name] for r in results),
                               'max_s': max(r[name] for r in results)}
                         for name in results[0] if name.endswith('_s')}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(r['pixels_ok'] and r.get('blocks_ok', True) for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
