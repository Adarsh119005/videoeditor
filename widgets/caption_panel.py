from PySide6.QtCore import Signal

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QComboBox,
    QSpinBox,
    QPushButton,
    QProgressBar
)


from widgets.font_picker import FontSelector


class CaptionPanel(QWidget):

    generateRequested = Signal(object)
    cancelRequested = Signal()

    def __init__(self, parent=None):

        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title = QLabel("AUTO CAPTIONS")

        title.setStyleSheet("""
            color: #EBC451;
            font-size: 14px;
            font-weight: bold;
        """)

        layout.addWidget(title)

        layout.addWidget(QLabel(
            "Automatically recognize speech"
        ))

        # Language

        layout.addWidget(QLabel("Language"))

        self.language = QComboBox()

        self.language.addItem(
            "Auto Detect", None
        )

        self.language.addItem(
            "English", "en"
        )

        self.language.addItem(
            "Hindi (हिंदी)", "hi"
        )

        self.language.addItem("Hinglish (Roman Hindi)", "hi-roman")
        layout.addWidget(self.language)

        # Model

        layout.addWidget(QLabel("AI Model"))

        self.model = QComboBox()

        self._generic_model = "tiny"
        layout.addWidget(self.model)
        self.model_hint = QLabel()
        self.model_hint.setWordWrap(True)
        layout.addWidget(self.model_hint)
        self.language.currentIndexChanged.connect(self.update_models)
        self.model.currentIndexChanged.connect(self.remember_generic_model)
        self.update_models()

        # Words per caption

        layout.addWidget(
            QLabel("Words per caption")
        )

        self.words = QSpinBox()

        self.words.setRange(1, 8)
        self.words.setValue(3)

        layout.addWidget(self.words)

        # Templates

        layout.addWidget(
            QLabel("Caption Template")
        )

        self.template = QComboBox()

        self.template.addItems([
            "Highlight",
            "Pop",
            "Neon",
            "Karaoke",
            "Minimal"
        ])

        layout.addWidget(self.template)

        # Choose the font before recognition, so every generated caption
        # uses the selected family without a second multi-selection edit.
        layout.addWidget(QLabel("Caption font"))
        self.font = FontSelector()
        layout.addWidget(self.font)

        # Generate button

        self.generate_button = QPushButton(
            "Generate Captions"
        )

        self.generate_button.setStyleSheet("""
            QPushButton {
                background: #EBC451;
                color: #171717;
                font-weight: bold;
                padding: 8px;
                border-radius: 4px;
            }

            QPushButton:disabled {
                background: #555555;
                color: #999999;
            }
        """)

        self.generate_button.clicked.connect(
            self.generate
        )

        layout.addWidget(self.generate_button)

        # Status

        self.status = QLabel("Ready")

        self.status.setWordWrap(True)

        layout.addWidget(self.status)

        # Progress bar

        self.progress = QProgressBar()

        self.progress.setRange(0, 100)
        self.progress.setValue(0)

        self.progress.setStyleSheet("""
            QProgressBar {
                background: #303030;
                border: 1px solid #454545;
                border-radius: 4px;
                text-align: center;
                color: white;
                min-height: 20px;
            }

            QProgressBar::chunk {
                background: #B69A43;
                border-radius: 3px;
            }
        """)

        layout.addWidget(self.progress)

        # Cancel

        self.cancel_button = QPushButton(
            "Cancel"
        )

        self.cancel_button.clicked.connect(
            self.cancel
        )

        self.cancel_button.setEnabled(False)

        layout.addWidget(self.cancel_button)
        for widget in (
            self.language,
            self.model,
            self.words,
            self.template
        ):

            widget.setMinimumHeight(28)

        self.generate_button.setMinimumHeight(32)

        self.cancel_button.setMinimumHeight(28)

        self.progress.setMinimumHeight(22)

        layout.setSpacing(6)

        layout.addStretch()

    def remember_generic_model(self, *_):
        model = self.model.currentData()
        if model in ("tiny", "base", "small"):
            self._generic_model = model

    def update_models(self, *_):
        language = self.language.currentData()
        blocked = self.model.blockSignals(True)
        try:
            self.model.clear()
            if language == "hi":
                self.model.addItem("Hindi-specialized Small", "hindi-small")
                self.model_hint.setText(
                    "Hindi script. First use may download ~487 MB."
                )
            elif language == "hi-roman":
                self.model.addItem("Hinglish Swift (INT8)", "hinglish-swift")
                self.model_hint.setText(
                    "Roman Hindi. First use may download ~81 MB."
                )
            else:
                self.model.addItem("Tiny - Fastest", "tiny")
                self.model.addItem("Base - Recommended", "base")
                self.model.addItem("Small - Higher accuracy", "small")
                self.model.setCurrentIndex(max(0, self.model.findData(self._generic_model)))
                self.model_hint.setText("")
            self.model_hint.setVisible(language in ("hi", "hi-roman"))
        finally:
            self.model.blockSignals(blocked)

    def generate(self):

        self.generateRequested.emit({
            "language": self.language.currentData(),
            "model": self.model.currentData(),
            "maximum": self.words.value(),
            "template": self.template.currentText(),
            "font": self.font.current_family()
        })

    def cancel(self):

        self.cancel_button.setEnabled(False)

        self.status.setText("Cancelling...")

        self.cancelRequested.emit()

    def set_running(self, running):

        self.generate_button.setEnabled(
            not running
        )

        self.cancel_button.setEnabled(running)

        self.language.setEnabled(not running)
        self.model.setEnabled(not running)
        self.words.setEnabled(not running)
        self.template.setEnabled(not running)
        self.font.setEnabled(not running)

    def set_progress(self, value):

        if value < 0:

            self.progress.setRange(0, 0)

            self.progress.setFormat(
                "Loading model..."
            )

            self.progress.setTextVisible(False)

        else:

            self.progress.setRange(0, 100)

            self.progress.setTextVisible(True)

            self.progress.setFormat("%p%")

            self.progress.setValue(
                max(0, min(100, value))
            )

    def set_status(self, text):

        self.status.setText(text)