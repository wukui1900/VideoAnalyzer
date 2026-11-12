import hashlib
from pathlib import Path
import runpy

import pytest

MODULE = runpy.run_path(str(Path(__file__).resolve().parents[2]/'scripts/verify_vtm_build.py'))


@pytest.mark.parametrize('tamper',['binary','patch','source','order',None])
def test_manifest_rejects_stale_binary_or_checkout(tmp_path,tamper):
    binary = tmp_path/'DecoderApp.exe';binary.write_bytes(b'backend')
    patches=[]
    for name in MODULE['PATCHES']:
        path=tmp_path/name;path.write_text(name)
        patches.append(dict(name=name,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    manifest=dict(schema_version='1.0',source_commit=MODULE['PINNED'],configuration='Release',
        tracing=True,decoder_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),patches=patches)
    if tamper=='binary':binary.write_bytes(b'other backend')
    if tamper=='patch':(tmp_path/patches[0]['name']).write_text('updated patch')
    if tamper=='source':manifest['source_commit']='0'*40
    if tamper=='order':patches.reverse()
    if tamper:
        with pytest.raises(ValueError):MODULE['verify_manifest'](binary,manifest,tmp_path)
    else:MODULE['verify_manifest'](binary,manifest,tmp_path)
