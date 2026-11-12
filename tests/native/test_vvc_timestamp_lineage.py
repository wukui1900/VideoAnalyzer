"""Official VVC container round trip establishes byte evidence, not picture time."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess

import pytest

from video_analyzer.adapters.ffmpeg.extract import extract_annexb as cli_extract
from video_analyzer.adapters.pyav.probe import probe_packet_timestamps
from video_analyzer.core.session import AnalysisSession


def test_official_vvc_in_mp4_retains_same_pass_timing_and_exact_bsf_bytes(tmp_path):
    pytest.importorskip('av')
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES',
                Path(__file__).resolve().parents[2]/'vendor/vvc-samples'))
    path = root/'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not path.is_file():
        pytest.skip('Official VVC sample required')
    container = tmp_path/'official.mp4'
    run = subprocess.run(['ffmpeg','-v','error','-y','-i',str(path),'-c:v','copy',
                          '-strict','-2',str(container)], capture_output=True,text=True,timeout=30)
    assert run.returncode == 0, run.stderr
    cli = tmp_path/'cli.vvc'
    cli_extract(container, 0, 'vvc', cli)
    with AnalysisSession.open(container) as session:
        evidence = session.es.extraction_lineage
        assert evidence.provider == 'pyav' and evidence.status == 'recorded'
        assert evidence.transform == 'vvc_mp4toannexb' and len(evidence.spans) == 5
        assert session.es.read_bytes() == cli.read_bytes()
        assert evidence.es_sha256 == sha256(cli.read_bytes()).hexdigest()
        assert session.es.timestamps.records == probe_packet_timestamps(container).records
        session.build_index()
        assert session.index.frame_count == 5
        assert all(e.timestamp_status == 'unverified' and e.pts is None and e.dts is None
                   for e in session.index.entries)


def test_vvc_frames_identity_is_available_but_uncertified_full_report_is_explicit(tmp_path,capsys):
    from video_analyzer.cli.main import main
    root = Path(os.environ.get('VIDEO_ANALYZER_VVC_SAMPLES',
                Path(__file__).resolve().parents[2]/'vendor/vvc-samples'))
    path=root/'STILL_B_ERICSSON_1/STILL_B_ERICSSON_1.bit'
    if not path.is_file():pytest.skip('Official VVC sample required')
    assert main(['frames',str(path),'--json'])==0
    import json
    rows=json.loads(capsys.readouterr().out)
    assert len(rows)==5 and all(row['picture_identity']['status']=='derived' for row in rows)
    output=tmp_path/(path.stem+'_analysis.json');output.write_text('old report')
    assert main(['analyze',str(path),'--out',str(tmp_path),'--no-blocks','--json'])==3
    assert 'frames --json' in capsys.readouterr().err and output.read_text()=='old report'
