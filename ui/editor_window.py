import json
from pathlib import Path
from PySide6.QtCore import Qt,Signal,QTimer,QUrl,QSize,QMimeData
from PySide6.QtWidgets import (QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QSplitter,QLabel,QPushButton,QLineEdit,QMessageBox,QFileDialog,QListWidget,QSlider)
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtGui import QDrag
from widgets.icons import get_icon
from theme import ACCENT
from config import AUTOSAVE_INTERVAL
from core.editing import duration,locate,append_clip,split
from engine.playback import Playback
from widgets.timeline import Timeline
from widgets.inspector import Inspector
from core.keyframes import (
    add_keyframe,
    remove_keyframe,
    get_keyframes,
    keyframe_times,
    evaluate_group
)
from core.adjustments import ensure_settings
from core.text import add_text
from core.overlays import add_overlay

from core.tracks import (
    get_item,
    delete_item
)
from PySide6.QtWidgets import QInputDialog
from widgets.text_panel import TextPanel
from widgets.text_inspector import TextInspector
from widgets.text_overlay import TextOverlay

from PySide6.QtWidgets import QTabWidget, QStackedWidget
from widgets.image_overlay import ImageOverlay
from widgets.overlay_inspector import OverlayInspector
from widgets.editor_style import EDITOR_STYLE
from widgets.preview_container import PreviewContainer

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGraphicsView
)

from PySide6.QtGui import QPainter


class MediaList(QListWidget):
    def startDrag(self, actions):
        if self.currentRow()<0:return
        mime=QMimeData();mime.setData('application/x-editor-media',str(self.currentRow()).encode());drag=QDrag(self);drag.setMimeData(mime);drag.exec(Qt.CopyAction)

class EditorWindow(QMainWindow):

    returnHome = Signal()

    VIDEO_EXT = {
        '.mp4', '.mov', '.mkv',
        '.avi', '.webm', '.m4v'
    }

    AUDIO_EXT = {
        '.mp3', '.wav', '.aac',
        '.m4a', '.flac', '.ogg'
    }

    IMAGE_EXT = {
        '.png', '.jpg', '.jpeg',
        '.webp', '.bmp', '.gif'
    }
    def __init__(self,manager,project):
        super().__init__();self.manager=manager;self.project=project;self._last_saved=self.snapshot();self._closing=False
        self.setWindowTitle(project['name']);self.resize(1200,750)
        root=QWidget();self.setCentralWidget(root);main=QVBoxLayout(root)
        bar=QHBoxLayout();main.addLayout(bar)
        back=QPushButton('← Home');back.clicked.connect(self.close);bar.addWidget(back)
        self.setWindowTitle(project['name'])
        self.setStyleSheet(EDITOR_STYLE)

        self.setMinimumSize(1000, 650)

        self.project.setdefault("aspect_ratio", "Original")
        self.project.setdefault("preview_quality", "Medium")
        self.project.setdefault("fps", 30)
        self.name=QLineEdit(project['name']);self.name.editingFinished.connect(self.rename);bar.addWidget(self.name);bar.addStretch()
        self.saved=QLabel('Saved');bar.addWidget(self.saved)
        self.engine=Playback(project,self)
        self.text_overlays = [
            TextOverlay(self.engine.a.widget),
            TextOverlay(self.engine.b.widget)
        ]
        self.image_overlays = [
            ImageOverlay(self.engine.a.widget),
            ImageOverlay(self.engine.b.widget)
        ]
        self.text_timer = QTimer(self)

        self.text_timer.setInterval(33)

        self.text_timer.timeout.connect(
            self.update_text_preview
        )

        self.text_timer.start()
        self.probe=QMediaPlayer(self);self.probe.mediaStatusChanged.connect(self.probe_status);self.probe.errorOccurred.connect(self.probe_error);self.queue=[];self.current=None
        vertical=QSplitter(Qt.Vertical);main.addWidget(vertical,1);top=QSplitter(Qt.Horizontal);vertical.addWidget(top)
        media=QWidget();media.setObjectName("editorPanel");ml=QVBoxLayout(media);ml.addWidget(QLabel('MEDIA'))
        imp=QPushButton('＋ Import Media');imp.clicked.connect(self.import_media);ml.addWidget(imp)
        self.library=MediaList();self.library.setDragEnabled(True);ml.addWidget(self.library,1)
        add=QPushButton('Add to timeline');add.clicked.connect(self.add_clip);ml.addWidget(add);self.library.itemDoubleClicked.connect(lambda _:self.add_clip());
        self.left_tabs = QTabWidget()

        self.left_tabs.addTab(media, "Media")

        self.text_panel = TextPanel()

        self.left_tabs.addTab(
            self.text_panel,
            "Text"
        )

        self.text_panel.styleSelected.connect(
            self.add_styled_text
        )

        top.addWidget(self.left_tabs)
        preview=QWidget();preview.setObjectName("editorPanel");pl=QVBoxLayout(preview);pl.addWidget(QLabel('PREVIEW'));
        self.preview_container = PreviewContainer(
            self.engine.widget
        )

        pl.addWidget(
            self.preview_container,
            1
        )

        self.preview_container.set_ratio(
            self.project.get("aspect_ratio", "Original")
        )
        controls=QHBoxLayout();pl.addLayout(controls)
        self.time=QLabel('00:00');controls.addWidget(self.time);controls.addStretch()
        self.play=self.icon_button('play','Play / Pause',self.engine.toggle);self.play.setShortcut('Space');controls.addWidget(self.play);controls.addStretch()
        self.engine.playbackStateChanged.connect(self.update_play_icon)
        vol=QSlider(Qt.Horizontal);vol.setRange(0,100);vol.setValue(70);vol.setFixedWidth(80);vol.valueChanged.connect(lambda v:self.engine.audio.setVolume(v/100));controls.addWidget(vol)
                # Preview quality

        self.quality_combo = QComboBox()

        self.quality_combo.addItems([
            "Low",
            "Medium",
            "High",
            "Full"
        ])

        self.quality_combo.setFixedWidth(80)

        self.quality_combo.setCurrentText(
            self.project.get("preview_quality", "Medium")
        )

        self.quality_combo.currentTextChanged.connect(
            self.change_preview_quality
        )

        controls.addWidget(self.quality_combo)

        # Aspect ratio

        self.ratio_combo = QComboBox()

        self.ratio_combo.addItems([
            "Original",
            "16:9",
            "9:16",
            "1:1",
            "4:3",
            "3:4",
            "4:5",
            "21:9"
        ])

        self.ratio_combo.setFixedWidth(85)

        self.ratio_combo.setCurrentText(
            self.project.get("aspect_ratio", "Original")
        )

        self.ratio_combo.currentTextChanged.connect(
            self.change_aspect_ratio
        )

        controls.addWidget(self.ratio_combo)

        # Fullscreen

        self.fullscreen_button = QPushButton("⛶")

        self.fullscreen_button.setFixedSize(30, 28)

        self.fullscreen_button.setToolTip(
            "Toggle fullscreen"
        )

        self.fullscreen_button.clicked.connect(
            self.toggle_fullscreen
        )

        controls.addWidget(self.fullscreen_button)

        self.change_preview_quality(
            self.quality_combo.currentText()
        )
        top.addWidget(preview)

        self.inspector = Inspector(self.project)

        self.text_inspector = TextInspector()

        self.right_stack = QStackedWidget()
        self.right_stack.setObjectName("editorPanel")
        self.right_stack.addWidget(
            self.inspector
        )

        self.right_stack.addWidget(
            self.text_inspector
        )
        self.overlay_inspector = OverlayInspector()

        self.right_stack.addWidget(
            self.overlay_inspector
        )

        self.overlay_inspector.changed.connect(
            self.text_changed
        )

        self.text_inspector.changed.connect(
            self.text_changed
        )

        top.addWidget(self.right_stack)

        top.setSizes([300, 580, 320])

        top.setStretchFactor(0, 0)
        top.setStretchFactor(1, 1)
        top.setStretchFactor(2, 0)

        top.setHandleWidth(6)

        top.setChildrenCollapsible(False)

        top.setStretchFactor(0, 0)
        top.setStretchFactor(1, 1)
        top.setStretchFactor(2, 0)

        top.setChildrenCollapsible(False)
        top.setHandleWidth(5)

        self.inspector.changed.connect(
            self.inspector_changed
        )
        bottom=QWidget();bl=QVBoxLayout(bottom);vertical.addWidget(bottom);
        vertical.setSizes([420, 300])

        vertical.setHandleWidth(7)

        vertical.setStretchFactor(0, 1)
        vertical.setStretchFactor(1, 0)

        vertical.setChildrenCollapsible(False)
        tools=QHBoxLayout();bl.addLayout(tools)
        for icon,label,fn in [('split','Split',self.split_clip),('trim_left','Trim left',lambda:self.trim(True)),('trim_right','Trim right',lambda:self.trim(False)),('delete','Delete clip',self.delete_clip)]:
            button=self.icon_button(icon,label,fn);tools.addWidget(button)
            if icon=='split':button.setShortcut('Ctrl+B')
        self.prev_key = QPushButton("◀◆")
        self.prev_key.setToolTip("Previous keyframe")
        self.prev_key.clicked.connect(
            lambda: self.jump_keyframe(-1)
        )
        tools.addWidget(self.prev_key)


        self.add_key = QPushButton("◇")
        self.add_key.setToolTip("Add keyframe")
        self.add_key.setFixedSize(32, 32)
        self.add_key.clicked.connect(
            self.add_current_keyframe
        )
        tools.addWidget(self.add_key)


        self.remove_key = QPushButton("◆−")
        self.remove_key.setToolTip("Remove keyframe")
        self.remove_key.clicked.connect(
            self.delete_current_keyframe
        )
        tools.addWidget(self.remove_key)


        self.next_key = QPushButton("◆▶")
        self.next_key.setToolTip("Next keyframe")
        self.next_key.clicked.connect(
            lambda: self.jump_keyframe(1)
        )
        tools.addWidget(self.next_key)
        self.text_button = QPushButton("+ Text")

        self.text_button.clicked.connect(
            self.add_text_layer
        )

        tools.addWidget(self.text_button)

        self.overlay_button = QPushButton("+ Overlay")

        self.overlay_button.clicked.connect(
            self.add_overlay_layer
        )

        tools.addWidget(self.overlay_button)
        tools.addStretch();tools.addWidget(QLabel('Zoom'));zoom=QSlider(Qt.Horizontal);zoom.setRange(10,300);zoom.setValue(60);zoom.setFixedWidth(120);tools.addWidget(zoom)
        self.timeline=Timeline(project);bl.addWidget(self.timeline,1);zoom.valueChanged.connect(self.timeline.set_zoom)
        self.timeline.selected.connect(
            self.select_video
        )
        self.timeline.layerSelected.connect(
            self.select_layer
        )

        self.timeline.layerEdited.connect(
            self.edit_layer
        )

        self.timeline.overlayDropped.connect(
            self.drop_overlay
        )
        self.timeline.seekRequested.connect(lambda t:self.engine.seek(t,False));self.timeline.editRequested.connect(self.timeline_edit);self.timeline.mediaDropped.connect(self.drop_media)
        self.engine.changed.connect(self.on_time);self.engine.error.connect(lambda s:self.saved.setText('Playback: '+s))
        self.refresh_library();self.engine.seek(int(project.get('playhead',0)*1000),False)
        self.timer=QTimer(self);self.timer.setInterval(AUTOSAVE_INTERVAL);self.timer.timeout.connect(self.save);self.timer.start()
    def icon_button(self,name,tooltip,callback):
        b=QPushButton();b.setObjectName('iconButton');b.setIcon(get_icon(name));b.setIconSize(QSize(18,18));b.setFixedSize(32,32);b.setToolTip(tooltip);b.clicked.connect(callback);return b
    def update_play_icon(self,state):
        self.play.setIcon(get_icon('pause' if state==QMediaPlayer.PlaybackState.PlayingState else 'play',ACCENT))
    def insertion_index(self,t):
        start=0
        for i,c in enumerate(self.project['clips']):
            length=c['out']-c['in']
            if t<start+length/2:return i
            start+=length
        return len(self.project['clips'])
    def selected_keyframe_clip(self):

        selected = self.timeline.canvas.selection

        for index, clip in enumerate(
            self.project["clips"]
        ):

            if clip["id"] == selected:

                start = self.engine.clip_start(index)

                length = clip["out"] - clip["in"]

                local_time = max(
                    0,
                    min(
                        self.engine.t - start,
                        length - 1
                    )
                )

                return index, clip, local_time

        return None


    def add_current_keyframe(self):

        hit = self.selected_keyframe_clip()

        if not hit:
            return

        self.engine.pause()

        index, clip, local_time = hit

        ensure_settings(clip)

        for group in ("video", "adjustments"):

            settings = evaluate_group(
                clip,
                group,
                local_time
            )

            for key, value in settings.items():

                add_keyframe(
                    clip,
                    group,
                    key,
                    local_time,
                    value
                )

        self.engine.seek(
            self.engine.clip_start(index) + local_time,
            False
        )

        self.add_key.setText("◆")

        self.timeline.canvas.update()

        self.save()


    def delete_current_keyframe(self):

        hit = self.selected_keyframe_clip()

        if not hit:
            return

        index, clip, local_time = hit

        self.engine.pause()

        for group, properties in (
            clip.get("keyframes", {}).items()
        ):

            for key in properties:

                remove_keyframe(
                    clip,
                    group,
                    key,
                    local_time
                )

        self.engine.apply_clip_settings()

        self.add_key.setText("◇")

        self.timeline.canvas.update()

        self.save()


    def jump_keyframe(self, direction):

        hit = self.selected_keyframe_clip()

        if not hit:
            return

        index, clip, local_time = hit

        times = keyframe_times(clip)

        if direction < 0:

            targets = [
                t for t in times
                if t < local_time
            ]

            if not targets:
                return

            target = max(targets)

        else:

            targets = [
                t for t in times
                if t > local_time
            ]

            if not targets:
                return

            target = min(targets)

        self.engine.seek(
            self.engine.clip_start(index) + target,
            False
        )
    def inspector_changed(self, group, key, value):

        self.saved.setText("Unsaved changes")

        if group not in ("video", "adjustments"):
            return

        hit = self.selected_keyframe_clip()

        if not hit:
            return

        index, clip, local_time = hit

        if self.engine.index != index:

            self.engine.seek(
                self.engine.clip_start(index) + local_time,
                False
            )

        if key == "reset":

            clip.get("keyframes", {}).pop(
                group, None
            )

        elif get_keyframes(clip, group, key):

            add_keyframe(
                clip,
                group,
                key,
                local_time,
                value
            )

            self.add_key.setText("◆")

        self.engine.apply_clip_settings()

        self.timeline.canvas.update()

    def add_text_layer(self):

        self.engine.pause()

        text, ok = QInputDialog.getMultiLineText(
            self,
            "Add Text",
            "Enter your text:",
            "Default Text"
        )

        if not ok or not text.strip():
            return

        item = add_text(
            self.project,
            self.engine.t,
            3000
        )

        item["text"] = text
        item["name"] = text

        self.timeline.canvas.selection = item["id"]

        self.inspector.show_project()

        self.timeline.refresh()

        self.timeline.ensureVisible(
            int(self.timeline.canvas.x(self.engine.t)),
            0,
            20,
            10
        )

        self.save()

    def add_overlay_layer(self):

        index = self.library.currentRow()

        if index < 0:

            QMessageBox.information(
                self,
                "Overlay",
                "Select an image or video from Media."
            )

            return

        self.drop_overlay(
            index,
            self.engine.t
        )

    def drop_overlay(self, index, t):

        media = self.project["media"]

        if not 0 <= index < len(media):
            return

        source = media[index]

        if source.get("type") == "audio":

            QMessageBox.information(
                self,
                "Overlay",
                "Select an image or video."
            )

            return

        self.engine.pause()

        item = add_overlay(
            self.project,
            source,
            t
        )

        self.timeline.canvas.selection = item["id"]

        self.select_layer(item["id"])

        self.update_text_preview()

        self.timeline.refresh()

        self.timeline.ensureVisible(
            int(self.timeline.canvas.x(t)),
            0,
            20,
            10
        )

        self.save()

    def select_layer(self, item_id):

        item = get_item(
            self.project,
            item_id
        )

        if item is None:
            return

        self.add_key.setText("◇")

        if item["type"] == "text":

            self.text_inspector.select_text(item)

            self.right_stack.setCurrentWidget(
                self.text_inspector
            )

        elif item["type"] == "overlay":

            self.overlay_inspector.select_overlay(item)

            self.right_stack.setCurrentWidget(
                self.overlay_inspector
            )

        else:

            self.right_stack.setCurrentWidget(
                self.inspector
            )

            self.inspector.show_project()

    def edit_layer(self, change):

        mode, item_id, delta, t = change

        item = get_item(
            self.project,
            item_id
        )

        if not item:
            return

        self.engine.pause()

        start = item["start"]
        length = item["duration"]

        is_video = (
            item.get("media_type") == "video"
        )

        if mode == "layer_move":

            item["start"] = max(
                0,
                start + delta
            )

        elif mode == "layer_left":

            shift = max(
                -start,
                min(delta, length - 100)
            )

            if is_video:

                source_in = item.get("source_in", 0)

                shift = max(
                    -source_in,
                    shift
                )

                item["source_in"] = source_in + shift

            item["start"] = start + shift
            item["duration"] = length - shift

        elif mode == "layer_right":

            new_length = max(
                100,
                length + delta
            )

            if is_video:

                source_length = next(
                    (
                        media["duration"]
                        for media in self.project["media"]
                        if media["path"] == item["path"]
                    ),
                    length + item.get("source_in", 0)
                )

                new_length = min(
                    new_length,
                    source_length - item.get("source_in", 0)
                )

            item["duration"] = new_length

        self.timeline.refresh()

        self.update_text_preview()

        self.save()
    def add_text_layer(self):

        self.left_tabs.setCurrentWidget(
            self.text_panel
        )

    def add_styled_text(self, style):

        self.engine.pause()

        item = add_text(
            self.project,
            self.engine.t,
            3000
        )

        item["style"].update(style)

        item["style"].setdefault("scale", 100)

        self.timeline.canvas.selection = item["id"]

        self.timeline.refresh()

        self.select_layer(item["id"])

        self.update_text_preview()

        self.timeline.ensureVisible(
            int(self.timeline.canvas.x(self.engine.t)),
            0,
            20,
            10
        )

        self.save()

    def select_video(self, clip_id):

        self.right_stack.setCurrentWidget(
            self.inspector
        )

        self.inspector.select_clip(clip_id)

    def select_layer(self, item_id):

        item = get_item(
            self.project,
            item_id
        )

        if item is None:
            return

        self.add_key.setText("◇")

        if item["type"] == "text":

            self.text_inspector.select_text(item)

            self.right_stack.setCurrentWidget(
                self.text_inspector
            )

        else:

            self.right_stack.setCurrentWidget(
                self.inspector
            )

            self.inspector.show_project()

    def text_changed(self):

        self.saved.setText("Unsaved changes")

        self.timeline.canvas.update()

        self.update_text_preview()

    def update_text_preview(self):

        t = self.engine.t

        for overlay in self.text_overlays:

            overlay.update(
                self.project,
                t
            )

        for overlay in self.image_overlays:

            overlay.update(
                self.project,
                t
            )

    def change_aspect_ratio(self, ratio):

        self.project["aspect_ratio"] = ratio

        self.preview_container.set_ratio(ratio)

        self.update_text_preview()

        if hasattr(self, "inspector"):

            if not self.timeline.canvas.selection:
                self.inspector.show_project()

        self.saved.setText("Unsaved changes")

    def change_preview_quality(self, quality):

        self.project["preview_quality"] = quality

        smooth = quality in ("High", "Full")
        antialias = quality != "Low"

        for slot in (self.engine.a, self.engine.b):

            surface = slot.widget

            surface.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform,
                smooth
            )

            surface.setRenderHint(
                QPainter.RenderHint.Antialiasing,
                antialias
            )

            surface.setRenderHint(
                QPainter.RenderHint.TextAntialiasing,
                True
            )

            surface.viewport().update()

        self.saved.setText("Unsaved changes")

    def toggle_fullscreen(self):

        if self.isFullScreen():

            self.showNormal()

        else:

            self.showFullScreen()
    def drop_media(self,i,t):
        if not 0<=i<len(self.project['media']):return
        self.engine.pause();index=self.insertion_index(t);append_clip(self.project,self.project['media'][i]);c=self.project['clips'].pop();self.project['clips'].insert(index,c);self.timeline.canvas.selection=c['id'];self.edited(sum(x['out']-x['in'] for x in self.project['clips'][:index]))
    def timeline_edit(self,change):
        mode,i,delta,t=change;clips=self.project['clips']
        if not 0<=i<len(clips):return
        self.engine.pause();c=clips[i];start=sum(x['out']-x['in'] for x in clips[:i])
        if mode=='move':
            target=self.insertion_index(t);clips.pop(i);target-=int(target>i);clips.insert(target,c);start=sum(x['out']-x['in'] for x in clips[:target])
        elif mode=='left':c['in']=max(0,min(c['out']-100,c['in']+delta))
        elif mode=='right':
            limit=next((m['duration'] for m in self.project['media'] if m['path']==c['path']),c['out']);c['out']=max(c['in']+100,min(limit,c['out']+delta))
        self.edited(start)
    def import_media(self):

        video_ext = self.VIDEO_EXT
        audio_ext = self.AUDIO_EXT
        image_ext = self.IMAGE_EXT

        all_ext = video_ext | audio_ext | image_ext

        def make_filter(extensions):
            return " ".join(
                "*" + e for e in sorted(extensions)
            )

        filters = (
            f"All Media ({make_filter(all_ext)});;"
            f"Videos ({make_filter(video_ext)});;"
            f"Audio ({make_filter(audio_ext)});;"
            f"Images ({make_filter(image_ext)});;"
            "All Files (*.*)"
        )

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Import Media",
            "",
            filters
        )

        if not paths:
            return

        existing = {
            m["path"] for m in self.project["media"]
        }

        for path in paths:

            if (
                path in existing
                or path in self.queue
                or path == self.current
            ):
                continue

            ext = Path(path).suffix.lower()

            if ext in image_ext:

                self.project["media"].append({
                    "path": path,
                    "name": Path(path).name,
                    "duration": 5000,
                    "type": "image"
                })

                existing.add(path)

            elif ext in video_ext or ext in audio_ext:

                self.queue.append(path)

        self.refresh_library()
        self.save()

        if self.current is None:
            self.next_probe()
    def next_probe(self):
        if not self.queue:self.current=None;return
        self.current=self.queue.pop(0);self.probe.setSource(QUrl.fromLocalFile(self.current))
    def probe_status(self, status):

        if not self.current:
            return
        if status != QMediaPlayer.MediaStatus.LoadedMedia:
            return
        d = self.probe.duration()
        path = self.current
        self.current = None
        ext = Path(path).suffix.lower()
        media_type = (
            "audio"
            if ext in self.AUDIO_EXT
            else "video"
        )
        if d > 0:
            self.project["media"].append({
                "path": path,
                "name": Path(path).name,
                "duration": d,
                "type": media_type
            })
            self.refresh_library()
            self.save()
        else:
            self.saved.setText(
                "Could not read duration"
            )
        QTimer.singleShot(0, self.next_probe)
    def probe_error(self,error,message):
        if self.current:self.current=None;self.saved.setText('Import failed: '+message);QTimer.singleShot(0,self.next_probe)
    def refresh_library(self):
        self.library.clear();self.library.addItems([m['name'] for m in self.project['media']])
    def add_clip(self):
        i=self.library.currentRow()
        if i<0:return
        self.engine.pause();t=duration(self.project);append_clip(self.project,self.project['media'][i]);self.edited(t)
    def edited(self,t):
        self.engine.index=None;self.engine.seek(min(t,duration(self.project)),False);self.timeline.refresh();self.inspector.select_clip(self.timeline.canvas.selection);self.save()
    def split_clip(self):
        if get_item(
            self.project,
            self.timeline.canvas.selection
        ):
            return
        self.engine.pause();t=self.engine.t
        if split(self.project,t):self.edited(t)
    def trim(self,left):
        if get_item(
            self.project,
            self.timeline.canvas.selection
        ):
            return
        self.engine.pause();t=self.engine.t;hit=locate(self.project,t)
        if not hit:return
        i,c,start=hit;cut=c['in']+t-start
        if min(cut-c['in'],c['out']-cut)<100:return
        c['in' if left else 'out']=cut;self.edited(start if left else t)
    def delete_clip(self):

        self.engine.pause()

        selected = self.timeline.canvas.selection

        # Delete text or overlay
        item = get_item(
            self.project,
            selected
        )

        if item:

            delete_item(
                self.project,
                selected
            )

            self.timeline.canvas.selection = ""
            self.right_stack.setCurrentWidget(
                self.inspector
            )

            self.text_inspector.item = None
            self.inspector.show_project()

            self.timeline.refresh()

            self.save()

            return

        # Delete main video
        clips = self.project["clips"]

        i = next(
            (
                i for i, c in enumerate(clips)
                if c["id"] == selected
            ),
            None
        )

        if i is None:

            hit = locate(
                self.project,
                self.engine.t
            )

            if not hit:
                return

            i = hit[0]

        start = sum(
            c["out"] - c["in"]
            for c in clips[:i]
        )

        clips.pop(i)

        self.timeline.canvas.selection = ""

        self.inspector.show_project()

        self.edited(start)
    def on_time(self, t):

        self.timeline.set_time(t)

        s = t // 1000

        self.time.setText(
            f"{s // 60:02d}:{s % 60:02d}"
        )

        self.project["playhead"] = t / 1000

        hit = self.selected_keyframe_clip()

        if hit:

            index, clip, local_time = hit

            start = self.engine.clip_start(index)
            end = start + clip["out"] - clip["in"]

            exists = (
                start <= t < end
                and local_time in keyframe_times(clip)
            )

            self.add_key.setText(
                "◆" if exists else "◇"
            )

        else:

            self.add_key.setText("◇")
    def rename(self):
        self.project['name']=self.name.text().strip() or self.project['name'];self.name.setText(self.project['name']);self.setWindowTitle(self.project['name']);self.save()
    def snapshot(self):return json.dumps({k:v for k,v in self.project.items() if k!='updated_at'},sort_keys=True)
    def save(self):
        if self.engine.want_play:return True
        self.project['duration']=duration(self.project)/1000;current=self.snapshot()
        if current==self._last_saved:return True
        try:self.manager.save_project(self.project);self._last_saved=current;self.saved.setText('Saved');return True
        except Exception as e:self.saved.setText('Save failed: '+str(e));return False
    def closeEvent(self,event):
        self.engine.pause();self.project['name']=self.name.text().strip() or self.project['name']
        if not self.save():event.ignore();QMessageBox.warning(self,'Save failed','Could not save project');return
        self.text_timer.stop();self.timer.stop();self.current=None;self.queue.clear();self.probe.stop();self.engine.player.stop();event.accept()
        if not self._closing:self._closing=True;self.returnHome.emit()
