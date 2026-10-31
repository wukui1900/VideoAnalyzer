#!/usr/bin/env python3
"""Build the pinned HEVC internal backend with CB/PB/QP exports.

Windows: run from an x64 Visual Studio developer terminal with Git, CMake and
Python installed. No downloaded DLL is trusted in place of the pinned source.
"""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'https://github.com/ChristianFeldmann/libde265.git'
COMMIT = '26b3b253aa74e8057f8ac3e6697cb7ef41e2e21c'


def run(argv, cwd=None, capture=False, check=True):
    return subprocess.run([str(a) for a in argv], cwd=cwd, text=True,
                          capture_output=capture, check=check)


def build_command(build, jobs, system=None):
    # The pinned CMake project names the target differently on non-UNIX hosts.
    target = 'libde265' if (system or platform.system()) == 'Windows' else 'de265'
    return ['cmake', '--build', build, '--config', 'Release', '--target', target, '--parallel', jobs]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dest', type=Path, default=ROOT / 'vendor' / 'libde265')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 2))
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    for tool in ('git', 'cmake'):
        if shutil.which(tool) is None:
            parser.error(f'{tool} must be installed and on PATH')
    dest = args.dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    source = dest / 'src'
    if not source.exists():
        run(['git', 'clone', '--depth', '1', '--branch', 'internal', REPOSITORY, source])
        if run(['git', 'rev-parse', 'HEAD'], source, True).stdout.strip() != COMMIT:
            run(['git', 'fetch', '--depth', '1', 'origin', COMMIT], source)
            run(['git', 'checkout', '--detach', COMMIT], source)
    if run(['git', 'rev-parse', 'HEAD'], source, True).stdout.strip() != COMMIT:
        parser.error('Existing dependency checkout has a different HEAD; use a fresh --dest to preserve local work')
    patch = ROOT / 'packaging' / 'patches' / 'libde265-export-qp.patch'
    applicable = run(['git', 'apply', '--check', patch], source, True, False)
    if applicable.returncode == 0:
        run(['git', 'apply', patch], source)
    elif run(['git', 'apply', '--reverse', '--check', patch], source, True, False).returncode != 0:
        parser.error('QP patch does not apply and is not already installed')
    build = dest / 'build'
    run(['cmake', '-S', source, '-B', build, '-DCMAKE_BUILD_TYPE=Release',
         '-DBUILD_SHARED_LIBS=ON', '-DCMAKE_POLICY_VERSION_MINIMUM=3.5'])
    run(build_command(build, args.jobs))
    names = {'Windows': ('de265.dll', 'libde265.dll'),
             'Darwin': ('libde265.dylib',), 'Linux': ('libde265.so',)}[platform.system()]
    found = next((p for name in names for p in build.rglob(name) if p.is_file()), None)
    if found is None:
        parser.error('Build finished but the shared library was not found')
    # Validate before replacing a working installation.
    sys.path.insert(0, str(ROOT / 'src'))
    from video_analyzer.adapters.libde265 import bindings
    library = bindings.load(found.resolve())
    if not library.has_qp_export:
        parser.error('Built backend lacks de265_internals_get_QP_info')
    installed = dest / names[0]
    descriptor, name = tempfile.mkstemp(prefix='backend-', suffix='.tmp', dir=dest)
    os.close(descriptor)
    staging = Path(name)
    try:
        shutil.copy2(found, staging)
        os.replace(staging, installed)
    finally:
        staging.unlink(missing_ok=True)
    library = bindings.load(installed)
    copying = source / 'COPYING'
    if copying.is_file():
        shutil.copy2(copying, dest / 'COPYING')
    print(f'Installed HEVC backend {library.version}: {installed}; internals + QP verified')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
