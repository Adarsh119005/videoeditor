THEMES = {
    "Gold": {
        "accent": "#D4A72C",
        "hover": "#EBC451",
        "pressed": "#B88B20"
    },

    "Pink": {
        "accent": "#E34D92",
        "hover": "#F578B0",
        "pressed": "#BD3674"
    },

    "Red": {
        "accent": "#E04444",
        "hover": "#F56767",
        "pressed": "#BA3030"
    }
}

# Change theme from here
ACTIVE_THEME = "Gold"

ACCENT = THEMES[ACTIVE_THEME]["accent"]
ACCENT_HOVER = THEMES[ACTIVE_THEME]["hover"]
ACCENT_PRESSED = THEMES[ACTIVE_THEME]["pressed"]


STYLE = f"""

QWidget {{
    background-color: #101010;
    color: #E5E5E5;
    font-family: "Segoe UI";
    font-size: 12px;
}}

QMainWindow {{
    background: #101010;
}}

QLabel {{
    background: transparent;
}}

/* BUTTONS */

QPushButton {{
    background-color: #252525;
    color: #E5E5E5;
    border: 1px solid #303030;
    border-radius: 5px;
    padding: 7px 12px;
}}

QPushButton:hover {{
    background-color: #303030;
    border-color: {ACCENT};
}}

QPushButton:pressed {{
    background-color: #383838;
}}

QPushButton:disabled {{
    background-color: #1B1B1B;
    color: #555555;
    border-color: #252525;
}}

/* PRIMARY BUTTON */

QPushButton#primary {{
    background-color: {ACCENT};
    color: #101010;
    font-weight: bold;
    border: none;
}}

QPushButton#primary:hover {{
    background-color: {ACCENT_HOVER};
}}

QPushButton#primary:pressed {{
    background-color: {ACCENT_PRESSED};
}}

QPushButton#primary:disabled {{
    background-color: #252525;
    color: #666666;
}}

/* SIDEBAR */

QFrame#sidebar {{
    background-color: #171717;
    border-right: 1px solid #292929;
}}

QPushButton#sidebarButton {{
    background: transparent;
    border: none;
    text-align: left;
    padding: 12px;
    color: #A5A5A5;
}}

QPushButton#sidebarButton:hover {{
    background: #252525;
    color: #FFFFFF;
}}

QPushButton#sidebarButton:checked {{
    background: #292929;
    color: {ACCENT};
    border-left: 3px solid {ACCENT};
}}

/* PROJECT CARDS */

QFrame#projectCard {{
    background-color: #1B1B1B;
    border: 1px solid #2D2D2D;
    border-radius: 8px;
}}

QFrame#projectCard:hover {{
    border: 1px solid {ACCENT};
    background-color: #202020;
}}

/* TEXT */

QLabel#heading {{
    font-size: 24px;
    font-weight: bold;
    color: #F5F5F5;
}}

QLabel#sectionTitle {{
    font-size: 15px;
    font-weight: bold;
}}

QLabel#muted {{
    color: #858585;
    font-size: 11px;
}}

QLabel#accent {{
    color: {ACCENT};
    font-weight: bold;
}}

/* INPUT */

QLineEdit, QPlainTextEdit, QTextEdit {{
    background: #1B1B1B;
    color: #E5E5E5;
    border: 1px solid #303030;
    border-radius: 5px;
    padding: 7px;
    selection-background-color: {ACCENT};
    selection-color: #101010;
}}

QLineEdit:focus,
QPlainTextEdit:focus,
QTextEdit:focus {{
    border: 1px solid {ACCENT};
}}

/* SCROLL AREA */

QScrollArea {{
    border: none;
    background: transparent;
}}

QScrollBar:vertical {{
    background: #141414;
    width: 7px;
    border: none;
}}

QScrollBar::handle:vertical {{
    background: #3D3D3D;
    border-radius: 3px;
    min-height: 25px;
}}

QScrollBar::handle:vertical:hover {{
    background: {ACCENT};
}}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QScrollBar:horizontal {{
    background: #141414;
    height: 7px;
}}

QScrollBar::handle:horizontal {{
    background: #3D3D3D;
    border-radius: 3px;
    min-width: 25px;
}}

QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

/* MENU */

QMenu {{
    background: #1D1D1D;
    border: 1px solid #383838;
    padding: 5px;
}}

QMenu::item {{
    padding: 8px 24px;
    border-radius: 3px;
}}

QMenu::item:selected {{
    background: {ACCENT};
    color: #101010;
}}

QMenu::separator {{
    height: 1px;
    background: #383838;
    margin: 4px;
}}

/* COMBOBOX */

QComboBox {{
    background: #202020;
    border: 1px solid #333333;
    border-radius: 4px;
    padding: 6px;
}}

QComboBox:hover {{
    border-color: {ACCENT};
}}

QComboBox QAbstractItemView {{
    background: #202020;
    border: 1px solid #383838;
    selection-background-color: {ACCENT};
    selection-color: #101010;
}}

/* TABS */

QTabWidget::pane {{
    border: 1px solid #292929;
    background: #171717;
}}

QTabBar::tab {{
    background: #1B1B1B;
    color: #999999;
    padding: 9px 14px;
    border-bottom: 2px solid transparent;
}}

QTabBar::tab:selected {{
    color: {ACCENT};
    border-bottom: 2px solid {ACCENT};
}}

QTabBar::tab:hover {{
    background: #292929;
}}

/* SLIDERS */

QSlider::groove:horizontal {{
    height: 4px;
    background: #383838;
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background: {ACCENT};
    width: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}

QSlider::handle:horizontal:hover {{
    background: {ACCENT_HOVER};
}}

/* MEDIA LIST */

QListWidget {{
    background: #171717;
    border: none;
    outline: none;
}}

QListWidget::item {{
    padding: 7px;
    border-radius: 4px;
}}

QListWidget::item:selected {{
    background: #303030;
    color: {ACCENT};
}}

QListWidget::item:hover {{
    background: #252525;
}}

/* SPLITTER */

QSplitter::handle {{
    background: #101010;
}}

QSplitter::handle:hover {{
    background: {ACCENT};
}}

/* PROGRESS BAR */

QProgressBar {{
    background: #252525;
    border: none;
    border-radius: 4px;
    text-align: center;
}}

QProgressBar::chunk {{
    background: {ACCENT};
    border-radius: 4px;
}}

/* DIALOG */

QMessageBox, QDialog {{
    background: #1B1B1B;
}}

QToolTip {{
    background: #252525;
    color: #FFFFFF;
    border: 1px solid #404040;
    padding: 5px;
}}
/* COMPACT TOOLBAR ICONS */

QPushButton#iconButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 0px;
}}

QPushButton#iconButton:hover {{
    background: #303030;
    border: 1px solid #404040;
}}

QPushButton#iconButton:pressed {{
    background: #454545;
}}

/* PLAY BUTTON */

QPushButton#playButton {{
    background: transparent;
    border: none;
    border-radius: 5px;
    padding: 0px;
}}

QPushButton#playButton:hover {{
    background: #292929;
}}

QPushButton#playButton:pressed {{
    background: #383838;
}}
QScrollBar:horizontal {{
    background: #202020;
    height: 10px;
    margin: 0px;
    border: none;
}}

QScrollBar::handle:horizontal {{
    background: #80682f;
    min-width: 40px;
    border-radius: 4px;
}}

QScrollBar::handle:horizontal:hover {{
    background: #EBC451;
}}

QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

QScrollBar::add-page:horizontal,
QScrollBar::sub-page:horizontal {{
    background: transparent;
}}
"""