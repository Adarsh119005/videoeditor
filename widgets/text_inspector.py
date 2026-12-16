from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QTextEdit, QPushButton,
    QFontComboBox, QSpinBox, QSlider,
    QColorDialog, QCheckBox, QTabWidget,
    QScrollArea, QComboBox
)


class TextInspector(QWidget):

    changed = Signal()

    def __init__(self, parent=None):

        super().__init__(parent)

        self.item = None
        self.items = []
        self.loading = False
        self.rows = {}
        self.checks = {}

        layout = QVBoxLayout(self)

        self.tabs = QTabWidget()

        layout.addWidget(self.tabs)

        # Basic tab

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        basic = QWidget()
        self.basic_layout = QVBoxLayout(basic)

        scroll.setWidget(basic)

        self.tabs.addTab(scroll, "Basic")

        self.basic_layout.addWidget(
            QLabel("Text Content")
        )

        self.content = QTextEdit()
        self.content.setMaximumHeight(85)

        self.content.textChanged.connect(
            self.update_text
        )

        self.basic_layout.addWidget(self.content)
        self.caption_animation = QComboBox()
        self.caption_animation.addItems(["highlight", "pop", "karaoke", "none"])
        self.caption_animation.currentTextChanged.connect(lambda v: self.set_style("caption_animation", v))
        self.basic_layout.addWidget(QLabel("Caption animation"))
        self.basic_layout.addWidget(self.caption_animation)

        self.basic_layout.addWidget(
            QLabel("Font")
        )

        self.font = QFontComboBox()

        self.font.currentFontChanged.connect(
            lambda font:
            self.set_style("font", font.family())
        )

        self.basic_layout.addWidget(self.font)

        # Formatting

        formatting = QHBoxLayout()

        for name, key in [
            ("Bold", "bold"),
            ("Italic", "italic"),
            ("Underline", "underline")
        ]:

            check = QCheckBox(name)

            check.toggled.connect(
                lambda value, k=key:
                self.set_style(k, value)
            )

            self.checks[key] = check

            formatting.addWidget(check)

        self.basic_layout.addLayout(formatting)

        self.color_button = QPushButton("Text Color")

        self.color_button.clicked.connect(
            lambda: self.pick_color("color")
        )

        self.basic_layout.addWidget(
            self.color_button
        )

        self.stroke_button = QPushButton("Stroke Color")

        self.stroke_button.clicked.connect(
            lambda: self.pick_color("stroke_color")
        )

        self.basic_layout.addWidget(
            self.stroke_button
        )

        self.add_slider("Font Size", "size", 8, 300, 48)
        self.add_slider("Stroke", "stroke_width", 0, 20, 0)

        self.basic_layout.addWidget(
            QLabel("TRANSFORM")
        )

        self.add_slider("Scale", "scale", 10, 500, 100)
        self.add_slider("Position X", "x", -100, 100, 0)
        self.add_slider("Position Y", "y", -100, 100, 0)
        self.add_slider("Rotation", "rotation", -180, 180, 0)
        self.add_slider("Opacity", "opacity", 0, 100, 100)

        self.basic_layout.addStretch()

        # Animation tab

        animation = QWidget()
        animation_layout = QVBoxLayout(animation)

        self.animations = {}

        options = {
            "animation_in": [
                "None", "Fade In", "Zoom In",
                "Slide Left", "Slide Right",
                "Slide Up", "Typewriter"
            ],

            "animation_out": [
                "None", "Fade Out",
                "Zoom Out", "Slide Down"
            ],

            "animation_loop": [
                "None", "Pulse", "Blink", "Bounce"
            ]
        }

        for key, values in options.items():

            animation_layout.addWidget(
                QLabel(key.replace("_", " ").title())
            )

            combo = QComboBox()
            combo.addItems(values)

            combo.currentTextChanged.connect(
                lambda value, k=key:
                self.set_style(k, value)
            )

            self.animations[key] = combo

            animation_layout.addWidget(combo)

        animation_layout.addWidget(
            QLabel("Animation Duration (ms)")
        )

        self.animation_duration = QSpinBox()

        self.animation_duration.setRange(100, 5000)
        self.animation_duration.setValue(500)

        self.animation_duration.valueChanged.connect(
            lambda value:
            self.set_style("animation_duration", value)
        )

        animation_layout.addWidget(
            self.animation_duration
        )

        animation_layout.addStretch()

        self.tabs.addTab(animation, "Animation")

    def add_slider(
        self, label, key, minimum, maximum, default
    ):

        row = QHBoxLayout()

        title = QLabel(label)
        title.setMinimumWidth(75)

        slider = QSlider(Qt.Horizontal)

        slider.setRange(minimum, maximum)
        slider.setValue(default)

        spin = QSpinBox()

        spin.setRange(minimum, maximum)
        spin.setValue(default)
        spin.setFixedWidth(60)

        slider.valueChanged.connect(spin.setValue)
        spin.valueChanged.connect(slider.setValue)

        spin.valueChanged.connect(
            lambda value, k=key:
            self.set_style(k, value)
        )

        row.addWidget(title)
        row.addWidget(slider, 1)
        row.addWidget(spin)

        self.basic_layout.addLayout(row)

        self.rows[key] = (slider, spin, default)

    def select_text(self, item, items=None):

        from PySide6.QtGui import QFont

        self.loading = True

        self.item = item
        self.items = items or [item]
        self.content.setReadOnly(len(self.items)>1)

        style = item.setdefault("style", {})

        self.content.setPlainText(
            item.get("text", "Default Text")
        )

        self.font.setCurrentFont(
            QFont(style.get("font", "Arial"))
        )

        for key, check in self.checks.items():

            check.setChecked(
                style.get(key, False)
            )

        for key, (slider, spin, default) in self.rows.items():

            value = int(style.get(key, default))

            slider.setValue(value)
            spin.setValue(value)

        for key, combo in self.animations.items():

            combo.setCurrentText(
                style.get(key, "None")
            )

        self.animation_duration.setValue(
            style.get("animation_duration", 500)
        )

        self.caption_animation.setCurrentText(style.get("caption_animation", "highlight"))
        self.caption_animation.setVisible(any(i.get("auto_caption") for i in self.items))
        self.update_colors()

        self.loading = False

    def update_text(self):

        if self.loading or self.item is None:
            return

        text = self.content.toPlainText()

        self.item["text"] = text
        self.item["name"] = text
        if self.item.get("auto_caption"):
            self.item["words"] = [{"text": text, "start": 0, "end": self.item["duration"]}]

        self.changed.emit()

    def set_style(self, key, value):

        if self.loading or self.item is None:
            return

        for item in self.items:
            item.setdefault("style", {})[key] = value

        self.changed.emit()

    def pick_color(self, key):

        if self.item is None:
            return

        style = self.item["style"]

        color = QColorDialog.getColor(
            QColor(style.get(key, "#FFFFFF")),
            self
        )

        if color.isValid():

            self.set_style(key, color.name())
            self.update_colors()

    def update_colors(self):

        if self.item is None:
            return

        style = self.item["style"]

        self.color_button.setStyleSheet(
            f"border: 2px solid {style.get('color', '#FFFFFF')};"
        )

        self.stroke_button.setStyleSheet(
            f"border: 2px solid {style.get('stroke_color', '#000000')};"
        )