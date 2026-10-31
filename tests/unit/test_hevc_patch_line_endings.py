"""Exercise the actual shipped patch, including Windows checkout combinations."""
from pathlib import Path
import runpy

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = runpy.run_path(str(ROOT / 'scripts' / 'build_libde265.py'))
apply_patch = BUILD['apply_qp_patch']
TARGETS = BUILD['PATCH_TARGETS']

# Minimal original upstream context, including tabs. No generated expected patch.
ORIGINALS = {
    TARGETS[0]: (
        'LIBDE265_API void de265_internals_get_CB_info(const struct de265_image *img, uint16_t *idxArray)\n'
        '{\n\timg->internals_get_CB_info(idxArray);\n}\n\n'
        'LIBDE265_API void de265_internals_get_PB_Info_layout(const struct de265_image *img, int *widthInUnits, int *heightInUnits, int *log2UnitSize)\n'
        '{\n\timg->internals_get_PB_Info_layout(widthInUnits, heightInUnits, log2UnitSize);\n}\n'),
    TARGETS[1]: (
        '  /* A user comment retained by patching.\n  */\n'
        'LIBDE265_API void de265_internals_get_CB_info(const struct de265_image *img, uint16_t *idxArray);\n\n'
        '/// Get the pb info array layout\n'
        'LIBDE265_API void de265_internals_get_PB_Info_layout(const struct de265_image *img, int *widthInUnits, int *heightInUnits, int *log2UnitSize);\n\n'),
    TARGETS[2]: (
        'class Image {\npublic:\n  void old_method() {\n\t  for (;;) {\n\t  }\n  }\n\n'
        '  void internals_get_PB_Info_layout(int *widthInUnits, int *heightInUnits, int *log2UnitSize) const\n'
        '  {\n\t*widthInUnits = pb_info.width_in_units;\n  }\n};\n'),
}


def workspace(tmp_path, source_eol, patch_eol):
    source = tmp_path / 'source'
    for name, text in ORIGINALS.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode().replace(b'\n', source_eol))
    patch = tmp_path / 'qp.patch'
    data = (ROOT / 'packaging' / 'patches' / 'libde265-export-qp.patch').read_bytes().replace(b'\r\n', b'\n')
    patch.write_bytes(data.replace(b'\n', patch_eol))
    return source, patch


@pytest.mark.parametrize('source_eol', [b'\n', b'\r\n'], ids=['source-LF', 'source-CRLF'])
@pytest.mark.parametrize('patch_eol', [b'\n', b'\r\n'], ids=['patch-LF', 'patch-CRLF'])
def test_patch_applies_and_repeat_preserves_bytes(tmp_path, source_eol, patch_eol):
    source, patch = workspace(tmp_path, source_eol, patch_eol)
    assert apply_patch(source, patch) == 'applied'
    first = {name: (source / name).read_bytes() for name in TARGETS}
    for name, data in first.items():
        assert b'internals_get_QP_info' in data
        if source_eol == b'\r\n':
            assert b'\n' not in data.replace(b'\r\n', b'')
        else:
            assert b'\r\n' not in data
    assert b'A user comment retained by patching' in first[TARGETS[1]]
    assert apply_patch(source, patch) == 'already installed'
    assert {name: (source / name).read_bytes() for name in TARGETS} == first


def test_real_conflict_exposes_git_diagnostic_without_changing_files(tmp_path):
    source, patch = workspace(tmp_path, b'\r\n', b'\n')
    path = source / TARGETS[0]
    path.write_bytes(path.read_bytes().replace(b'img->internals_get_CB_info(idxArray);', b'local_edit();'))
    before = {name: (source / name).read_bytes() for name in TARGETS}
    with pytest.raises(RuntimeError, match='Forward check') as error:
        apply_patch(source, patch)
    assert 'de265_internals.cc' in str(error.value)
    assert {name: (source / name).read_bytes() for name in TARGETS} == before


def test_partial_patch_is_not_mistaken_for_installed(tmp_path):
    source, patch = workspace(tmp_path, b'\n', b'\r\n')
    assert apply_patch(source, patch) == 'applied'
    (source / TARGETS[2]).write_bytes(ORIGINALS[TARGETS[2]].encode())
    before = {name: (source / name).read_bytes() for name in TARGETS}
    with pytest.raises(RuntimeError, match='conflicts'):
        apply_patch(source, patch)
    assert {name: (source / name).read_bytes() for name in TARGETS} == before


def test_windows_autocrlf_configuration_does_not_change_patch_result(tmp_path, monkeypatch):
    source, patch = workspace(tmp_path, b'\r\n', b'\n')
    original_run = apply_patch.__globals__['run']
    def windows_git(argv, *args, **kwargs):
        return original_run([argv[0], '-c', 'core.autocrlf=true', *argv[1:]], *args, **kwargs)
    monkeypatch.setitem(apply_patch.__globals__, 'run', windows_git)
    assert apply_patch(source, patch) == 'applied'
    assert apply_patch(source, patch) == 'already installed'
