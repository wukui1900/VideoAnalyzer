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
PATCH_TARGETS = (
    'libde265/de265_internals.cc',
    'libde265/de265_internals.h',
    'libde265/image.h',
)


def run(argv, cwd=None, capture=False, check=True):
    return subprocess.run([str(a) for a in argv], cwd=cwd, text=True,
                          capture_output=capture, check=check)


def build_command(build, jobs, system=None):
    # The pinned CMake project names the target differently on non-UNIX hosts.
    target = 'libde265' if (system or platform.system()) == 'Windows' else 'de265'
    return ['cmake', '--build', build, '--config', 'Release', '--target', target, '--parallel', jobs]


def apply_qp_patch(source, patch, targets=PATCH_TARGETS):
    """Check/apply canonical LF copies; preserve source EOLs and local edits."""
    source, patch = Path(source), Path(patch)
    originals = {name: (source / name).read_bytes() for name in targets}
    with tempfile.TemporaryDirectory(prefix='va-qp-patch-') as directory:
        staging = Path(directory)
        normalized_patch = staging / 'qp.patch'
        normalized_patch.write_bytes(patch.read_bytes().replace(b'\r\n', b'\n'))
        for name, data in originals.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data.replace(b'\r\n', b'\n'))
        applicable = run(['git', 'apply', '--check', normalized_patch], staging, True, False)
        if applicable.returncode:
            reverse = run(['git', 'apply', '--reverse', '--check', normalized_patch],
                          staging, True, False)
            if reverse.returncode == 0:
                return 'already installed'
            raise RuntimeError(
                'QP patch conflicts with the dependency source; no source files were changed. '
                'Preserve local edits or use a fresh --dest.\n'
                f'Forward check:\n{applicable.stderr.strip()}\n'
                f'Reverse check:\n{reverse.stderr.strip()}'
            )
        run(['git', 'apply', normalized_patch], staging)
        updated = {}
        for name, original in originals.items():
            data = (staging / name).read_bytes()
            # Preserve consistently CRLF files; refuse mixed EOLs rather than
            # silently rewriting unrelated lines in a user-edited dependency.
            if b'\r\n' in original and b'\n' not in original.replace(b'\r\n', b''):
                data = data.replace(b'\n', b'\r\n')
            elif b'\r\n' in original:
                raise RuntimeError(f'Mixed line endings in {name}; no source files were changed')
            updated[name] = data
        # Do not overwrite a concurrent edit made while checks were running.
        if any((source / name).read_bytes() != original for name, original in originals.items()):
            raise RuntimeError('Dependency source changed during patch checks; no files were written')
        written = []
        try:
            for name, data in updated.items():
                written.append(name)
                (source / name).write_bytes(data)
        except OSError:
            for name in written:
                (source / name).write_bytes(originals[name])
            raise
        return 'applied'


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
        run(['git', '-c', 'core.autocrlf=false', 'clone', '--depth', '1', '--branch', 'internal', REPOSITORY, source])
        if run(['git', 'rev-parse', 'HEAD'], source, True).stdout.strip() != COMMIT:
            run(['git', 'fetch', '--depth', '1', 'origin', COMMIT], source)
            run(['git', 'checkout', '--detach', COMMIT], source)
    if run(['git', 'rev-parse', 'HEAD'], source, True).stdout.strip() != COMMIT:
        parser.error('Existing dependency checkout has a different HEAD; use a fresh --dest to preserve local work')
    patch = ROOT / 'packaging' / 'patches' / 'libde265-export-qp.patch'
    try:
        print(f'QP patch: {apply_qp_patch(source, patch)}', flush=True)
        dpb_patch = patch.with_name('libde265-export-dpb.patch')
        targets = (*PATCH_TARGETS, 'libde265/decctx.cc', 'libde265/image.cc')
        print(f'DPB patch: {apply_qp_patch(source, dpb_patch, targets)}', flush=True)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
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
    if not library.has_dpb_export:
        parser.error('Built backend lacks de265_internals_get_DPB_snapshot')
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
    print(f'Installed HEVC backend {library.version}: {installed}; internals + QP + DPB verified')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
