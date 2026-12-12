from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QSlider, QComboBox,
 QCheckBox, QPushButton)
from PySide6.QtCore import Qt, Signal



class SliderRow(QWidget):

    changed = Signal(str, object)

    keyframeClicked = Signal(str)
    previousKeyframe = Signal(str)
    nextKeyframe = Signal(str)

    def __init__(
        self, name, lo, hi, default,
        suffix="", animatable=False
    ):
        super().__init__()

        self.name = name
        self.default = default
        self.suffix = suffix
        self.animatable = animatable

        self.value_label = QLabel(
            f"{default}{suffix}"
        )

        self.value_label.setObjectName("value")

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(lo, hi)
        self.slider.setValue(default)

        top = QHBoxLayout()

        top.addWidget(QLabel(name))
        top.addStretch(1)
        top.addWidget(self.value_label)

        self.prev_key = QPushButton("‹")
        self.key_btn = QPushButton("◇")
        self.next_key = QPushButton("›")

        
        for btn in (
            self.prev_key,
            self.key_btn,
            self.next_key
        ):
            btn.setFixedSize(24, 24)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setVisible(self.animatable)
            btn.setEnabled(False)

            btn.setStyleSheet("""
                QPushButton {
                    background: transparent;
                    border: none;
                    padding: 0px;
                    margin: 0px;
                    color: #dddddd;
                    font-size: 16px;
                }

                QPushButton:hover {
                    background: #41454d;
                    border-radius: 4px;
                    color: #ffffff;
                }

                QPushButton:disabled {
                    color: #777777;
                }
            """)

            top.addWidget(btn)


        self.key_btn.setToolTip(
            "Add / Remove keyframe"
        )

        self.prev_key.setToolTip(
            "Previous keyframe"
        )

        self.next_key.setToolTip(
            "Next keyframe"
        )

        self.key_btn.clicked.connect(
            lambda: self.keyframeClicked.emit(self.name)
        )

        self.prev_key.clicked.connect(
            lambda: self.previousKeyframe.emit(self.name)
        )

        self.next_key.clicked.connect(
            lambda: self.nextKeyframe.emit(self.name)
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(2)

        lay.addLayout(top)
        lay.addWidget(self.slider)

        self.slider.valueChanged.connect(
            self._on_change
        )

    def _on_change(self, v):

        self.value_label.setText(
            f"{v}{self.suffix}"
        )

        self.changed.emit(self.name, v)

    def value(self):
        return self.slider.value()

    def set_silent(self, v):

        v = round(v)

        if self.slider.value() == v:
            return

        old = self.slider.blockSignals(True)

        self.slider.setValue(v)

        self.slider.blockSignals(old)

        self.value_label.setText(
            f"{self.slider.value()}{self.suffix}"
        )

    def set_keyframe_state(
        self,
        active=False,
        animated=False,
        enabled=True,
        has_prev=False,
        has_next=False
    ):

        if not self.animatable:
            return
        state = (
            active,
            animated,
            enabled,
            has_prev,
            has_next
        )

        if getattr(self, "_last_key_state", None) == state:
            return

        self._last_key_state = state
        self.key_btn.setEnabled(enabled)

        self.prev_key.setEnabled(
            enabled and has_prev
        )

        self.next_key.setEnabled(
            enabled and has_next
        )

        self.key_btn.setText(
            "◆" if active else "◇"
        )

        color = (
            "#f5c542" if active
            else "#4389ee" if animated
            else "#999999"
        )

        style = f"""
            QPushButton {{
                color: {color};
                font-size: 16px;
                background: transparent;
                border: none;
                padding: 0px;
                margin: 0px;
            }}

            QPushButton:hover {{
                background: #41454d;
                border-radius: 4px;
            }}

            QPushButton:disabled {{
                color: #777777;
            }}
        """

        if self.key_btn.styleSheet() != style:
            self.key_btn.setStyleSheet(style)

    def reset(self):
        self.slider.setValue(self.default)



class ComboRow(QWidget):
    changed = Signal(str, object)

    def __init__(self, name, items):
        super().__init__()
        self.name = name
        self.combo = QComboBox()
        self.combo.addItems(items)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(2)
        lay.addWidget(QLabel(name))
        lay.addWidget(self.combo)
        self.combo.currentTextChanged.connect(lambda t: self.changed.emit(self.name, t))

    def reset(self):
        self.combo.setCurrentIndex(0)


class CheckRow(QCheckBox):
    changed = Signal(str, object)

    def __init__(self, name):
        super().__init__(name)
        self.name = name
        self.toggled.connect(lambda v: self.changed.emit(self.name, v))

    def reset(self):
        self.setChecked(False)
