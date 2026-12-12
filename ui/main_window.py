import os
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QPushButton, QLabel,
    QListWidget, QListWidgetItem, QFileDialog, QComboBox, QSlider, QTabWidget,
    QScrollArea, QFrame
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtCore import Qt, QMimeData, QUrl
from PySide6.QtWidgets import QAbstractItemView
from theme import STYLE
from utils import (RATIOS, AUDIO_EXT, VIDEO_EXT, LIVE_VIDEO, IMAGE_DURATION,
                   fmt, make_panel, probe_duration)
from core.project import Project
from widgets.preview import PreviewWidget
from widgets.timeline import TimelineView
from widgets.inspector import SliderRow, ComboRow, CheckRow
from ui.playback import PlaybackEngine

FILE_FILTER = ("Media files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mp3 *.wav *.m4a *.aac *.flac "
               "*.ogg *.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff *.svg *.ico);;All files (*)")


class MediaList(QListWidget):
    """Media library. Items can be dragged onto the timeline."""
    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)

    def mimeData(self, items):
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(i.data(Qt.UserRole)) for i in items])
        return md

class VideoEditor(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle("Video Editor")
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1280, screen.width() - 40), min(800, screen.height() - 60))
        self.setStyleSheet(STYLE)

        self.project = Project()
        self.settings = {}      # inspector values (used at export later)
        self.anim_rows = {}

        self.anim_defaults = {
            "Scale": 100,
            "Position X": 0,
            "Position Y": 0,
            "Rotation": 0,
            "Opacity": 100,
            "Brightness": 0,
            "Contrast": 0,
            "Saturation": 0,
            "Sharpen": 0,
            "Temperature": 0,
            "Vignette": 0,
            "Volume": 100,
            "Music volume": 100,
        }
        self.images = {}        # path -> QImage cache for overlays

        self.engine = PlaybackEngine(self.project)
        self.preview = PreviewWidget()
        self.engine.sink.videoFrameChanged.connect(self.preview.set_frame)
        self.engine.timeChanged.connect(self.on_time)
        self.engine.playingChanged.connect(lambda p: self.play_btn.setText("⏸" if p else "▶"))

        # ---------- media panel (left) ----------
        self.import_btn = QPushButton("＋  Import Media")
        self.media_list = MediaList()
        self.media_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.media_list.setTextElideMode(Qt.ElideRight)
        hint = QLabel("Drag an item onto the timeline (or double-click)")
        hint.setObjectName("hint")
        media_body = QWidget()
        ml = QVBoxLayout(media_body)
        ml.setContentsMargins(8, 8, 8, 8)
        ml.addWidget(self.import_btn)
        ml.addWidget(self.media_list, stretch=1)
        ml.addWidget(hint)
        media_panel = make_panel("MEDIA", media_body)

        # ---------- preview panel (center) ----------
        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setObjectName("time")
        self.prev_btn = QPushButton("\u23EE\uFE0E")  # ⏮ (text style)
        self.play_btn = QPushButton("\u25B6\uFE0E")  # ▶
        self.next_btn = QPushButton("\u23ED\uFE0E")   # ⏭
        for b in (self.prev_btn, self.play_btn, self.next_btn):
            b.setObjectName("transport")
            b.setFlat(True)
            b.setCursor(Qt.PointingHandCursor)

        self.ratio_box = QComboBox()
        self.ratio_box.addItems(RATIOS.keys())
        self.ratio_box.currentTextChanged.connect(lambda t: self.on_setting("Ratio", t))
        self.fit_box = QComboBox()
        self.fit_box.addItems(["Fill (crop)", "Fit (bars)"])
        self.fit_box.currentIndexChanged.connect(lambda i: self.on_setting("Frame", i == 1))
        self.fps_box = QComboBox()
        self.fps_box.addItems(["30 fps", "60 fps"])
        self.fps_box.currentIndexChanged.connect(lambda i: self.on_setting("FPS", 30 if i == 0 else 60))
        self.settings["FPS"] = 30
        self.quality_box = QComboBox()
        self.quality_box.addItems(["144p", "Low", "Medium", "High", "Full", "4K"])
        self.quality_box.setCurrentText("Medium")
        self.quality_box.currentTextChanged.connect(lambda t: self.on_setting("Quality", t))
        right_side = QHBoxLayout()
        right_side.addStretch(1)
        right_side.addWidget(self.quality_box)
        right_side.addWidget(self.ratio_box)
        right_side.addWidget(self.fit_box)
        right_side.addWidget(self.fps_box)
        controls = QHBoxLayout()
        controls.addWidget(self.time_label, stretch=1)
        controls.addWidget(self.prev_btn)
        controls.addWidget(self.play_btn)
        controls.addWidget(self.next_btn)
        controls.addLayout(right_side, stretch=1)

        preview_body = QWidget()
        pl = QVBoxLayout(preview_body)
        pl.setContentsMargins(8, 8, 8, 8)
        pl.addWidget(self.preview, stretch=1)
        pl.addLayout(controls)
        preview_panel = make_panel("PREVIEW", preview_body)

        # ---------- inspector (right): Video / Adjust / Audio / Overlay ----------
        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_tab([
        ComboRow(
            "Speed",
            ["1x", "0.25x", "0.5x", "2x", "4x"]
        ),

        SliderRow(
            "Scale", 10, 300, 100, "%",
            animatable=True
        ),

        SliderRow(
            "Position X", -100, 100, 0, "%",
            animatable=True
        ),

        SliderRow(
            "Position Y", -100, 100, 0, "%",
            animatable=True
        ),

        SliderRow(
            "Rotation", -180, 180, 0, "°",
            animatable=True
        ),

        SliderRow(
            "Opacity", 0, 100, 100, "%",
            animatable=True
        ),

        CheckRow("Remove background"),

    ]), "Video")
        self.tabs.addTab(self.build_tab([
            SliderRow(
                "Brightness", -100, 100, 0,
                animatable=True
            ),
            SliderRow("Contrast", -100, 100, 0),
            SliderRow("Saturation", -100, 100, 0),
            SliderRow("Sharpen", 0, 100, 0),
            SliderRow("Temperature", -100, 100, 0),
            SliderRow("Vignette", 0, 100, 0),
        ]), "Adjust")
        self.tabs.addTab(self.build_tab([
            SliderRow("Volume", 0, 200, 100, "%"),
            SliderRow("Music volume", 0, 100, 100, "%"),
            SliderRow("Fade in", 0, 5, 0, " s"),
            SliderRow("Fade out", 0, 5, 0, " s"),
            ComboRow("Effect", ["None", "Echo", "Deep voice", "High pitch", "Robot", "Reverb"]),
            CheckRow("Mute"),
        ]), "Audio")

        # overlay tab: edits the selected image clip
        self.ov_rows = {
            "scale": SliderRow("Size", 5, 200, 40, "%"),
            "x": SliderRow("X position", -100, 100, 0, "%"),
            "y": SliderRow("Y position", -100, 100, 0, "%"),
            "opacity": SliderRow("Opacity", 0, 100, 100, "%"),
        }
        ov_page = QWidget()
        ol = QVBoxLayout(ov_page)
        ol.setContentsMargins(12, 12, 12, 12)
        for attr, row in self.ov_rows.items():
            ol.addWidget(row)
            row.changed.connect(lambda _n, v, a=attr: self.on_overlay_change(a, v))
        ol.addStretch(1)
        self.ov_index = self.tabs.addTab(self.make_scroll(ov_page), "Overlay")
        self.tabs.setTabEnabled(self.ov_index, False)
        inspector_panel = make_panel("INSPECTOR", self.tabs)

        top = QSplitter(Qt.Horizontal)

        top.addWidget(media_panel)
        top.addWidget(preview_panel)
        top.addWidget(inspector_panel)

        top.setHandleWidth(8)
        top.setChildrenCollapsible(False)

        media_panel.setMinimumWidth(120)
        preview_panel.setMinimumWidth(250)
        inspector_panel.setMinimumWidth(150)

        top.setStretchFactor(0, 0)
        top.setStretchFactor(1, 1)
        top.setStretchFactor(2, 0)

        top.setSizes([240, 700, 310])

        self.top_splitter = top

        # ---------- timeline panel (bottom) ----------
        self.timeline = TimelineView(self.project)
        self.engine.playingChanged.connect(
            self.timeline.canvas.thumbs.set_playing
        )
        toolbar = QHBoxLayout()
        tools = [("✂ Split", self.split), ("Trim Left", self.trim_left),
                 ("Trim Right", self.trim_right), ("Delete", self.delete_clip),
                 ("Mute clip", self.mute_clip),
                 ("Reverse", lambda: self.todo("Reverse")), ("Freeze", lambda: self.todo("Freeze"))]
        for name, fn in tools:
            b = QPushButton(name)
            b.clicked.connect(fn)
            toolbar.addWidget(b)
        toolbar.addStretch(1)
        toolbar.addWidget(QLabel("Zoom"))
        self.insert_btn = QPushButton("⇄ Insert mode")
        self.insert_btn.setCheckable(True)
        self.insert_btn.setChecked(True)
        self.insert_btn.toggled.connect(self.set_insert_mode)
        self.add_ov_btn = QPushButton("＋ Overlay track")
        self.add_ov_btn.clicked.connect(self.add_overlay_track)
        toolbar.addWidget(self.add_ov_btn)
        toolbar.addWidget(self.insert_btn)
        self.tl_zoom = QSlider(Qt.Horizontal)
        self.tl_zoom.setRange(8, 1200)
        self.tl_zoom.setValue(40)
        self.tl_zoom.setFixedWidth(140)
        self.tl_zoom.valueChanged.connect(self.timeline.set_zoom)
        toolbar.addWidget(self.tl_zoom)

        self.status = QLabel("Ready")
        self.export_btn = QPushButton("Export")
        self.export_btn.setObjectName("accent")
        footer = QHBoxLayout()
        footer.addWidget(self.status, stretch=1)
        footer.addWidget(self.export_btn)   # bottom-right corner

        tl_body = QWidget()
        tl = QVBoxLayout(tl_body)
        tl.setContentsMargins(8, 8, 8, 8)
        tl.addLayout(toolbar)
        tl.addWidget(self.timeline)
        tl.addLayout(footer)
        timeline_panel = make_panel("TIMELINE", tl_body)

        top.setHandleWidth(8)
        top.setChildrenCollapsible(False)
        self.timeline_panel = timeline_panel

        main = QSplitter(Qt.Vertical)
        main.addWidget(top)
        main.addWidget(timeline_panel)
        main.setHandleWidth(8)
        main.setChildrenCollapsible(False)
        main.setStretchFactor(0, 1)       # extra height goes to the top panel
        main.setStretchFactor(1, 0)
        self.main_splitter = main
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.addWidget(main)

        # ---------- connections ----------
        self.import_btn.clicked.connect(self.import_media)
        self.media_list.itemDoubleClicked.connect(self.add_again)
        self.play_btn.clicked.connect(self.engine.toggle)
        self.prev_btn.clicked.connect(lambda: self.engine.seek(0))
        self.next_btn.clicked.connect(lambda: self.engine.seek(self.project.total_duration()))
        self.export_btn.clicked.connect(lambda: self.todo("Export"))
        self.timeline.seekRequested.connect(self.engine.seek)
        self.timeline.clipSelected.connect(self.on_clip_selected)
        self.timeline.trackToggled.connect(self.on_track_toggled)
        self.timeline.clipsChanged.connect(self.after_edit)
        self.timeline.mediaDropped.connect(self.on_media_dropped)
        self.timeline.zoomChanged.connect(self._sync_zoom_slider)
    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_fitted", False):
            self._fitted = True
            need = self.timeline_panel.sizeHint().height()      # real height the timeline needs
            self.timeline_panel.setMinimumHeight(150)
            self.main_splitter.setSizes([450, 250])
    def set_insert_mode(self, on):
        self.timeline.canvas.insert_mode = on
        self.status.setText("Insert mode ON: dropping a clip pushes the others" if on
                        else "Insert mode OFF: clips can overlap freely")

    def add_overlay_track(self):
        n = self.timeline.add_overlay_track()
        self.timeline._set_track(f"OV{n}")
        self.status.setText(f"Added overlay track OV{n}. Drop images on it.")

    def _sync_zoom_slider(self, v):
        self.tl_zoom.blockSignals(True)
        self.tl_zoom.setValue(v)
        self.tl_zoom.blockSignals(False)

    
    def animation_clip(self, name):

        clip = self.timeline.selected_clip()

        if clip is None:
            return None

        if name == "Music volume":
            return clip if clip.track == "A2" else None

        if name == "Volume" and clip.track == "A1":
            return next(
                (
                    c for c in self.project.group(clip)
                    if c.track == "V1"
                ),
                None
            )

        return clip if clip.track == "V1" else None


    def local_time(self, clip):

        return clip.src_in + max(
            0.0,
            min(
                self.engine.t - clip.start,
                clip.duration
            )
        )


    def toggle_keyframe(self, name):
        if self.engine.playing:
            self.engine.pause()
        clip = self.animation_clip(name)

        if clip is None:
            self.status.setText("Select a compatible clip")
            return

        if not clip.start <= self.engine.t < clip.end:
            self.status.setText("Move playhead inside clip")
            return

        t = self.local_time(clip)

        row = self.anim_rows[name]

        if clip.has_keyframe(name, t):

            value = clip.animated_value(
                name, t, row.default
            )

            clip.remove_keyframe(name, t)

            clip.properties[name] = value

            self.status.setText(
                f"{name} keyframe removed"
            )

        else:

            clip.add_keyframe(
                name, t, row.value()
            )

            self.status.setText(
                f"{name} keyframe added"
            )

        canvas = self.timeline.canvas

        rect = canvas.clip_rect(clip).toAlignedRect()

        visible = canvas.visibleRegion().boundingRect()

        canvas.update(rect.intersected(visible))
        self.update_animation(self.engine.t)
        self.update_keyframe_ui()


    def previous_keyframe(self, name):

        clip = self.animation_clip(name)

        if clip is None:
            return

        track = clip.keyframes.get(name)

        if track is None:
            return

        t = track.previous(
            self.local_time(clip)
        )

        if t is not None and clip.src_in <= t < clip.src_out:
            self.engine.seek(
                clip.start + t - clip.src_in
            )


    def next_keyframe(self, name):

        clip = self.animation_clip(name)

        if clip is None:
            return

        track = clip.keyframes.get(name)

        if track is None:
            return

        t = track.next(
            self.local_time(clip)
        )

        if t is not None and clip.src_in <= t < clip.src_out:
            self.engine.seek(
                clip.start + t - clip.src_in
            )


    def update_keyframe_ui(self):

        for name, row in self.anim_rows.items():

            clip = self.animation_clip(name)

            if clip is None:
                row.set_keyframe_state(enabled=False)
                continue

            t = self.local_time(clip)

            track = clip.keyframes.get(name)

            animated = bool(track and track.frames)

            active = bool(track and track.has(t))

            prev = track.previous(t) if track else None
            nxt = track.next(t) if track else None

            inside = clip.start <= self.engine.t < clip.end

            row.set_keyframe_state(
                active=active and inside,
                animated=animated,
                enabled=inside,
                has_prev=prev is not None and prev >= clip.src_in,
                has_next=nxt is not None and nxt < clip.src_out
            )

            value = clip.animated_value(
                name,
                t,
                self.anim_defaults[name]
            )

            row.set_silent(value)

    # =================================================================
    #  Inspector
    # =================================================================
    
    def build_tab(self, widgets):

        page = QWidget()

        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(4)

        for w in widgets:

            lay.addWidget(w)

            w.changed.connect(self.on_setting)

            if isinstance(w, SliderRow) and w.animatable:

                self.anim_rows[w.name] = w

                w.keyframeClicked.connect(
                    self.toggle_keyframe
                )

                w.previousKeyframe.connect(
                    self.previous_keyframe
                )

                w.nextKeyframe.connect(
                    self.next_keyframe
                )

        reset = QPushButton("Reset")

        reset.clicked.connect(
            lambda: [w.reset() for w in widgets]
        )

        lay.addStretch(1)
        lay.addWidget(reset)

        return self.make_scroll(page)



    

    
    def update_animation(self, t):

        clip = self.project.clip_at("V1", t)

        if clip is None:
            return

        # Only lightweight transform properties
        defaults = {
            "Scale": 100,
            "Position X": 0,
            "Position Y": 0,
            "Rotation": 0,
            "Opacity": 100
        }

        local = clip.src_in + t - clip.start

        params = {}

        for name, default in defaults.items():

            params[name] = clip.animated_value(
                name, local, default
            )

        # Skip unnecessary rendering
        if getattr(self, "_last_anim_params", None) == params:
            return

        self._last_anim_params = params.copy()

        # Preserve existing effects
        current = dict(self.preview.params)
        current.update(params)

        self.preview.set_params(current)





    def make_scroll(self, page):
        """Wrap an inspector page in a scroll area so it can be shrunk."""
        page.setObjectName("inspPage")
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setStyleSheet("QScrollArea { background:#26272b; } QWidget#inspPage { background:#26272b; }")
        area.setWidget(page)
        return area

    def on_setting(self, name, value):
        self.settings[name] = value
        if name in self.anim_rows:

            clip = self.animation_clip(name)

            if clip is None:
                self.status.setText("Select a compatible clip")
                return

            t = self.local_time(clip)

            track = clip.keyframes.get(name)

            if track and track.frames:

                if not clip.start <= self.engine.t < clip.end:
                    return

                # Automatically add keyframe
                clip.add_keyframe(name, t, value)

            else:
                clip.properties[name] = value

            self.update_animation(self.engine.t)
            self.update_keyframe_ui()
            canvas = self.timeline.canvas

            rect = canvas.clip_rect(clip).toAlignedRect()

            visible = canvas.visibleRegion().boundingRect()

            canvas.update(rect.intersected(visible))

            return

        note = ""
        if name in LIVE_VIDEO:
            self.preview.set_params(self.settings)
        elif name == "Ratio":
            self.preview.set_ratio(RATIOS[value])
        elif name == "Frame":
            self.preview.set_fit(value)
        elif name == "Speed":
            self.engine.set_speed(float(value.rstrip("x")))
        elif name == "Volume":
            self.engine.video_volume = min(value, 100) / 100
            self.engine.apply_audio()
            if value > 100:
                note = " (preview max is 100%, export will boost it)"
        elif name == "Music volume":
            self.engine.music_volume = value / 100
            self.engine.apply_audio()
        elif name == "Mute":
            self.engine.mute_all = value
            self.engine.apply_audio()
        elif name == "FPS":
            self.engine.set_fps(value)
            self.timeline.canvas.fps = value
            self.timeline.canvas.update()
            note = " (export will use this frame rate)"
        elif name == "Quality":
            self.preview.set_quality(value)
            note = " (preview only, export keeps full quality)"
        else:  # Remove background, Fade in/out, Effect
            note = " (applied at export, not live)"
        self.status.setText(f"{name} = {value}{note}")

    def on_overlay_change(self, attr, value):
        clip = self.timeline.selected_clip()
        if clip and clip.kind == "image":
            setattr(clip, attr, value)
            self.update_layers(self.engine.t)

    # =================================================================
    #  Importing
    # =================================================================
    def get_image(self, path):
        if path not in self.images:
            img = QImage(path)
            if img.isNull():
                self.images[path] = None
            else:
                if img.width() > 1280:
                    img = img.scaledToWidth(1280, Qt.SmoothTransformation)
                self.images[path] = img
        return self.images[path]

    def import_media(self):
        """Import only fills the media list. Nothing goes on the timeline."""
        paths, _ = QFileDialog.getOpenFileNames(self, "Import media", "", FILE_FILTER)
        for path in paths:
            self.add_to_library(path)

    def kind_of(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext in AUDIO_EXT:
            return "audio"
        if ext in VIDEO_EXT:
            return "video"
        if self.get_image(path) is not None:
            return "image"
        return "video" if probe_duration(path) else "?"

    def add_to_library(self, path):
        name = os.path.basename(path)
        for i in range(self.media_list.count()):          # skip duplicates
            if self.media_list.item(i).data(Qt.UserRole) == path:
                return
        kind = self.kind_of(path)
        if kind == "?":
            self.status.setText(f"Can't open {name} (unsupported file)")
            return
        icon = {"video": "▣", "audio": "♪", "image": "▨"}[kind]
        item = QListWidgetItem(f"{icon}  {name}")
        item.setData(Qt.UserRole, path)
        self.media_list.addItem(item)
        self.status.setText(f"Imported {name}. Drag it onto the timeline.")

    def add_again(self, item):                 # double-click: add at the playhead
        self.add_path(item.data(Qt.UserRole))
        self.after_edit()

    def on_media_dropped(self, path, t, track):
        self.add_to_library(path)
        new = self.add_path(path, at=t, track=track)
        if new is not None and self.timeline.canvas.insert_mode:
            self.timeline.canvas._insert_drop(new)
        self.after_edit()

    def add_path(self, path, at=None, track=None):
        name = os.path.basename(path)
        kind = self.kind_of(path)
        if kind == "?":
            self.status.setText(f"Can't open {name} (unsupported file)")
            return None
        t = self.engine.t if at is None else at
        if kind == "image":
            ov = track if (track and track.startswith("OV")) else self.timeline.selected_track()
            if not (ov and ov.startswith("OV")):
                ov = "OV1"
            new = self.project.add_image(path, name, IMAGE_DURATION, t, ov)
        else:
            dur = probe_duration(path)
            if not dur:
                self.status.setText(f"Can't read {name}")
                return None
            if kind == "video":
                new = self.project.add_video(path, name, dur)[0]
            else:
                new = self.project.add_audio(path, name, dur, t)
        if at is not None:
            self.project.move_free(new, t)
        self.timeline.select_clip(new)
        self.on_clip_selected(new)
        self.status.setText(f"Added {name} to the timeline")
        return new
    # =================================================================
    #  Editing tools (they work on the selected clip / track)
    # =================================================================
    def after_edit(self):
        self.timeline.refresh()
        self.engine.refresh()

    def todo(self, name):
        self.status.setText(f"{name}: coming in the next step")

    def split(self):
        t = self.engine.t
        clip = self.timeline.selected_clip()
        track = None if clip else self.timeline.selected_track()
        pieces = self.project.split(t, clip=clip, track=track)
        if pieces:
            self.status.setText("Split at playhead (nothing removed)")
            self.after_edit()
        else:
            self.status.setText("Move the playhead inside a clip to split it")

    def trim_left(self):
        clip = self.timeline.selected_clip()
        if clip and self.project.trim_left(clip, self.engine.t):
            self.status.setText("Removed everything before the playhead")
            self.after_edit()
        else:
            self.status.setText("Select a clip and put the playhead inside it")

    def trim_right(self):
        clip = self.timeline.selected_clip()
        if clip and self.project.trim_right(clip, self.engine.t):
            self.status.setText("Removed everything after the playhead")
            self.after_edit()
        else:
            self.status.setText("Select a clip and put the playhead inside it")

    def delete_clip(self):
        clip = self.timeline.selected_clip()
        if not clip:
            self.status.setText("Select a clip first")
            return
        self.project.delete(clip)
        self.timeline.select_clip(None)
        self.on_clip_selected(None)
        self.status.setText("Clip deleted")
        self.after_edit()

    def mute_clip(self):
        clip = self.timeline.selected_clip()
        if not clip or clip.kind == "image":
            self.status.setText("Select a video or audio clip to mute it")
            return
        state = self.project.toggle_clip_mute(clip)
        self.status.setText("Clip muted" if state else "Clip unmuted")
        self.engine.apply_audio()
        self.timeline.refresh()

    def on_track_toggled(self, track):
        pj = self.project
        pj.track_muted[track] = not pj.track_muted[track]
        is_vis = track.startswith("OV") or track == "V1"
        off = pj.track_muted[track]
        verb = ("hidden" if off else "visible") if is_vis else ("muted" if off else "unmuted")
        self.status.setText(f"Track {track} {verb}")
        self.engine.apply_audio()
        self.update_layers(self.engine.t, force=True)
        self.timeline.refresh()

    def on_clip_selected(self, clip):
        self.update_keyframe_ui()
        if clip is None:
            self.tabs.setTabEnabled(self.ov_index, False)
            return
        self.status.setText(f"Selected: {clip.name}  ({clip.track})")
        is_image = clip.kind == "image"
        self.tabs.setTabEnabled(self.ov_index, is_image)
        if is_image:
            for attr, row in self.ov_rows.items():
                row.set_silent(getattr(clip, attr))
            self.tabs.setCurrentIndex(self.ov_index)
        elif self.tabs.currentIndex() == self.ov_index:
            self.tabs.setCurrentIndex(0)

    # =================================================================
    #  Time / preview layers
    # =================================================================
    
    def on_time(self, t):

        self.timeline.set_time(
            t, follow=self.engine.playing
        )

        text = f"{fmt(t)} / {fmt(self.project.total_duration())}"

        if self.time_label.text() != text:
            self.time_label.setText(text)

        self.update_layers(t)

        # Lightweight animation
        self.update_animation(t)

        # Update inspector only when paused
        if not self.engine.playing:
            self.update_keyframe_ui()


    def update_layers(self, t, force=False):
        pj = self.project

        v = pj.clip_at("V1", t)

        self.preview.set_video_visible(
            v is not None and not pj.track_muted["V1"]
        )

        ovs = [
            c for c in pj.clips
            if c.kind == "image"
            and c.start <= t < c.end
            and not pj.track_muted.get(c.track, False)
        ]

        if not ovs:
            self.preview.set_overlays(
                [], (), force=force
            )
            return

        ovs.sort(key=lambda c: int(c.track[2:]))

        sig = tuple(
            (c.id, c.track, c.scale, c.x, c.y, c.opacity)
            for c in ovs
        )

        if not force and sig == self.preview._ov_sig:
            return

        items = []

        for c in ovs:
            img = self.get_image(c.path)

            if img is not None:
                items.append(
                    (img, c.scale, c.x, c.y, c.opacity)
                )

        self.preview.set_overlays(
            items, sig, force=force
        )
