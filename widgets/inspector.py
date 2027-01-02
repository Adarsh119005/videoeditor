
from pathlib import Path

from PySide6.QtCore import Qt, Signal

from PySide6.QtWidgets import (
    QWidget, QLabel, QSlider,
    QSpinBox, QVBoxLayout,
    QHBoxLayout, QPushButton,
    QStackedWidget, QTabWidget,
    QScrollArea, QFrame,
    QSizePolicy, QComboBox
)

from core.audio_tracks import list_tracks
from core.editing import duration
from core.media import media_kind
from core.keyframes import get_keyframes
from widgets.batch_controls import MixedNumber, selection_targets, before_edit, mixed, blocked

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

        self.binding = MixedNumber(self.number, self.changed.emit, self.slider)

    def set_value(self, value):
        self.binding.load([int(value)])

    def set_values(self, values):
        self.binding.load([int(v) for v in values])


class Inspector(QWidget):

    changed = Signal(str, str, object)

    def __init__(self, project, bg_controller=None):
        super().__init__()

        self.project = project
        self.bg_controller = bg_controller
        self.bg_panel = None
        self.clip = None
        self.clips = []
        self.target_provider = None
        self.before_change = None
        self.loading = False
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
        self.selection_label = QLabel()
        self.selection_label.setStyleSheet("color: #EBC451; padding: 3px;")
        layout.insertWidget(0, self.selection_label)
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

        self.add_slider(layout, "adjustments", "blur", "Blur", 0, 100)
        self.rows[("adjustments","blur")].setToolTip("Soft blur on this video or still image (0 = off).")
        if self.bg_controller is not None:
            from widgets.background_remover import BackgroundPanel
            self.bg_panel = BackgroundPanel(self.bg_controller)
            layout.addWidget(self.bg_panel)

        layout.addStretch()

    # ---------------- AUDIO ----------------

    def build_audio(self):

        layout = self.create_tab("Audio")

        layout.addWidget(QLabel("Audio track"))
        self.track_box = QComboBox()
        self.track_box.activated.connect(self.update_track)
        layout.addWidget(self.track_box)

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

    def targets(self):
        return selection_targets(self.clip, self.clips, self.target_provider)

    def update_track(self, index):
        targets = self.targets()
        if self.loading or not targets or index < 0:
            return
        # Track numbers/languages can differ between different media sources.
        if len({c.get("path") for c in targets}) != 1:
            return
        if all(c.get("audio_track", 0) == index for c in targets):
            return
        before_edit(self, "audio.track", targets)
        for clip in targets:
            clip["audio_track"] = index
        self.changed.emit("audio", "track", index)

    # ---------------- SPEED ----------------

    def build_speed(self):

        layout = self.create_tab("Speed")

        self.speed_label = QLabel("1.0x")
        layout.addWidget(self.speed_label)

        self.speed_slider = QSlider(Qt.Horizontal)
        self.speed_slider.setRange(25, 400)
        self.speed_slider.setValue(100)
        self.speed_slider.setTracking(False)

        layout.addWidget(self.speed_slider)

        self.speed_slider.valueChanged.connect(self.update_speed)
        self.speed_slider.sliderReleased.connect(self.commit_mixed_speed)
        self.speed_mixed = False

        layout.addStretch()

    def commit_mixed_speed(self):
        if self.speed_mixed:
            self.update_speed(self.speed_slider.value())

    def update_speed(self, value):
        speed = value / 100
        targets = [c for c in self.targets() if media_kind(c) != "image"]
        if self.loading or not targets:
            return
        self.speed_mixed = False
        self.speed_label.setText(f"{speed:.2f}x")
        if all(c.get("speed", 1.0) == speed for c in targets):
            return
        before_edit(self, "speed", targets)
        for clip in targets:
            clip["speed"] = speed
        self.changed.emit("speed", "speed", speed)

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
        self.clips = []
        self.selection_label.hide()
        if self.bg_panel is not None:
            self.bg_panel.select(None)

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

    def select_clip(self, clip_id, clips=None):
        clip = next((c for c in self.project["clips"] if c["id"] == clip_id), None)
        if clip is None:
            self.show_project()
            return

        self.loading = True
        self.clip = ensure_settings(clip)
        self.clips = selection_targets(self.clip, clips or [clip])
        for item in self.clips:
            ensure_settings(item)
        count = len(self.clips)
        self.selection_label.setText(f"{count} clips selected")
        self.selection_label.setVisible(count > 1)
        if self.bg_panel is not None:
            self.bg_panel.select(self.clip if count == 1 else None)

        for (group, key), row in self.rows.items():
            row.set_values([c[group][key] for c in self.clips])

        same_source = len({c.get("path") for c in self.clips}) == 1
        tracks = list_tracks(self.clip["path"]) if same_source else []
        with blocked(self.track_box):
            self.track_box.clear()
            self.track_box.addItems(tracks or ["No audio" if same_source else "Select one media source"])
            indices = [c.get("audio_track", 0) for c in self.clips]
            self.track_box.setPlaceholderText("Mixed")
            self.track_box.setCurrentIndex(-1 if same_source and mixed(indices) else min(indices[0], max(0, len(tracks)-1)))
        self.track_box.setEnabled(same_source and len(tracks)>1)
        self.track_box.setToolTip("" if same_source else "Audio streams depend on the file. Select clips from one source.")

        speeds = [c.get("speed", 1.0) for c in self.clips if media_kind(c)!="image"]
        self.speed_slider.setEnabled(bool(speeds))
        self.speed_mixed = mixed(speeds)
        with blocked(self.speed_slider):
            self.speed_slider.setValue(round((speeds[0] if speeds else 1.0)*100))
        self.speed_label.setText("Mixed speeds" if self.speed_mixed else (f"{speeds[0]:.2f}x" if speeds else "Still image — no speed"))
        self.stack.setCurrentWidget(self.tabs)
        self.loading = False

    def update_value(self, group, key, value):
        targets = self.targets()
        if self.loading or not targets:
            return
        batch = len(targets)>1
        # A batch absolute value applies throughout each clip. Keep keyframe
        # times and other animated properties; only this property's values change.
        changed = any(c.get(group, {}).get(key) != value or
                      (group in ("video","adjustments") and
                       bool(get_keyframes(c,group,key))) for c in targets)
        if not changed:
            return
        before_edit(self, f"{group}.{key}", targets)
        for clip in targets:
            ensure_settings(clip)[group][key] = value
            if batch and group in ("video","adjustments"):
                for frame in get_keyframes(clip,group,key):
                    frame["value"] = value
        self.changed.emit(group, key, value)

    def reset_adjustments(self):
        targets = self.targets()
        if self.loading or not targets:
            return
        before_edit(self, "adjustments.reset", targets)
        for clip in targets:
            clip["adjustments"] = DEFAULT_ADJUSTMENTS.copy()
            clip.get("keyframes", {}).pop("adjustments", None)
        for key, value in DEFAULT_ADJUSTMENTS.items():
            self.rows[("adjustments",key)].set_value(value)
        self.changed.emit("adjustments", "reset", 0)
