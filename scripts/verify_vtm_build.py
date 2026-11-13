#!/usr/bin/env python3
"""Verify the cached Windows VTM artifact against this checkout and live channels."""
import argparse
import hashlib
import json
from pathlib import Path

PINNED = 'ba166fd31acc050329d40012cd945b52023fdf57'
PATCHES = ('vtm-analysis-stages.patch','vtm-analysis-stop.patch','vtm-block-frame.patch','vtm-block-session.patch','vtm-idr-access.patch')
ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        while chunk := source.read(1024*1024):digest.update(chunk)
    return digest.hexdigest()


def verify_manifest(decoder, manifest, patch_root):
    if (manifest.get('schema_version') != '1.0' or manifest.get('source_commit') != PINNED or
            manifest.get('configuration') != 'Release' or manifest.get('tracing') is not True):
        raise ValueError('Unexpected VTM build source/configuration')
    if sha256(decoder) != manifest.get('decoder_sha256'):
        raise ValueError('DecoderApp SHA-256 differs from build manifest')
    patches = manifest.get('patches', [])
    if [p.get('name') for p in patches] != list(PATCHES):
        raise ValueError('Unexpected VTM patch sequence')
    if any(sha256(patch_root/p['name']) != p.get('sha256') for p in patches):
        raise ValueError('VTM patches differ from current checkout')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--decoder', type=Path, default=ROOT/'vendor/vtm/DecoderApp.exe')
    args = parser.parse_args()
    decoder = args.decoder.resolve()
    manifest = json.loads(decoder.with_name('build-manifest.json').read_text(encoding='utf-8-sig'))
    verify_manifest(decoder, manifest, ROOT/'packaging/patches')
    from video_analyzer.adapters.vtm import readiness
    if not readiness.supports_block_session(decoder) or not readiness.supports_stage_stop(decoder) or not readiness.supports_idr_access(decoder):
        raise ValueError('Live VTM channels do not support incremental blocks and complete target frames')
    print(f'Verified VTM-23.14, current patches, SHA-256 and live channels: {decoder}')
    return 0


if __name__ == '__main__':raise SystemExit(main())
