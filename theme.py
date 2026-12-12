STYLE = """
QWidget { color:#d7d9dd; font-size:13px; }
QWidget#root { background:#1e1f22; }
QSplitter::handle { background: #35363b; }
QSplitter::handle:hover {
    background: #4389ff;
}
QSplitter::handle:pressed {
    background: #2563eb;
}
QFrame#panel { background:#26272b; border:1px solid #111214; border-radius:6px; }
QLabel#panelTitle { background:#2d2e33; color:#9aa0a6; font-weight:bold;
                    padding:6px 10px; border-top-left-radius:6px; border-top-right-radius:6px; }
QLabel#time { color:#e8eaed; font-family:Consolas,monospace; font-size:14px; }
QLabel#value, QLabel#hint { color:#9aa0a6; }
QPushButton { background:transparent; border:none; border-radius:5px; padding:6px 12px; }
QPushButton:hover { background:#41444b; }
QPushButton#accent { background:transparent; color:white; font-weight:bold; padding:8px 26px; }
QPushButton#accent:hover { background:#5b9bff; }
QPushButton#transport { font-size:16px; padding:4px 12px; }
QListWidget { background:#1b1c1f; border:none; outline:none; }
QListWidget::item { padding:8px; border-radius:4px; }
QListWidget::item:selected { background:#3b82f6; color:white; }
QSlider::groove:horizontal { height:4px; background:#41444b; border-radius:2px; }
QSlider::handle:horizontal { background:#3b82f6; width:12px; margin:-5px 0; border-radius:6px; }
QTabWidget::pane { border:none; background:#26272b; }
QTabBar::tab { background:#2d2e33; color:#9aa0a6; padding:8px 14px; margin-right:2px;
               border-top-left-radius:5px; border-top-right-radius:5px; }
QTabBar::tab:selected { background:#3b82f6; color:white; }
QTabBar::tab:disabled { color:#55595f; }
QCheckBox { spacing:8px; padding:4px 0; }
QScrollArea { border:none; background:#1b1c1f; }
QScrollBar:horizontal { background:#1b1c1f; height:12px; }
QScrollBar::handle:horizontal { background:#41444b; border-radius:5px; min-width:30px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width:0; }
QPushButton#transport {
    background: transparent;
    border: none;
    color: #e6e8ec;
    font-size: 16px;
    padding: 4px 10px;
}
QPushButton#transport:hover {
    background: rgba(255, 255, 255, 25);
    border-radius: 4px;
}

QComboBox {
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 90);
    border-radius: 3px;
    color: #d0d3d9;
    padding: 1px 6px;
    font-size: 11px;
}
QComboBox:hover {
    border-color: rgba(255, 255, 255, 180);
}
QComboBox::drop-down {
    border: none;
    width: 0px;
}
QComboBox::down-arrow {
    image: none;
}
QComboBox QAbstractItemView {
    background: #1b1b1f;
    color: #d0d3d9;
    selection-background-color: #2c6bff;
    border: 1px solid #333;
}
"""
