#!/usr/bin/env python3
"""Repeatable test profiles with JUnit outcomes and host metadata.

Uses the active Python environment. Missing regression prerequisites fail early;
optional suites retain pytest's skipped/failed outcomes in the result artifact.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    'core': ['tests/unit', 'tests/contract', 'tests/integration/test_import_boundaries.py'],
    'gui': ['tests/gui', '-m', 'not serial'],
    'vvc-native': ['tests/native/test_vvc_samples.py', 'tests/native/test_vvc_stages.py', 'tests/native/test_vvc_stage_cache.py', 'tests/gui/test_native_stage_workflow.py', 'tests/gui/test_p0_workflow.py', 'tests/gui/test_stage_comparison.py', 'tests/gui/test_syntax_search_workflow.py', 'tests/gui/test_vvc_native_media.py'],
    'regression': ['tests/unit/test_video_format.py', 'tests/unit/test_presentation.py',
                   'tests/unit/test_high_depth_pixels.py', 'tests/unit/test_vtm_cancellation.py',
                   'tests/unit/test_trace_store.py', 'tests/integration/test_sequential_pixels.py',
                   'tests/integration/test_vtm_disk_cache.py', 'tests/integration/test_frame_alignment.py',
                   'tests/unit/test_native_paths.py', 'tests/gui/test_real_block_interaction.py',
                   'tests/gui/test_light_analysis_upgrade.py',
                   'tests/integration/test_pixel_readiness.py', 'tests/gui/test_request_ownership.py',
                   'tests/gui/test_worker_coalescing.py', 'tests/gui/test_vvc_window_readiness.py',
                   'tests/gui/test_overlay_compositing.py', 'tests/gui/test_quick_frontend.py',
                   'tests/integration/test_vvc_blockdata.py'],
    'hevc': ['tests/unit/test_native_paths.py', 'tests/unit/test_hevc_build_command.py',
             'tests/integration/test_hevc_blockdata.py', 'tests/gui/test_hevc_workflow.py',
             'tests/integration/test_frame_alignment.py::test_pixels_use_display_position_but_keep_access_unit_identity[hevc_basic.mp4]'],
    'full': ['tests'],
    'performance': ['tests/gui/test_overlay_perf.py', '--serial'],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=PROFILES, default='regression')
    parser.add_argument('--report-dir', type=Path, default=ROOT / 'artifacts' / 'checks')
    args = parser.parse_args()
    if args.profile == 'vvc-native':
        from video_analyzer.adapters.vtm.blockdata import available
        base = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES', ROOT / 'vendor/vvc-samples'))
        samples = json.loads((ROOT / 'scripts/data/vvc-samples.json').read_text())['samples']
        missing = [s['name'] for s in samples if not (base / s['name'] / (s['name'] + '.bit')).is_file()]
        if missing or not available():
            parser.error(f'Native VVC gate requires downloaded samples and tracing VTM. Missing: {missing}; VTM: {available()}')
    if args.profile == 'regression':
        needed = ['basic.mp4', 'hevc_basic.mp4', 'av1_basic.ivf', 'vvc_ibc_off.266', 'basic.h264', 'hevc_basic.h265']
        missing = [name for name in needed if not (ROOT / 'tests' / 'fixtures' / name).is_file()]
        from video_analyzer.adapters.vtm.blockdata import available
        if missing or not available():
            parser.error(f'Regression requires four-codec fixtures and tracing VTM. Missing fixtures: {missing}; VTM: {available()}')
    if args.profile == 'hevc':
        from video_analyzer.adapters.libde265 import bindings
        missing = [name for name in ('hevc_basic.mp4', 'hevc_basic.h265')
                   if not (ROOT / 'tests' / 'fixtures' / name).is_file()]
        if missing or not bindings.available() or not bindings.qp_export_available():
            parser.error(f'HEVC gate requires generated HEVC fixtures and libde265 internal+QP. Missing fixtures: {missing}. Run python scripts/build_libde265.py first.')
    reports = args.report_dir.resolve()
    reports.mkdir(parents=True, exist_ok=True)
    junit = reports / f'{args.profile}.xml'
    junit.unlink(missing_ok=True)
    command = [sys.executable, '-m', 'pytest', *PROFILES[args.profile], '-q', f'--junitxml={junit}']
    env = os.environ.copy()
    env.setdefault('QT_QPA_PLATFORM', 'offscreen')
    env.setdefault('QT_QUICK_BACKEND', 'software')
    started = time.monotonic()
    result = subprocess.run(command, cwd=ROOT, env=env, check=False)
    versions = {}
    for name in ('PySide6', 'av', 'numpy', 'pytest'):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    summary = dict(profile=args.profile, command=command, exit_code=result.returncode,
                   seconds=round(time.monotonic() - started, 3), platform=platform.platform(),
                   python=platform.python_version(), versions=versions,
                   qt_platform=env.get('QT_QPA_PLATFORM'), quick_backend=env.get('QT_QUICK_BACKEND'),
                   note='Offscreen/software results do not establish Windows GPU performance.')
    if junit.exists():
        cases = ET.parse(junit).findall('.//testcase')
        counts = {'executed_cases': len(cases), 'passed': 0, 'failed': 0, 'errors': 0, 'skipped': 0, 'expected_failures': 0}
        for case in cases:
            outcome = ('failed' if case.find('failure') is not None else
                       'errors' if case.find('error') is not None else
                       'expected_failures' if case.find('skipped') is not None and case.find('skipped').get('type') == 'pytest.xfail' else
                       'skipped' if case.find('skipped') is not None else 'passed')
            counts[outcome] += 1
        summary['outcomes'] = counts
        if args.profile in ('regression', 'hevc', 'vvc-native') and (counts['skipped'] or counts['expected_failures']):
            summary['exit_code'] = 1
        if not cases and result.returncode == 0:
            summary['exit_code'] = 5
    (reports / f'{args.profile}.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary['exit_code']


if __name__ == '__main__':
    raise SystemExit(main())
