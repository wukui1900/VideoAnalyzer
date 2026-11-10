#!/usr/bin/env python3
"""GUI 入口。

用法::

    python analyze.py                 # 空窗口，从菜单打开文件
    python analyze.py path/to/in.mp4   # 直接打开

分析能力本身不依赖 GUI —— 若只需 headless 分析请用 ``va`` 命令
（见 specs/001-avc-core-mvp/contracts/cli-contract.md）。
"""

from __future__ import annotations

import sys


def _python_command(*arguments: str, windows: bool | None = None) -> str:
    """Print commands for this interpreter; never install or change PATH here."""
    if windows is None:
        windows = sys.platform == 'win32'
    parts = [sys.executable, *arguments]
    if windows:
        return '& ' + ' '.join("'" + part.replace("'", "''") + "'" for part in parts)
    import shlex
    return shlex.join(parts)


def _report_import_error(exc: ImportError) -> None:
    print(f'无法启动图形界面：{exc}', file=sys.stderr)
    print(f'当前解释器：{sys.executable}\nPython：{sys.version.split()[0]}', file=sys.stderr)
    package = sys.modules.get('video_analyzer')
    if getattr(package, '__file__', None):
        print(f'VideoAnalyzer 包来源：{package.__file__}', file=sys.stderr)
    if getattr(sys, 'frozen', False):
        print('打包程序组件缺失或无法加载，请核对发布包版本并重新安装；该程序不是可运行 pip 的 Python 解释器。', file=sys.stderr)
        return
    missing = exc.name if isinstance(exc, ModuleNotFoundError) else None
    root = (missing or '').split('.')[0]
    if missing == 'video_analyzer':
        print('当前 Python 环境找不到 VideoAnalyzer；请先激活已安装本项目的环境，或显式使用该环境的 python.exe。', file=sys.stderr)
    elif root in ('PySide6', 'pyqtgraph'):
        print(f'当前环境缺少 GUI 依赖：{missing}。', file=sys.stderr)
    elif root in ('numpy', 'pydantic', 'typing_extensions'):
        print(f'当前环境缺少运行依赖：{missing}。', file=sys.stderr)
    else:
        print('检测到内部模块、版本或二进制导入错误，不能直接归因为 GUI 依赖未安装。请核对上方解释器和包来源。', file=sys.stderr)
        import traceback
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
        return
    print('若需要安装，请在项目根目录使用上方同一个解释器执行：', file=sys.stderr)
    print('  ' + _python_command('-m', 'pip', 'install', '-e', '.[gui]'), file=sys.stderr)
    print('已安装后启动：\n  ' + _python_command('analyze.py'), file=sys.stderr)


def main() -> int:
    # Frozen Windows builds use this same executable as the lightweight probe
    # child. Dispatch before importing any Qt modules; never start another GUI.
    if len(sys.argv)>1 and sys.argv[1]=='--_probe-capabilities':
        from video_analyzer.adapters.probe_process import main as probe_main
        return probe_main(sys.argv[2:])
    try:
        from video_analyzer.gui.app import main as gui_main
        # Qt and the workbench are imported inside gui_main, so missing runtime
        # dependencies must be diagnosed here too, not only when importing app.
        return gui_main(sys.argv[1:])
    except ImportError as exc:
        _report_import_error(exc)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
