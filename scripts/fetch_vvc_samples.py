#!/usr/bin/env python3
"""按需下载 ITU/JVET 原生 VVC 裸流；不在普通测试中访问网络。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / 'scripts' / 'data' / 'vvc-samples.json'
MAX_ARCHIVE_BYTES = 8 * 1024**2
MAX_EXPANDED_BYTES = 32 * 1024**2


def checked_members(archive, sample):
    """先完整校验，再向目标目录写入，绝不执行归档中的内容。"""
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != sample['archive_sha256']:
        raise ValueError(f"{sample['name']}：ZIP SHA-256 不匹配")
    with zipfile.ZipFile(archive) as z:
        members = [i for i in z.infolist() if not i.is_dir()]
        if sum(i.file_size for i in members) > MAX_EXPANDED_BYTES:
            raise ValueError('解压尺寸超出限制')
        if z.testzip() is not None:
            raise ValueError('ZIP CRC 校验失败')
        result = {}
        for info in members:
            name = Path(info.filename).name
            expected_name = (name.startswith(sample['name'] + '.')
                             or name.startswith(sample['name'] + '_') or name.endswith('.cfg'))
            if name in result or not expected_name:
                raise ValueError('归档文件名不匹配或重复')
            result[name] = z.read(info)
    name = sample['name']
    bit = result[name + '.bit']
    declared_md5 = result[name + '.md5'].decode('ascii').strip().split()[0].lower()
    if not re.fullmatch('[a-f0-9]{32}', declared_md5):
        raise ValueError('官方码流 MD5 文件格式错误')
    if len(bit) != sample['size_bytes'] or hashlib.sha256(bit).hexdigest() != sample['bitstream_sha256']:
        raise ValueError('码流大小或 SHA-256 不匹配')
    if declared_md5 != sample['bitstream_md5'] or hashlib.md5(bit).hexdigest() != declared_md5:
        raise ValueError('官方码流 MD5 校验失败')
    return result


def fetch_sample(sample, dest, *, verify_only=False):
    dest = Path(dest)
    archives = dest / '.archives'
    archive = archives / (sample['name'] + '.zip')
    if not archive.exists():
        if verify_only:
            raise ValueError(f'尚未下载 {archive}')
        archives.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            request = urllib.request.Request(sample['url'], headers={'User-Agent': 'video-analyzer-vvc-samples/1.0'})
            # urllib retains inherited HTTPS proxy and certificate verification.
            with urllib.request.urlopen(request, timeout=45) as response:
                with tempfile.NamedTemporaryFile(dir=archives, prefix='.download-', delete=False) as output:
                    temporary = Path(output.name)
                    size = 0
                    while chunk := response.read(64 * 1024):
                        size += len(chunk)
                        if size > MAX_ARCHIVE_BYTES:
                            raise ValueError('下载尺寸超出限制')
                        output.write(chunk)
            checked_members(temporary, sample)
            temporary.replace(archive)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    members = checked_members(archive, sample)
    target = dest / sample['name']
    for name, data in members.items():
        path = target / name
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f'已有文件与官方校验内容不一致，未覆盖：{path}')
        if verify_only and not path.is_file():
            raise ValueError(f'缺少已解压文件：{path}')
    if not verify_only:
        target.mkdir(parents=True, exist_ok=True)
        for name, data in members.items():
            path = target / name
            if not path.exists():
                path.write_bytes(data)
    return target / (sample['name'] + '.bit')


def main(argv=None):
    # Redirected Windows streams can use cp1252 even when the terminal is UTF-8.
    # A successful verified download must not fail while printing its path.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:reconfigure(errors='backslashreplace')
    catalog = json.loads(CATALOG.read_text())
    samples = {s['name']: s for s in catalog['samples']}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dest', type=Path, default=ROOT / 'vendor' / 'vvc-samples')
    parser.add_argument('--only', action='append', choices=sorted(samples))
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args(argv)
    try:
        for name in args.only or samples:
            path = fetch_sample(samples[name], args.dest, verify_only=args.verify_only)
            print(f'{name}：校验通过，{path}')
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f'下载/校验失败：{exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
