from pathlib import Path
import runpy


def test_native_target_matches_pinned_upstream_windows_and_unix_names():
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'build_libde265.py'
    command = runpy.run_path(str(script))['build_command']
    windows = command(Path('build'), 2, system='Windows')
    linux = command(Path('build'), 2, system='Linux')
    assert windows[windows.index('--target') + 1] == 'libde265'
    assert linux[linux.index('--target') + 1] == 'de265'
