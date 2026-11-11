import json
import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize('command', ['frames', 'blocks', 'tools', 'analyze', 'picture', 'picture_error', 'extract'])
def test_cli_releases_private_snapshots_and_preserves_requested_outputs(command, fixture_path, tmp_path):
    source = fixture_path('basic.mp4')
    scratch = tmp_path/'scratch'
    scratch.mkdir()
    output = tmp_path/'output'
    actual = 'picture' if command == 'picture_error' else command
    argv = [sys.executable, '-m', 'video_analyzer.cli.main', actual, str(source)]
    if command == 'analyze':argv += ['--out', str(output), '--no-blocks', '--json']
    elif command.startswith('picture'):
        output = output.with_suffix('.png')
        argv += ['--frame', '999999' if command == 'picture_error' else '0', '--out', str(output), '--json']
    elif command == 'extract':
        output = output.with_suffix('.h264')
        argv += ['--out', str(output), '--json']
    elif command == 'blocks':argv += ['--frame', '1', '--json']
    else:argv += ['--json']
    result = subprocess.run(argv, capture_output=True, text=True, timeout=40,
        env={**os.environ, 'TMPDIR':str(scratch), 'TEMP':str(scratch), 'TMP':str(scratch)})
    assert result.returncode == (3 if command == 'picture_error' else 0), result.stderr
    assert not list(scratch.glob('va_*')) and source.is_file()
    if command in ('extract', 'picture'):assert output.is_file()
    if command == 'analyze':
        report = json.loads((output/'basic_analysis.json').read_text())
        assert report['elementary_stream']['exported_path'] is None
