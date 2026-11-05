import hashlib
import io
import zipfile
import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('fetch_vvc_samples',
    Path(__file__).resolve().parents[2] / 'scripts/fetch_vvc_samples.py')
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
checked_members, fetch_sample = _module.checked_members, _module.fetch_sample


def archive_fixture():
    bit = b'\x00\x00\x01\x00\x79native-vvc-test'
    md5 = hashlib.md5(bit).hexdigest()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as z:
        z.writestr('sample.bit', bit)
        z.writestr('sample.md5', md5)
        z.writestr('encoder_example.cfg', b'not executed')
    data = stream.getvalue()
    return data, bit, dict(name='sample', archive_sha256=hashlib.sha256(data).hexdigest(),
                           bitstream_sha256=hashlib.sha256(bit).hexdigest(),
                           bitstream_md5=md5, size_bytes=len(bit))


def test_archive_hash_is_checked_before_extracting(tmp_path):
    data, _, sample = archive_fixture()
    path = tmp_path / 'sample.zip'
    path.write_bytes(data + b'changed')
    with pytest.raises(ValueError, match='SHA-256'):
        checked_members(path, sample)
    assert list(tmp_path.iterdir()) == [path]


def test_download_cache_is_verified_and_user_edits_are_not_overwritten(tmp_path):
    data, bit, sample = archive_fixture()
    archives = tmp_path / '.archives'
    archives.mkdir()
    (archives / 'sample.zip').write_bytes(data)
    path = fetch_sample(sample, tmp_path)
    assert path.read_bytes() == bit
    assert fetch_sample(sample, tmp_path, verify_only=True) == path
    path.write_bytes(b'user edit')
    with pytest.raises(ValueError, match='未覆盖'):
        fetch_sample(sample, tmp_path)
    assert path.read_bytes() == b'user edit'
