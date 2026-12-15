
from pathlib import Path

from PySide6.QtCore import Qt, Signal

from PySide6.QtWidgets import (
    QWidget, QLabel, QSlider,
    QSpinBox, QVBoxLayout,
    QHBoxLayout, QPushButton,
    QStackedWidget, QTabWidget,
    QScrollArea, QFrame,
    QSizePolicy
)

from core.editing import duration

from core.adjustments import (
    ensure_settings,
    DEFAULT_ADJUSTMENTS
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QWidget,
    QPushButton
)

class SliderRow(QWidget):

    changed = Signal(int)

    def __init__(self, name, minimum, maximum, value=0):
        super().__init__()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(4)

        top = QHBoxLayout()
        layout.addLayout(top)

        self.label = QLabel(name)
        top.addWidget(self.label)
        top.addStretch()

        self.number = QSpinBox()
        self.number.setRange(minimum, maximum)
        self.number.setFixedWidth(58)
        self.number.setValue(value)

        top.addWidget(self.number)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(minimum, maximum)
        self.slider.setValue(value)

        layout.addWidget(self.slider)

        self.slider.valueChanged.connect(
            self.number.setValue
        )

        self.number.valueChanged.connect(
            self.slider.setValue
        )

        self.slider.valueChanged.connect(
            self.changed.emit
        )

    def set_value(self, value):

        self.slider.blockSignals(True)
        self.number.blockSignals(True)

        self.slider.setValue(int(value))
        self.number.setValue(int(value))

        self.slider.blockSignals(False)
        self.number.blockSignals(False)


class Inspector(QWidget):

    changed = Signal(str, str, object)

    def __init__(self, project):
        super().__init__()

        self.project = project
        self.clip = None
        self.rows = {}

        self.setMinimumWidth(245)

        self.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Expanding
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        # Project details
        self.details = QWidget()
        self.details_layout = QVBoxLayout(self.details)

        self.details_layout.setContentsMargins(
            10, 10, 10, 10
        )

        self.stack.addWidget(self.details)

        # Clip inspector
        self.tabs = QTabWidget()
        self.stack.addWidget(self.tabs)

        self.build_video()
        self.build_audio()
        self.build_speed()
        self.build_adjustments()

        self.show_project()

    # ---------------- SCROLLABLE TAB ----------------

    def create_tab(self, name):

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        scroll.setFrameShape(
            QFrame.Shape.NoFrame
        )

        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        content = QWidget()
        layout = QVBoxLayout(content)

        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        scroll.setWidget(content)
        self.tabs.addTab(scroll, name)

        return layout

    # ---------------- SLIDER ----------------

    def add_slider(
        self, layout, group, key,
        name, minimum, maximum, default=0
    ):

        row = SliderRow(
            name, minimum, maximum, default
        )

        layout.addWidget(row)

        self.rows[(group, key)] = row

        row.changed.connect(
            lambda value, g=group, k=key:
                self.update_value(g, k, value)
        )

    # ---------------- VIDEO ----------------

    def build_video(self):

        layout = self.create_tab("Video")

        layout.addWidget(QLabel("Transform"))

        self.add_slider(
            layout, "video", "scale",
            "Scale", 10, 500, 100
        )

        self.add_slider(
            layout, "video", "x",
            "Position X", -100, 100
        )

        self.add_slider(
            layout, "video", "y",
            "Position Y", -100, 100
        )

        self.add_slider(
            layout, "video", "rotation",
            "Rotation", -180, 180
        )

        self.add_slider(
            layout, "video", "opacity",
            "Opacity", 0, 100, 100
        )

        layout.addStretch()

    # ---------------- AUDIO ----------------

    def build_audio(self):

        layout = self.create_tab("Audio")

        self.add_slider(
            layout, "audio", "volume",
            "Volume", 0, 200, 100
        )

        self.add_slider(
            layout, "audio", "fade_in",
            "Fade in (seconds)", 0, 10
        )

        self.add_slider(
            layout, "audio", "fade_out",
            "Fade out (seconds)", 0, 10
        )

        layout.addStretch()

    # ---------------- SPEED ----------------

    def build_speed(self):

        layout = self.create_tab("Speed")

        self.speed_label = QLabel("1.0x")
        layout.addWidget(self.speed_label)

        self.speed_slider = QSlider(Qt.Horizontal)
        self.speed_slider.setRange(25, 400)
        self.speed_slider.setValue(100)

        layout.addWidget(self.speed_slider)

        self.speed_slider.valueChanged.connect(
            self.update_speed
        )

        layout.addStretch()

    def update_speed(self, value):

        speed = value / 100

        self.speed_label.setText(f"{speed:.2f}x")

        if self.clip is None:
            return

        self.clip["speed"] = speed

        self.changed.emit(
            "speed", "speed", speed
        )

    # ---------------- ADJUSTMENTS ----------------

    def build_adjustments(self):

        layout = self.create_tab("Adjust")

        header = QHBoxLayout()

        header.addWidget(QLabel("Basic adjustment"))
        header.addStretch()

        reset = QPushButton("Reset")
        reset.clicked.connect(self.reset_adjustments)

        header.addWidget(reset)
        layout.addLayout(header)

        controls = [
            ("temperature", "Temperature", -100, 100),
            ("tint", "Tint", -100, 100),
            ("saturation", "Saturation", -100, 100),
            ("exposure", "Exposure", -100, 100),
            ("contrast", "Contrast", -100, 100),
            ("highlights", "Highlights", -100, 100),
            ("brilliance", "Brilliance", -100, 100),
            ("sharpen", "Sharpen", 0, 150),
            ("clarity", "Clarity", 0, 100),
            ("particles", "Particles / Grain", 0, 100),
            ("fade", "Fade", 0, 100),
            ("vignette", "Vignette", -100, 100)
        ]

        for key, name, minimum, maximum in controls:

            self.add_slider(
                layout,
                "adjustments",
                key,
                name,
                minimum,
                maximum
            )

        layout.addStretch()

    # ---------------- PROJECT DETAILS ----------------

    def show_project(self):

        from core.editing import duration

        self.clip = None

        while self.details_layout.count():

            item = self.details_layout.takeAt(0)

            if item.widget():
                item.widget().deleteLater()

        panel = QFrame()

        panel.setObjectName("projectDetailsCard")

        panel.setStyleSheet("""
            QFrame#projectDetailsCard {
                background: #222222;
                border: 1px solid #393939;
                border-radius: 5px;
            }

            QLabel {
                background: transparent;
                border: none;
            }
        """)

        layout = QGridLayout(panel)

        layout.setContentsMargins(12, 12, 12, 12)
        layout.setVerticalSpacing(14)
        layout.setHorizontalSpacing(12)

        title = QLabel("Project Details")

        title.setStyleSheet("""
            color: #EBC451;
            font-size: 13px;
            font-weight: bold;
        """)

        layout.addWidget(title, 0, 0, 1, 2)

        separator = QFrame()

        separator.setFrameShape(
            QFrame.Shape.HLine
        )

        separator.setStyleSheet(
            "color: #404040;"
        )

        layout.addWidget(separator, 1, 0, 1, 2)

        seconds = duration(self.project) // 1000

        rows = [
            ("Name", self.project.get("name", "Untitled")),

            ("Duration",
             f"{seconds // 60:02d}:{seconds % 60:02d}"),

            ("Media files",
             str(len(self.project.get("media", [])))),

            ("Total clips",
             str(len(self.project.get("clips", [])))),

            ("Aspect ratio",
             self.project.get("aspect_ratio", "Original")),

            ("Frame rate",
             f"{self.project.get('fps', 30)} FPS"),

            ("Preview quality",
             self.project.get("preview_quality", "Medium")),

            ("Timeline name", "Timeline 01"),

            ("Arrange layers", "Automatic")
        ]

        for row, (name, value) in enumerate(rows, 2):

            label = QLabel(name)

            label.setStyleSheet(
                "color: #929292;"
            )

            value_label = QLabel(str(value))

            value_label.setWordWrap(True)

            value_label.setStyleSheet(
                "color: #DDDDDD;"
            )

            layout.addWidget(label, row, 0)

            layout.addWidget(value_label, row, 1)

        layout.setColumnStretch(1, 1)

        self.details_layout.addWidget(panel)

        self.details_layout.addStretch()

        self.stack.setCurrentIndex(0)

    # ---------------- SELECT CLIP ----------------

    def select_clip(self, clip_id):

        clip = next(
            (
                c for c in self.project["clips"]
                if c["id"] == clip_id
            ),
            None
        )

        if clip is None:
            self.show_project()
            return

        self.clip = ensure_settings(clip)

        for (group, key), row in self.rows.items():

            row.set_value(
                self.clip[group][key]
            )

        speed = self.clip["speed"]

        self.speed_slider.blockSignals(True)

        self.speed_slider.setValue(
            int(speed * 100)
        )

        self.speed_label.setText(f"{speed:.2f}x")

        self.speed_slider.blockSignals(False)

        self.stack.setCurrentWidget(self.tabs)

    # ---------------- UPDATE ----------------

    def update_value(self, group, key, value):

        if self.clip is None:
            return

        self.clip[group][key] = value

        self.changed.emit(group, key, value)

    # ---------------- RESET ----------------

    def reset_adjustments(self):

        if self.clip is None:
            return

        self.clip["adjustments"] = (
            DEFAULT_ADJUSTMENTS.copy()
        )

        for key, value in DEFAULT_ADJUSTMENTS.items():

            self.rows[
                ("adjustments", key)
            ].set_value(value)

        self.changed.emit(
            "adjustments", "reset", 0
        )
