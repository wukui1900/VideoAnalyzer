#!/usr/bin/env python3
"""离线校验已下载的原生 VVC：官方像素 MD5、CBS 语法及真实块。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from video_analyzer.core.session import AnalysisSession

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / 'scripts/data/vvc-samples.json'


def cbs_parity(path, parsed):
    proc = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'trace', '-f', 'vvc',
        '-i', str(path), '-c', 'copy', '-bsf:v', 'trace_headers', '-f', 'null', '-'],
        capture_output=True, text=True, timeout=60, check=True)
    chunks = re.split(r'\[trace_headers[^\]]*\] Slice Header\n', proc.stderr)[1:]
    truth = []
    for chunk in chunks:
        fields = {}
        for line in chunk.splitlines():
            if 'trace_headers' not in line:
                continue
            match = re.search(r'\]\s+(\d+)\s+(\S+)\s+[01]+\s*=\s*(-?\d+)', line)
            if match:
                position, name, value = int(match[1]), match[2], int(match[3])
                if position == 0 and fields:
                    break
                fields[name] = position, value
        truth.append(fields)
    if not truth or len(truth) != len(parsed.slices):
        raise ValueError(f'CBS 切片数量不符：{len(truth)} / {len(parsed.slices)}')
    count = 0
    for ordinal, (slice_, fields) in enumerate(zip(parsed.slices, truth)):
        for node in slice_.header.root.walk():
            if node.value is None or node.descriptor == 'derived' or not node.name.startswith(('ph_', 'sh_', 'rpl_')):
                continue
            observed = node.rbsp_bit_offset + 16, node.value
            if fields.get(node.name) != observed:
                raise ValueError(f'切片 {ordinal} 字段 {node.name} 与 CBS 不符：{observed} / {fields.get(node.name)}')
            count += 1
    if not count:
        raise ValueError('没有实际检查任何语法字段')
    return count


def validate_sample(sample, root):
    path = Path(root) / sample['name'] / (sample['name'] + '.bit')
    if hashlib.sha256(path.read_bytes()).hexdigest() != sample['bitstream_sha256']:
        raise ValueError(f'{path.name} 码流 SHA-256 校验失败')
    session = AnalysisSession.open(path)
    try:
        index = session.build_index()
        if index.frame_count != sample['expected_frames'] or index.issues:
            raise ValueError(f'索引不匹配：{index.frame_count} 帧，{len(index.issues)} 个问题')
        checked = cbs_parity(path, index.parse_result)
        digest = hashlib.md5()
        for display in range(index.frame_count):
            entry = index.by_display_order(display)
            if entry is None:
                raise ValueError(f'缺少显示序 {display} 的真实映射')
            frame = session.frame(entry.decode_order)
            if not frame.ok:
                raise ValueError(f'帧 {entry.decode_order} 解码失败：{frame.error_zh}')
            for plane in frame.planes:
                digest.update(plane.tobytes())
        expected = path.with_suffix('.yuv.md5').read_text().strip().split()[0].lower()
        if digest.hexdigest() != expected:
            raise ValueError(f'完整解码像素 MD5 不符：{digest.hexdigest()} / {expected}')
        block_reports = []
        for number in sorted({0, min(1, index.frame_count - 1), index.frame_count - 1}):
            blocks = session.blocks(number)
            if sample['name'] == 'IBC_B_Tencent_2' and not blocks.ok:
                if 'IBC' not in blocks.unavailable_reason_zh:
                    raise ValueError('VTM IBC trace 限制没有被如实报告')
                block_reports.append(dict(frame=number, status='unsupported_ibc', reason=blocks.unavailable_reason_zh))
                continue
            entry = index.entry(number)
            if not blocks.ok or not blocks.blocks or blocks.poc != entry.poc:
                raise ValueError(f'帧 {number} 真实块或 POC 对齐失败：{blocks.unavailable_reason_zh}')
            if any(block.source.value != 'vtm_trace' for block in blocks.blocks):
                raise ValueError('块数据不是来自真实 VTM trace')
            block_reports.append(dict(frame=number, poc=blocks.poc, count=len(blocks.blocks), status='available'))
        return dict(name=sample['name'], frames=index.frame_count, cbs_fields_checked=checked,
                    yuv_md5=digest.hexdigest(), expected_yuv_md5=expected,
                    pixels_match_official=True, blocks=block_reports)
    finally:
        session.clear_caches()


def main():
    samples = json.loads(CATALOG.read_text())['samples']
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=Path, default=ROOT / 'vendor/vvc-samples')
    parser.add_argument('--out', type=Path, default=ROOT / 'artifacts/vvc-native/validation.json')
    args = parser.parse_args()
    reports = []
    for sample in samples:
        try:
            report = validate_sample(sample, args.samples)
            report['checks_passed'] = True
        except Exception as exc:
            report = dict(name=sample['name'], checks_passed=False, error=str(exc))
        reports.append(report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(reports, ensure_ascii=False, indent=2) + '\n')
    return 0 if reports and all(r['checks_passed'] for r in reports) else 1


if __name__ == '__main__':
    raise SystemExit(main())
