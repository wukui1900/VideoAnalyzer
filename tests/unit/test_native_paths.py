from pathlib import Path
import sys
from video_analyzer.adapters.native_paths import vendor_paths, collect_vendor_binaries


def test_frozen_backend_paths_search_bundle_and_executable_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path / '_internal'), raising=False)
    monkeypatch.setattr(sys, 'executable', str(tmp_path / 'VideoAnalyzer.exe'))
    assert vendor_paths('vtm', 'DecoderApp.exe') == [
        tmp_path / '_internal' / 'vendor' / 'vtm' / 'DecoderApp.exe',
        tmp_path / 'vendor' / 'vtm' / 'DecoderApp.exe']


def test_packaging_collects_backends_and_adjacent_dlls_not_build_trees(tmp_path):
    files = ['vtm/DecoderApp.exe', 'vtm/runtime.dll', 'libde265/de265.dll',
             'libaom/inspect.exe', 'vtm/src/other.dll', 'vtm/readme.txt']
    for name in files:
        path = tmp_path / 'vendor' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'fixture')
    collected = collect_vendor_binaries(tmp_path, system='Windows')
    assert {Path(source).name for source, _ in collected} == {
        'DecoderApp.exe', 'runtime.dll', 'de265.dll', 'inspect.exe'}
