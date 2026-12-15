from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QGridLayout, QPushButton, QLabel,
    QFileDialog, QMessageBox, QScrollArea
)

from core.text import DEFAULT_TEXT_STYLE
from core.text_styles import import_font, import_style


class TextPanel(QWidget):

    styleSelected = Signal(object)

    def __init__(self, parent=None):

        super().__init__(parent)

        layout = QVBoxLayout(self)

        buttons = QHBoxLayout()

        font_button = QPushButton("Import Font")
        font_button.clicked.connect(self.load_font)

        style_button = QPushButton("Import Style")
        style_button.clicked.connect(self.load_style)

        buttons.addWidget(font_button)
        buttons.addWidget(style_button)

        layout.addLayout(buttons)
        layout.addWidget(QLabel("TEXT STYLES"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        content = QWidget()

        self.grid = QGridLayout(content)
        self.grid.setAlignment(Qt.AlignTop)

        scroll.setWidget(content)

        layout.addWidget(scroll, 1)

        self.count = 0

        presets = [
            ("Default", {
                "font": "Arial",
                "size": 48
            }),

            ("Cinematic", {
                "font": "Georgia",
                "size": 60,
                "bold": True,
                "color": "#EBC451"
            }),

            ("Neon", {
                "font": "Arial",
                "size": 55,
                "bold": True,
                "color": "#FF55DD",
                "stroke_color": "#8822FF",
                "stroke_width": 3
            }),

            ("Subtitle", {
                "font": "Arial",
                "size": 32,
                "bold": True,
                "stroke_width": 2,
                "y": 70
            }),

            ("Bold", {
                "font": "Impact",
                "size": 65,
                "bold": True
            }),

            ("Classic", {
                "font": "Times New Roman",
                "size": 52,
                "italic": True
            })
        ]

        for name, settings in presets:

            style = DEFAULT_TEXT_STYLE.copy()
            style.update(settings)

            self.add_preset(name, style)

    def add_preset(self, name, style):

        button = QPushButton(f"Aa\n{name}")

        button.setMinimumHeight(85)

        font = QFont(
            style.get("font", "Arial"),
            16
        )

        font.setBold(style.get("bold", False))
        font.setItalic(style.get("italic", False))

        button.setFont(font)

        button.setStyleSheet(f"""
            QPushButton {{
                background: #252525;
                color: {style.get("color", "#FFFFFF")};
                border: 1px solid #393939;
                border-radius: 5px;
                padding: 5px;
            }}

            QPushButton:hover {{
                border: 1px solid #EBC451;
                background: #303030;
            }}
        """)

        button.clicked.connect(
            lambda checked=False, s=style:
            self.styleSelected.emit(s.copy())
        )

        row = self.count // 2
        col = self.count % 2

        self.grid.addWidget(button, row, col)

        self.count += 1

    def load_font(self):

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Font",
            "",
            "Fonts (*.ttf *.otf)"
        )

        if not path:
            return

        try:

            families = import_font(path)

            for family in families:

                style = DEFAULT_TEXT_STYLE.copy()

                style["font"] = family

                self.add_preset(family, style)

        except Exception as error:

            QMessageBox.warning(
                self,
                "Font Error",
                str(error)
            )

    def load_style(self):

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Text Style",
            "",
            "Text Styles (*.json)"
        )

        if not path:
            return

        try:

            from pathlib import Path

            style = import_style(path)

            self.add_preset(
                Path(path).stem,
                style
            )

        except Exception as error:

            QMessageBox.warning(
                self,
                "Style Error",
                str(error)
            )