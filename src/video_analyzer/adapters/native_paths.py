"""Native backend locations for source checkouts and frozen applications."""
from pathlib import Path
import sys
import platform


def application_roots():
    roots = []
    if getattr(sys, 'frozen', False):
        bundled = getattr(sys, '_MEIPASS', None)
        if bundled:
            roots.append(Path(bundled))
        roots.append(Path(sys.executable).parent)
    else:
        roots.append(Path(__file__).resolve().parents[3])
    return list(dict.fromkeys(roots))


def vendor_paths(folder, name):
    return [root / 'vendor' / folder / name for root in application_roots()]


def collect_vendor_binaries(root, system=None):
    """PyInstaller inputs: installed top-level backends and adjacent libraries."""
    system = system or platform.system()
    executable = {'vtm': 'DecoderApp', 'libaom': 'inspect'}
    suffix = '.exe' if system == 'Windows' else ''
    result = []
    for folder in ('vtm', 'libde265', 'libaom'):
        directory = Path(root) / 'vendor' / folder
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if not path.is_file():
                continue
            binary = folder in executable and path.name == executable[folder] + suffix
            library = (path.suffix.lower() == '.dll' if system == 'Windows' else
                       path.suffix == '.dylib' if system == 'Darwin' else '.so' in path.suffixes)
            if binary or library:
                result.append((str(path), f'vendor/{folder}'))
    return result
