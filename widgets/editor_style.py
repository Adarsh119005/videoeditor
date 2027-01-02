EDITOR_STYLE = """
QMainWindow {
    background: #141414;
}

QWidget {
    color: #D4D4D4;
    font-family: "Segoe UI";
    font-size: 11px;
}

QWidget#editorPanel {
    background: #222222;
    border: 1px solid #343434;
    border-radius: 6px;
}

QWidget#editorToolbar {
    background: #202020;
    border: 1px solid #303030;
    border-radius: 5px;
}

QLabel#panelTitle {
    color: #EBC451;
    font-size: 12px;
    font-weight: 600;
    padding: 7px;
}

QPushButton {
    background: #303030;
    border: 1px solid #3D3D3D;
    border-radius: 4px;
    padding: 5px 9px;
    min-height: 18px;
}

QPushButton:hover {
    background: #3B3B3B;
    border-color: #EBC451;
}

QPushButton:pressed {
    background: #48402B;
}

QPushButton#iconButton {
    background: transparent;
    border: none;
    padding: 3px;
}

QPushButton#iconButton:hover {
    background: #383838;
}

QPushButton#primaryButton {
    background: #EBC451;
    color: #171717;
    font-weight: bold;
    border: none;
}

QTabWidget::pane {
    background: #222222;
    border: 1px solid #353535;
    border-radius: 5px;
}

QTabBar::tab {
    background: #222222;
    color: #999999;
    padding: 10px 14px;
    border-bottom: 2px solid transparent;
}

QTabBar::tab:selected {
    color: #EBC451;
    border-bottom: 2px solid #EBC451;
}

QTabBar::tab:hover {
    color: #FFFFFF;
}

QLineEdit, QTextEdit, QSpinBox, QComboBox {
    background: #292929;
    border: 1px solid #414141;
    border-radius: 4px;
    padding: 4px;
    selection-background-color: #78602C;
}

QComboBox::drop-down {
    border: none;
    width: 18px;
}

QComboBox QAbstractItemView {
    background: #292929;
    selection-background-color: #554626;
}

QListWidget {
    background: #1D1D1D;
    border: 1px solid #303030;
    border-radius: 4px;
    outline: none;
}

QListWidget::item {
    padding: 7px;
}

QListWidget::item:selected {
    background: #403820;
    color: #EBC451;
}

QSplitter::handle {
    background: #141414;
}

QSplitter::handle:hover {
    background: #78602C;
}

QScrollArea {
    border: none;
    background: transparent;
}

QScrollBar:vertical {
    background: #1C1C1C;
    width: 7px;
    margin: 0;
}

QScrollBar:horizontal {
    background: #1C1C1C;
    height: 7px;
    margin: 0;
}

QScrollBar::handle {
    background: #656565;
    border-radius: 3px;
    min-height: 25px;
    min-width: 25px;
}

QScrollBar::handle:hover {
    background: #EBC451;
}

QScrollBar::add-line,
QScrollBar::sub-line {
    width: 0;
    height: 0;
}

QSlider::groove:horizontal {
    background: #484848;
    height: 3px;
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: #B69A43;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: #EBC451;
    width: 10px;
    margin: -4px 0;
    border-radius: 5px;
}
"""