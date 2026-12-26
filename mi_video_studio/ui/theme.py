STYLESHEET = """
QWidget { background: #191b22; color: #eeeef2; font-family: 'Segoe UI'; font-size: 13px; }
QMainWindow, QWidget#workspace { background: #121319; }
QFrame#top, QFrame#panel, QFrame#controls { background: #191b22; border: 1px solid #2a2d38; border-radius: 9px; }
QFrame#top { border-radius: 0; border-width: 0 0 1px 0; }
QLabel#brand { font-size: 21px; font-weight: 700; color: #ffbe91; }
QLabel#heading { font-size: 14px; font-weight: 650; }
QLabel#monitorMode { color: #ffceab; font-size: 14px; font-weight: 700; }
QLabel#muted { color: #afb3c2; }
QLabel#time { color: #ffbe91; font-family: Consolas; }
QLabel#canvas { background: #101116; color: #bcc0cf; }
QPushButton, QComboBox, QAbstractSpinBox {
    background: #252833; border: 1px solid #373b48; padding: 6px 10px; border-radius: 5px;
}
QPushButton:hover, QComboBox:hover { background: #343845; }
QPushButton:disabled { color: #7f8495; background: #21232d; }
QPushButton#accent { background: #ffb487; color: #21140e; border-color: #ffb487; font-weight: 700; }
QPushButton#accent:hover { background: #ffc9a9; }
QPushButton#accent:disabled { background: #413429; color: #bca99e; border-color: #514136; }
QPushButton#snap:checked { background: #314747; border-color: #537779; color: #ddfffb; }
QListWidget, QTableWidget, QPlainTextEdit {
    background: #15171e; alternate-background-color: #1e2029; border: 1px solid #303340; border-radius: 5px;
    selection-background-color: #614535; selection-color: #fff4ea;
}
QListWidget::item { padding: 8px 6px; }
QPushButton:focus, QToolButton:focus, QComboBox:focus, QAbstractSpinBox:focus,
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QAbstractItemView:focus {
    border: 1px solid #ffbe91;
}
QPushButton#accent:focus { border-color: #fff1de; }
QPushButton#snap:checked:focus { border-color: #ffbe91; }
QHeaderView::section { background: #272a34; color: #dee0e8; padding: 5px; border: 0; }
QTabWidget::pane { border: 1px solid #343744; }
QTabBar::tab { background: #171920; color: #adb1bf; padding: 8px; }
QTabBar::tab:selected { background: #262833; color: #ffd6bc; }
QSlider::groove:horizontal { height: 5px; background: #383b49; border-radius: 2px; }
QSlider::handle:horizontal { background: #ffb487; width: 11px; margin: -5px 0; border-radius: 4px; }
QSlider:focus::handle:horizontal { background: #fff1de; }
QScrollBar:horizontal:focus { border: 1px solid #ffbe91; }
QProgressBar { border: 1px solid #393d4b; background: #242632; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: #a85b3a; border-radius: 3px; }
QSplitter::handle { background: #121319; }
QToolTip { background: #303442; color: #fff; border: 1px solid #626978; }
"""
