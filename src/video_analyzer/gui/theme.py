"""统一分析工作台配色；不改变码流数据及帧类型的语义颜色。"""

WORKBENCH_STYLE = """
QMainWindow, QDialog { background: #171c23; color: #dce6f2; }
QWidget { color: #dce6f2; font-size: 12px; }
QMenuBar, QToolBar, QStatusBar { background: #212833; spacing: 4px; }
QMenuBar::item { padding: 5px 10px; background: transparent; }
QMenuBar::item:selected, QMenu::item:selected { background: #28455f; }
QMenu { background: #1c2938; border: 1px solid #35485c; padding: 5px; }
QMenu::item { padding: 7px 22px; }
QToolBar { border: 0; border-bottom: 1px solid #304052; padding: 4px; }
QToolButton, QPushButton { background: #2b3644; border: 1px solid #425469;
    border-radius: 4px; padding: 4px 8px; }
QToolButton:hover, QPushButton:hover { background: #304d67; border-color: #54b5ef; }
QToolButton:checked, QPushButton:checked { background: #14547a; border-color: #54b5ef; }
QToolButton:disabled, QPushButton:disabled { color: #758496; border-color: #2a3948; }
QDockWidget { font-weight: 600; }
QDockWidget::title { background: #262e3a; padding: 5px; }
QTreeView, QTableView, QPlainTextEdit { background: #1a2029;
    alternate-background-color: #212935; border: 1px solid #2c4054;
    selection-background-color: #20577e; selection-color: #ffffff; }
QTreeView::item, QTableView::item { padding: 3px; }
QHeaderView::section { background: #2a3442; color: #b9cce0;
    border: 0; border-right: 1px solid #34495d; padding: 4px; }
QLineEdit, QSpinBox, QComboBox { background: #111d29; color: #e6eff9;
    border: 1px solid #425469; border-radius: 4px; padding: 5px; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: #54b5ef; }
QComboBox QAbstractItemView { background: #1c2938; selection-background-color: #20577e; }
QTabWidget#syntax_tabs::pane { background: #1a2029; border: 0; }
QTabWidget#syntax_tabs QTabBar { background: #1a2029; }
QWidget#nal_table_panel { background: #1a2029; }
QTabBar::tab { background: #1b2a39; color: #a7bcd1; padding: 8px 14px;
    border-bottom: 2px solid transparent; }
QTabBar::tab:selected { background: #23384c; color: #ffffff; border-bottom-color: #54b5ef; }
QSlider::groove:horizontal { background: #32485c; height: 4px; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #349cd6; }
QSlider::handle:horizontal { background: #a6dcff; width: 12px; margin: -5px 0; border-radius: 6px; }
QProgressBar { background: #1a2029; border: 1px solid #35485c; text-align: center; }
QProgressBar::chunk { background: #267fb0; }
QToolTip { background: #24384b; color: #edf5ff; border: 1px solid #52708c; padding: 5px; }
QLabel#stream_summary { background: #1e2733; padding: 10px; border-bottom: 1px solid #304b63; }
QLabel#empty_title { font-size: 24px; font-weight: 600; color: #e8f3ff; }
QLabel#empty_description { color: #96afc5; font-size: 14px; }
QLabel#legend_title { color: #a8ddff; font-weight: 600; padding-top: 10px; }
QWidget#canvas_controls { background: #182938; border-bottom: 1px solid #30485e; }
QLabel#selection_summary { color: #a9c7dc; }
QLabel#comparison_title { color: #a8ddff; font-weight: 600; padding: 4px; }
QLabel#comparison_formula { background: #1e2733; color: #d6edff;
    border: 1px solid #304b63; border-radius: 4px; padding: 8px; }
QWidget#analysis_legend_content, QWidget#decode_flow_content,
QWidget#frame_block_statistics_content { background: #1a2029; }
QScrollArea { background: #1a2029; border: 0; }
QAbstractScrollArea::corner { background: #212833; }
QScrollBar:vertical { background: #15222f; width: 11px; margin: 0; }
QScrollBar:horizontal { background: #15222f; height: 11px; margin: 0; }
QScrollBar::handle:vertical { background: #415b73; min-height: 24px; border-radius: 4px; }
QScrollBar::handle:horizontal { background: #415b73; min-width: 24px; border-radius: 4px; }
QScrollBar::handle:hover { background: #658baa; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSplitter::handle { background: #223446; }
"""
