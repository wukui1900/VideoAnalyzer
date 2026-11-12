"""Real container/BSF evidence without asserting packet/picture identity."""
from hashlib import sha256
import subprocess

import pytest

from video_analyzer.adapters.pyav.extract import extract_annexb
from video_analyzer.adapters.pyav.probe import probe_packet_timestamps
from video_analyzer.core.index_builder import build_index
from video_analyzer.core.session import AnalysisSession


@pytest.mark.parametrize('name', [
    'basic.mp4', 'basic.mkv', 'basic.ts',
    'hevc_basic.mp4', 'hevc_basic.mkv', 'hevc_basic.ts',
    'av1_basic.mp4', 'av1_basic.mkv',
])
def test_real_same_pass_records_cover_exact_es_but_do_not_publish_frame_time(fixture_path, name):
    pytest.importorskip('av')
    with AnalysisSession.open(fixture_path(name)) as session:
        es = session.es
        lineage = es.extraction_lineage
        assert lineage.status == 'recorded'
        assert lineage.es_sha256 == sha256(es.read_bytes()).hexdigest()
        assert lineage.es_size_bytes == es.size_bytes
        assert es.timestamps.records == probe_packet_timestamps(fixture_path(name)).records
        payloads = [row for row in es.timestamps.records if row.size_bytes > 0]
        assert len(lineage.spans) == len(payloads)
        position = 0
        for span, row in zip(lineage.spans, payloads):
            assert span.packet_ordinal == row.ordinal and span.es_offset == position
            position += span.size_bytes
        assert position == es.size_bytes
        for light in (False, True):
            index = build_index(es, light=light)
            assert index.frame_count > 0
            if es.codec in ('h264', 'hevc') and not light:
                for e in index.entries:
                    proof = e.timestamp_association
                    assert proof is not None and e.timestamp_status == 'verified'
                    row = es.timestamps.records[proof.packet_ordinal]
                    assert (e.pts, e.dts) == (row.pts, row.dts)
                    assert proof.nal_indices == e.nal_indices
            else:
                assert all(e.pts is None and e.dts is None and e.timestamp_status == 'unverified'
                           for e in index.entries)


def test_multislice_bsf_inserts_parameter_sets_inside_packet_output(fixture_path, tmp_path):
    path = tmp_path/'multi-slice.mp4'
    run = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-r', '25', '-i',
                          str(fixture_path('edge_multi_slice.h264')), '-c:v', 'copy', str(path)],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    from video_analyzer.syntax.nal_scanner import scan
    with AnalysisSession.open(path) as session:
        session.build_index()
        assert any(e.slice_count > 1 for e in session.index.entries)
        spans = session.es.extraction_lineage.spans
        assert spans
        data = session.es.read_bytes()
        first = spans[0]
        nals = scan(data[first.es_offset:first.es_offset+first.size_bytes])
        assert {7, 8}.issubset({n.nal_type for n in nals})
        assert sum(n.is_vcl for n in nals) > 1
        # Output ranges include BSF-injected parameter sets, so their lengths
        # must not be confused with original container packet byte lengths.
        assert first.size_bytes != session.es.timestamps.records[first.packet_ordinal].size_bytes
        assert all(e.timestamp_association is not None for e in session.index.entries)


def test_forced_cli_extraction_does_not_reuse_pyav_byte_ranges(fixture_path, monkeypatch):
    from video_analyzer.adapters import backend
    monkeypatch.setattr(backend, 'select_backend', lambda prefer=None: backend.Backend.SUBPROCESS)
    with AnalysisSession.open(fixture_path('basic.mp4')) as session:
        assert session.es.timestamps.provider == 'ffprobe'
        assert session.es.extraction_lineage.status == 'unavailable'
        assert session.es.extraction_lineage.spans == ()
        session.build_index()
        assert all(e.pts is None for e in session.index.entries)
