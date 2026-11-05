import json

import pytest

from video_analyzer.core.byte_context import read_byte_context
from video_analyzer.cli.main import main


def test_context_seeks_and_reads_only_bounded_window(tmp_path):
    path = tmp_path / 'raw.es'
    path.write_bytes(bytes(range(256)) * 50)
    context = read_byte_context(path, 8000 * 8 + 3, 13, max_bytes=64)
    assert context.offset == 7968
    assert context.data == path.read_bytes()[7968:8032]
    assert len(context.data) == 64
    assert context.bit_offset == 64003
    assert context.text().startswith('000000001F20')


def test_context_near_end_does_not_pad_invented_bytes(tmp_path):
    path = tmp_path / 'raw.es'
    path.write_bytes(b'\x00\xff')
    context = read_byte_context(path, 15, 1)
    assert context.data == b'\x00\xff'
    assert context.as_dict()['hex'] == '00 ff'


@pytest.mark.parametrize('limit', [16, 17, 31, 32, 48, 64, 256])
def test_small_window_always_contains_requested_byte(tmp_path, limit):
    path = tmp_path / 'raw.es'
    path.write_bytes(bytes(range(256)))
    context = read_byte_context(path, 127 * 8 + 7, 1, max_bytes=limit)
    assert context.offset <= 127 < context.offset + len(context.data)


@pytest.mark.parametrize('offset,length,limit', [(-1, 0, 256), (0, -1, 256), (0, 0, 8192), (80, 0, 256)])
def test_invalid_context_is_rejected(tmp_path, offset, length, limit):
    path = tmp_path / 'raw.es'
    path.write_bytes(b'1234')
    with pytest.raises(ValueError):
        read_byte_context(path, offset, length, max_bytes=limit)


def test_byte_cli_json_and_missing_file(tmp_path, capsys):
    path = tmp_path / 'raw.es'
    path.write_bytes(b'ABC')
    assert main(['bytes', str(path), '--bit-offset', '8', '--bit-length', '8', '--json']) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['hex'] == '41 42 43'
    assert payload['bit_offset'] == 8
    assert main(['bytes', str(tmp_path / 'missing'), '--json']) == 2


def test_exact_paging_and_64bit_sparse_file_offsets(tmp_path):
    from video_analyzer.core.byte_context import read_byte_window
    path = tmp_path / 'large.es'
    offset = 2**32 + 123
    with path.open('wb') as stream:
        stream.seek(offset)
        stream.write(b'VVC')
    context = read_byte_window(path, offset)
    assert context.offset == offset
    assert context.data == b'VVC'
    assert context.file_size == offset + 3
    assert not context.selected
