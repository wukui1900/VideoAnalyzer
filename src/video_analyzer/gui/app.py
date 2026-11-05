"""GUI 启动（T073、FR-044、SC-011）。

**启动期不因外部工具缺失而失败** —— 探测结果传给主窗口，
由它以非阻塞方式提示受影响能力。语法层分析在任何情况下都可用。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from PySide6.QtCore import QTimer
    from video_analyzer.gui.main_window import MainWindow
    from video_analyzer.gui.startup import start_capability_probe

    args = list(argv if argv is not None else sys.argv[1:])

    app = QApplication.instance() or QApplication(["video-analyzer"])

    window = MainWindow()
    window.restore_preferences()
    window.show()
    start_capability_probe(window)

    if args:
        # File validation/demux already run in the window's preparation worker.
        # Avoid even a synchronous exists() on a slow network-mounted path here.
        path = Path(args[0])
        QTimer.singleShot(0, lambda: window.open_file(path))

    return app.exec()
