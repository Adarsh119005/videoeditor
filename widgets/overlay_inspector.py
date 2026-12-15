from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSlider,
    QSpinBox,
    QPushButton
)


class OverlayInspector(QWidget):

    changed = Signal()

    def __init__(self, parent=None):

        super().__init__(parent)

        self.item = None
        self.loading = False
        self.rows = {}

        self.layout = QVBoxLayout(self)

        self.layout.addWidget(
            QLabel("OVERLAY SETTINGS")
        )

        self.name = QLabel()
        self.name.setWordWrap(True)

        self.layout.addWidget(self.name)

        self.add_slider("Scale", "scale", 1, 500, 50)
        self.add_slider("Position X", "x", -100, 100, 0)
        self.add_slider("Position Y", "y", -100, 100, 0)
        self.add_slider("Rotation", "rotation", -180, 180, 0)
        self.add_slider("Opacity", "opacity", 0, 100, 100)

        reset = QPushButton("Reset Transform")

        reset.clicked.connect(
            self.reset_settings
        )

        self.layout.addWidget(reset)
        self.layout.addStretch()

    def add_slider(
        self, name, key, minimum, maximum, default
    ):

        row = QHBoxLayout()

        label = QLabel(name)
        label.setMinimumWidth(75)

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
            self.set_value(k, value)
        )

        row.addWidget(label)
        row.addWidget(slider, 1)
        row.addWidget(spin)

        self.layout.addLayout(row)

        self.rows[key] = (
            slider,
            spin,
            default
        )

    def select_overlay(self, item):

        self.loading = True
        self.item = item

        self.name.setText(
            item.get("name", "Overlay")
        )

        style = item.setdefault("style", {})

        for key, (slider, spin, default) in self.rows.items():

            value = int(
                style.get(key, default)
            )

            slider.setValue(value)
            spin.setValue(value)

        self.loading = False

    def set_value(self, key, value):

        if self.loading or self.item is None:
            return

        self.item.setdefault("style", {})[key] = value

        self.changed.emit()

    def reset_settings(self):

        if self.item is None:
            return

        for key, (slider, spin, default) in self.rows.items():

            spin.setValue(default)