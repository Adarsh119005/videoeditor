from PySide6.QtWidgets import QMenu
from engine.layer_audio import LayerAudio
from engine.audio_device import device_id
from core.tracks import add_item
from copy import deepcopy
from time import monotonic
from uuid import uuid4
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import QApplication, QAbstractSpinBox, QTextEdit, QPlainTextEdit
from core.tracks import ensure_tracks, find_free_track, text_edit_bounds, move_main_to_overlay, place_visual_item, resolve_audio_collisions
import json
from pathlib import Path
from PySide6.QtCore import Qt,Signal,QTimer,QUrl,QSize
from PySide6.QtWidgets import (QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QSplitter,QLabel,QPushButton,QLineEdit,QMessageBox,QFileDialog,QSlider)
from PySide6.QtMultimedia import QMediaPlayer
from widgets.icons import get_icon
from widgets.media_library import MediaList
from PySide6.QtWidgets import QScrollArea
from theme import ACCENT
from config import AUTOSAVE_INTERVAL
from core.editing import duration,main_duration,locate,append_clip,split,clip_duration,clip_speed
from core.media import media_kind,normalize_media_tracks,add_audio,AUDIO_EXT,IMAGE_EXT,VIDEO_EXT
from widgets.audio_inspector import AudioInspector
from engine.playback import Playback
from engine.proxy import PROFILE_LABEL
from widgets.timeline import Timeline
from widgets.inspector import Inspector, FxPanel, BeatWorker
from core.edit_tools import source_range, read_draft, merge_presets, load_presets, save_presets
from core import manual_fx as mfx
from core.keyframes import (
    add_keyframe,
    remove_keyframe,
    get_keyframes,
    keyframe_times,
    evaluate_group
)
from core.adjustments import ensure_settings
from core.audio_mix import audio_settings
from core.text import add_text
from core.overlays import add_overlay, overlay_style, trim_overlay_keyframes, DEFAULT_OVERLAY_STYLE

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
from widgets.video_overlay import VideoOverlays
from widgets.overlay_inspector import OverlayInspector
from widgets.background_remover import BackgroundController
from widgets.editor_style import EDITOR_STYLE
from widgets.preview_container import PreviewContainer

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGraphicsView
)

from PySide6.QtGui import QPainter
from widgets.caption_panel import CaptionPanel
from widgets.caption_renderer import CaptionRenderer

from engine.transcription_worker import (
    TranscriptionWorker
)

from core.captions import create_captions

class EditorWindow(QMainWindow):

    returnHome = Signal()

    VIDEO_EXT = VIDEO_EXT
    AUDIO_EXT = AUDIO_EXT
    IMAGE_EXT = IMAGE_EXT
    def __init__(self,manager,project):
        super().__init__();self.manager=manager;self.project=project;normalize_media_tracks(project);self._last_saved="";self._closing=False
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
        self.cache_button=QPushButton("Render cache")
        self.cache_button.setMinimumWidth(145)
        bar.addWidget(self.cache_button)
        self.export_button = QPushButton("↑  Export")
        self.export_button.setMinimumSize(100, 34)
        self.export_button.setStyleSheet("QPushButton {background:#EBC451;color:#171717;font-weight:bold;border-radius:6px;padding:6px 14px;} QPushButton:hover {background:#FFDA70;}")
        self.export_button.clicked.connect(self.open_export)
        bar.addWidget(self.export_button)
        self.engine=Playback(project,self)
        self.audio_output_button = QPushButton("Audio output")
        self.audio_output_menu = QMenu(self.audio_output_button)
        self.audio_output_button.setMenu(self.audio_output_menu)
        bar.insertWidget(bar.indexOf(self.cache_button), self.audio_output_button)
        self.audio_output_menu.aboutToShow.connect(self.populate_audio_outputs)
        self.engine.audio_router.changed.connect(self.refresh_audio_output_label)
        self.refresh_audio_output_label()
        self.layer_audio = LayerAudio(self.engine)
        self.video_overlays=VideoOverlays(self.engine)
        self.text_overlays = [
            TextOverlay(self.engine.a.widget),
            TextOverlay(self.engine.b.widget)
        ]
        self.caption_renderers = [
            CaptionRenderer(self.engine.a.widget),
            CaptionRenderer(self.engine.b.widget)
        ]

        self.caption_worker = None
        self.beat_worker = None
        self.caption_options = {}
        self.image_overlays = [
            ImageOverlay(self.engine.a.widget),
            ImageOverlay(self.engine.b.widget)
        ]
        self._last_overlay_sample = None
        self.text_timer = QTimer(self)

        self.text_timer.setInterval(33)

        self.text_timer.timeout.connect(
            self.preview_tick
        )
        self.engine.activeChanged.connect(self.update_text_preview)

        self.text_timer.start()
        self.probe=QMediaPlayer(self);self.probe.mediaStatusChanged.connect(self.probe_status);self.probe.errorOccurred.connect(self.probe_error);self.queue=[];self.current=None
        vertical=QSplitter(Qt.Vertical);main.addWidget(vertical,1);top=QSplitter(Qt.Horizontal);vertical.addWidget(top)
        media=QWidget();media.setObjectName("editorPanel");ml=QVBoxLayout(media);ml.addWidget(QLabel('MEDIA'))
        imp=QPushButton('＋ Import Media');imp.clicked.connect(self.import_media);ml.addWidget(imp)
        draft=QPushButton("Import edit draft / presets");draft.clicked.connect(self.import_edit_draft);ml.addWidget(draft)
        self.library=MediaList();self.library.setDragEnabled(True);ml.addWidget(self.library,1)
        self.library.setContextMenuPolicy(Qt.CustomContextMenu)
        self.library.customContextMenuRequested.connect(self.media_menu)
        add=QPushButton('Add to timeline');add.clicked.connect(self.add_clip);ml.addWidget(add);self.library.itemDoubleClicked.connect(lambda _:self.add_clip());
        self.left_tabs = QTabWidget()

        self.left_tabs.addTab(media, "Media")

        self.text_panel = TextPanel()

        self.left_tabs.addTab(
            self.text_panel,
            "Text"
        )
        self.effects_panel=FxPanel("effect")
        self.transitions_panel=FxPanel("transition")
        for panel,title in ((self.effects_panel,"Effects"),(self.transitions_panel,"Transitions")):
            panel.set_presets(merge_presets(load_presets(),self.project.get("fx_presets",[])))
            self.left_tabs.addTab(panel,title)
        self.effects_panel.applyRequested.connect(lambda k,v,d:self.apply_fx_card("effect",k,v,d))
        self.transitions_panel.applyRequested.connect(lambda k,v,d:self.apply_fx_card("transition",k,v,d))
        self.left_tabs.setUsesScrollButtons(True)
        self.left_tabs.currentChanged.connect(self.sync_fx_panels)
        self.caption_panel = CaptionPanel()
        caption_scroll = QScrollArea()

        caption_scroll.setWidgetResizable(True)

        caption_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        caption_scroll.setWidget(
            self.caption_panel
        )

        self.left_tabs.addTab(
            caption_scroll,
            "Captions"
        )

        self.caption_panel.generateRequested.connect(
            self.generate_captions
        )

        self.caption_panel.cancelRequested.connect(
            self.cancel_captions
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
        self.preview_status=QLabel("Preview • original")
        self.preview_status.setStyleSheet("color:#B5B5B5; font-size:11px;")
        self.preview_status.setToolTip("Actual decoded frame resolution and recent frame delivery rate; not the export settings.")
        pl.addWidget(self.preview_status)
        self._next_preview_metrics=0.
        self._last_preview_metrics=((0,0),0.,0.)
        self.engine.previewChanged.connect(self.refresh_preview_status)
        self.engine.proxies.workingChanged.connect(self.on_proxy_working, Qt.ConnectionType.QueuedConnection)
        controls=QHBoxLayout();pl.addLayout(controls)
        self.time=QLabel('00:00');controls.addWidget(self.time);controls.addStretch()
        self.play=self.icon_button('play','Play / Pause',self.engine.toggle);controls.addWidget(self.play);controls.addStretch()
        self.engine.playbackStateChanged.connect(self.update_play_icon)
        vol=QSlider(Qt.Horizontal);vol.setRange(0,100);vol.setValue(70);vol.setFixedWidth(80);vol.setToolTip("Preview listening volume only. Use Clip volume / Track volume in the inspector for final export.");vol.valueChanged.connect(lambda v:self.engine.audio.setVolume(v/100));controls.addWidget(vol)
                # Preview quality

        self.quality_combo = QComboBox()

        self.quality_combo.addItems([
            "Low",
            "Medium",
            "High",
            "Full"
        ])

        self.quality_combo.setFixedWidth(80)
        self.quality_combo.setToolTip("Low: up to 360p proxy. Medium: 540p. High: 720p. Full: original source. Proxies are prepared once per trimmed range; export always uses original media.")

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

        self.bg_controller = BackgroundController(self)
        self.inspector = Inspector(self.project, self.bg_controller)

        self.text_inspector = TextInspector()

        self.right_stack = QStackedWidget()
        self.right_stack.setObjectName("editorPanel")
        self.right_stack.addWidget(
            self.inspector
        )

        self.right_stack.addWidget(
            self.text_inspector
        )
        self.overlay_inspector = OverlayInspector(bg_controller=self.bg_controller)
        self.overlay_inspector.time_provider=lambda:self.engine.t

        self.overlay_inspector_scroll = QScrollArea()
        self.overlay_inspector_scroll.setWidgetResizable(True)
        self.overlay_inspector_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.overlay_inspector_scroll.setWidget(self.overlay_inspector)
        self.right_stack.addWidget(self.overlay_inspector_scroll)
        self.audio_inspector=AudioInspector()
        self.audio_inspector.track_provider=lambda item:next(
            (track for track in self.project.get("tracks",[])
             if track.get("type")=="audio" and any(x is item for x in track.get("items",[]))),None)
        self.right_stack.addWidget(self.audio_inspector)
        self.audio_inspector.changed.connect(self.text_changed)
        self.audio_inspector.speedChanged.connect(self.audio_speed_changed)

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
        vertical.setSizes([380, 360])

        vertical.setHandleWidth(7)

        vertical.setStretchFactor(0, 1)
        vertical.setStretchFactor(1, 0)

        vertical.setChildrenCollapsible(False)
        tools=QHBoxLayout();bl.addLayout(tools)
        for icon,label,fn in [('split','Split',self.split_clip),('trim_left','Trim left',lambda:self.trim(True)),('trim_right','Trim right',lambda:self.trim(False)),('delete','Delete clip',self.delete_clip)]:
            button=self.icon_button(icon,label,fn);tools.addWidget(button)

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
        self.auto_beats_button=QPushButton("Auto beats")
        self.auto_beats_button.setToolTip("Detect actual beat attacks in the selected music clip")
        self.auto_beats_button.clicked.connect(lambda:self.start_beat_scan())
        tools.addWidget(self.auto_beats_button)
        beat_options=QPushButton("Beat tools")
        menu=QMenu(beat_options)
        menu.addAction("Custom generate…",self.custom_beats)
        menu.addAction("Add beat at playhead",lambda:self.edit_beat("add"))
        menu.addAction("Remove nearest beat",lambda:self.edit_beat("remove"))
        menu.addAction("Clear selected song markers",lambda:self.edit_beat("clear"))
        menu.addAction("Cancel generation",self.cancel_beats)
        beat_options.setMenu(menu);tools.addWidget(beat_options)
        tools.addStretch();tools.addWidget(QLabel('Zoom'));zoom=QSlider(Qt.Horizontal);zoom.setRange(10,300);zoom.setValue(60);zoom.setFixedWidth(120);tools.addWidget(zoom)
        self.timeline=Timeline(project);self.timeline.canvas.setContextMenuPolicy(Qt.CustomContextMenu);self.timeline.canvas.customContextMenuRequested.connect(self.timeline_menu);bl.addWidget(self.timeline,1);zoom.valueChanged.connect(self.timeline.set_zoom)
        self.library.set_media_cache(self.timeline.canvas.media_cache)
        # Each inspector resolves current timeline IDs at edit time, not
        # whichever clip happens to be visible at the playhead.
        for kind, panel in (("video",self.inspector),("text",self.text_inspector),
                            ("overlay",self.overlay_inspector),("audio",self.audio_inspector)):
            container=self.overlay_inspector_scroll if kind=="overlay" else panel
            panel.target_provider=lambda k=kind,w=container:self.selected_objects(k) if self.right_stack.currentWidget() is w else []
            panel.before_change=lambda key,items,k=kind:self.before_inspector_change(k,key,items)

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
        self.timeline.trackMuteRequested.connect(self.toggle_track_mute)
        self.timeline.visualMoveRequested.connect(self.move_visual_clip)
        self.timeline.visualTrackMoved.connect(self.reorder_visual_track)
        self.timeline.seekRequested.connect(lambda t:self.engine.seek(t,False));self.timeline.editRequested.connect(self.timeline_edit);self.timeline.mediaDropped.connect(self.drop_media)
        self.zoom_slider = zoom
        self.setup_edit_shortcuts()
        self.engine.changed.connect(self.on_time);self.engine.error.connect(lambda s:self.saved.setText('Playback: '+s))
        self.refresh_library();self.engine.seek(int(project.get('playhead',0)*1000),False)
        from widgets.render_cache import RenderCacheController
        self.render_cache=RenderCacheController(self,self.cache_button)
        self.timer=QTimer(self);self.timer.setInterval(AUTOSAVE_INTERVAL);self.timer.timeout.connect(self.save);self.timer.start()
    def refresh_audio_output_label(self):
        router = self.engine.audio_router
        current = router.current.description() or "No output device"
        mode = "System default" if router.preferred is None else "Selected device"
        self.audio_output_button.setToolTip(
            f"Preview audio • {mode}: {current}\n"
            "Choose speakers, headphones or Bluetooth. System default follows Windows."
        )

    def populate_audio_outputs(self):
        router = self.engine.audio_router
        router.refresh()
        menu = self.audio_output_menu
        menu.clear()
        name = router.system_default.description() or "No output device"
        action = menu.addAction(f"System default ({name})")
        action.setCheckable(True)
        action.setChecked(router.preferred is None)
        action.triggered.connect(lambda checked=False: router.select_device(None))
        if router.devices:
            menu.addSeparator()
            for device in router.devices:
                key = device_id(device)
                action = menu.addAction(device.description())
                action.setCheckable(True)
                action.setChecked(router.preferred == key)
                action.triggered.connect(lambda checked=False, k=key: router.select_device(k))
        else:
            action = menu.addAction("No audio output devices found")
            action.setEnabled(False)

    def toggle_track_mute(self, track_id):
        # Clicking a track header is independent of clip selection/playhead.
        track = next((t for t in ensure_tracks(self.project) if t.get("id") == track_id), None)
        if track is None or track.get("type") not in ("video", "audio", "overlay"):
            return
        self.checkpoint()
        track["muted"] = not bool(track.get("muted"))
        self.engine.refresh_track_mute()
        self.layer_audio.sync()
        self.timeline.refresh()
        self.saved.setText("Unsaved changes")
        self.save()

    def icon_button(self,name,tooltip,callback):
        b=QPushButton();b.setObjectName('iconButton');b.setIcon(get_icon(name));b.setIconSize(QSize(18,18));b.setFixedSize(32,32);b.setToolTip(tooltip);b.clicked.connect(callback);return b
    def update_play_icon(self,state):
        self.play.setIcon(get_icon('pause' if state==QMediaPlayer.PlaybackState.PlayingState else 'play',ACCENT))
        self.update_preview_load_state()
    def insertion_index(self,t):
        start=0
        for i,c in enumerate(self.project['clips']):
            length=clip_duration(c)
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

                length = clip_duration(clip)

                local_time = max(
                    0,
                    min(
                        self.engine.t - start,
                        length - 1
                    )
                )

                return index, clip, local_time

        return None


    def selected_keyframe_target(self):
        selected=self.timeline.canvas.selection
        item=next((i for tr in self.project.get("tracks",[]) if tr.get("type")=="overlay"
                   for i in tr.get("items",[]) if i.get("id")==selected),None) if selected else None
        if item is not None:
            start,length=item["start"],item["duration"]
            return item,start,length,max(0,min(length-1,self.engine.t-start)),("style",)
        hit=self.selected_keyframe_clip()
        if hit:
            index,clip,local=hit
            return clip,self.engine.clip_start(index),clip_duration(clip),local,("video","adjustments")
        return None

    def refresh_keyframe_controls(self, time=None):
        t=self.engine.t if time is None else time
        hit=self.selected_keyframe_target()
        exists=False
        if hit:
            clip,start,length,local,groups=hit
            exists=start<=t<start+length and t-start in keyframe_times(clip)
        label="◆" if exists else "◇"
        if self.add_key.text()!=label:self.add_key.setText(label)
        if (hit and hit[-1]==("style",) and not self.engine.want_play
                and self.right_stack.currentWidget() is self.overlay_inspector_scroll):
            self.overlay_inspector.refresh_animated_values(t)

    def add_current_keyframe(self):
        hit=self.selected_keyframe_target()
        if not hit:return
        self.engine.pause()
        self.checkpoint()
        clip,start,length,local,groups=hit
        if groups==("style",):
            style=overlay_style(clip,start+local)
            values={"style":{k:style[k] for k in DEFAULT_OVERLAY_STYLE}}
        else:
            ensure_settings(clip)
            values={group:evaluate_group(clip,group,local) for group in groups}
        for group,settings in values.items():
            for key,value in settings.items():
                if isinstance(value,(int,float)):
                    add_keyframe(clip,group,key,local,value)
        self.engine.seek(start+local,False)
        self.refresh_keyframe_controls()
        self.timeline.canvas.update()
        self.update_text_preview()
        self.save()

    def delete_current_keyframe(self):
        hit=self.selected_keyframe_target()
        if not hit:return
        clip,start,length,local,groups=hit
        if local not in keyframe_times(clip):return
        self.engine.pause()
        self.checkpoint()
        for group in groups:
            for key in clip.get("keyframes",{}).get(group,{}):
                remove_keyframe(clip,group,key,local)
        self.engine.apply_clip_settings()
        self.refresh_keyframe_controls()
        self.timeline.canvas.update()
        self.update_text_preview()
        self.save()

    def jump_keyframe(self,direction):
        hit=self.selected_keyframe_target()
        if not hit:return
        clip,start,length,local,groups=hit
        times=[t for t in keyframe_times(clip) if 0<=t<length]
        targets=[t for t in times if (t<local if direction<0 else t>local)]
        if targets:
            self.engine.seek(start+(max(targets) if direction<0 else min(targets)),False)
            self.refresh_keyframe_controls()

    def inspector_changed(self, group, key, value):
        if hasattr(self,"render_cache"):self.render_cache.note_activity()
        self.saved.setText("Unsaved changes")
        targets=self.selected_objects("video")
        if not targets:
            return
        if group in ("speed","manual_fx"):
            # Recompute duration after all selected clips have been retimed.
            self.engine.pause()
            self.timeline.refresh()
            self.engine.request_manual_previews(targets)
            self.engine.seek(min(self.engine.t,duration(self.project)),False)
            self.save()
            return
        keyframe_changed=False
        if group in ("video","adjustments") and len(targets)==1:
            hit=self.selected_keyframe_clip()
            if hit:
                index,clip,local_time=hit
                # Individual animated edits retain their original keyframe behaviour.
                if key=="reset":
                    keyframe_changed=bool(clip.get("keyframes",{}).pop(group,None))
                elif get_keyframes(clip,group,key):
                    add_keyframe(clip,group,key,local_time,value)
                    self.add_key.setText("◆")
                    keyframe_changed=True
        # Never move the playhead to the primary item during a property edit.
        # The inspector already applied the property to every selected target.
        if group=="adjustments":
            slot=self.engine.standby if self.engine.waiting else self.engine.active
            slot.widget.begin_interactive_adjustment()
        self.engine.apply_clip_settings()
        # The filmstrip and waveform don't change for a colour slider.
        # Repaint the timeline only when keyframe markers or geometry changed.
        if group!="adjustments" or keyframe_changed or key=="reset":
            self.timeline.canvas.update()

    def sync_fx_panels(self,*_):
        if not hasattr(self,"timeline") or not hasattr(self,"effects_panel"):return
        targets=self.selected_objects("video")
        self.effects_panel.sync_selection(targets)
        self.transitions_panel.sync_selection(targets)

    def apply_fx_card(self,category,kind,strength,ms):
        selected={c["id"] for c in self.selected_objects("video") if media_kind(c)=="video"}
        panel=self.effects_panel if category=="effect" else self.transitions_panel
        clips=self.project["clips"]
        targets=[(i,c) for i,c in enumerate(clips) if c["id"] in selected and (category=="effect" or i>0)]
        if not targets:
            panel.status.setText("Select a main-track video clip." if category=="effect" else "Select the VIDEO clip immediately after a cut (not the first clip).")
            return
        if category=="effect":
            changes={"clip_effect":kind,"effect_strength":int(strength)}
        else:
            changes={"incoming_transition":kind,"transition_strength":int(strength),"transition_ms":int(ms)}
        changed=any(any(c.get(k)!=v for k,v in changes.items()) for _,c in targets)
        if changed:
            self.checkpoint()
            for _,c in targets:c.update(changes)
        self.engine.pause()
        # A cached unprocessed adjustment file must not mask the new effect.
        self.engine.invalidate_timeline()
        self.timeline.canvas.update()
        self.engine.request_manual_previews([c for _,c in targets])
        index,clip=next(((i,c) for i,c in targets if c["id"]==self.timeline.canvas.selection),targets[0])
        start=self.engine.clip_start(index);length=clip_duration(clip)
        # For a transition show the actual dissolve, not a frame long after it.
        if category=="transition":local=round(mfx.duration_seconds(clip)*500) if kind!="none" else 0
        else:local=80 if kind!="none" else 0
        self.engine.seek(start+min(max(0,length-1),local),False)
        self.timeline.ensureVisible(int(self.timeline.canvas.x(start)),0,35,0)
        if hasattr(self,"render_cache"):self.render_cache.note_activity()
        panel.status.setText(("Removed" if kind=="none" else "Applied")+" to "+str(len(targets))+" clip(s). Preview prepares in background; export uses the effect.")
        self.sync_fx_panels();self.refresh_preview_status();self.save()

    def _beat_song(self):
        selected=self.selected_objects("audio")
        candidates=selected or [i for tr in self.project.get("tracks",[]) if tr.get("type")=="audio" for i in tr.get("items",[])]
        if not candidates:
            QMessageBox.information(self,"Beat markers","Add a song to an audio track first.")
            return None
        if len(candidates)==1:return candidates[0]
        labels=[f"{n+1}. {c.get('name','Audio')} @ {c['start']/1000:.2f}s" for n,c in enumerate(candidates)]
        name,ok=QInputDialog.getItem(self,"Select music","Generate beats for:",labels,0,False)
        return candidates[labels.index(name)] if ok else None

    def custom_beats(self):
        from PySide6.QtWidgets import QDialog,QFormLayout,QDialogButtonBox,QSpinBox
        dialog=QDialog(self);dialog.setWindowTitle("Custom beat generation")
        layout=QFormLayout(dialog)
        density=QSpinBox();density.setRange(1,8);density.setValue(1);density.setPrefix("Every ");density.setSuffix(" beat(s)")
        gap=QSpinBox();gap.setRange(100,2000);gap.setValue(120);gap.setSuffix(" ms");gap.setSingleStep(25)
        layout.addRow("Marker spacing",density);layout.addRow("Minimum source-time gap",gap)
        note=QLabel("Uses actual audio attacks. Higher spacing removes extra markers, without inventing beats.")
        note.setWordWrap(True);layout.addRow(note)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);layout.addRow(buttons)
        if dialog.exec()==QDialog.DialogCode.Accepted:self.start_beat_scan(density.value(),gap.value())

    def start_beat_scan(self,every=1,gap=100):
        if self.beat_worker is not None:return
        item=self._beat_song()
        if item is None:return
        path=item.get("path","")
        if not Path(path).is_file():
            QMessageBox.warning(self,"Beat markers","Music file is missing.");return
        self.engine.pause()
        a,b=source_range(item)
        worker=BeatWorker(path,a,b,int(item.get("audio_track",0)),every,gap,self)
        self.beat_worker=worker
        self.auto_beats_button.setEnabled(False);self.auto_beats_button.setText("Beats 0%")
        self.saved.setText("Analyzing music…")
        # Resolve by ID and path again after the background work finishes.
        uid=item["id"]
        worker.progress.connect(lambda p:self.auto_beats_button.setText(f"Beats {p}%"))
        worker.resultReady.connect(lambda result:self.finish_beat_scan(uid,path,a,b,result))
        worker.failed.connect(lambda msg:QMessageBox.warning(self,"Beat generation failed",msg))
        worker.finished.connect(self.beat_scan_stopped)
        worker.start()

    def finish_beat_scan(self,uid,path,a,b,result):
        item=get_item(self.project,uid)
        if not item or item.get("path")!=path:return
        if not result["markers"]:
            self.saved.setText("No clear musical attacks found");return
        self.checkpoint()
        # Preserve existing source markers outside this particular trimmed range.
        item["beat_markers"]=sorted(set([m for m in item.get("beat_markers",[]) if not a<=m<b]+result["markers"]))
        item["beat_bpm"]=result["bpm"]
        self.timeline.canvas.update();self.save()
        bpm=result.get("bpm")
        self.saved.setText(f"{len(result['markers'])} beats"+(f" · ~{bpm*clip_speed(item):.1f} BPM" if bpm else ""))

    def beat_scan_stopped(self):
        worker=self.beat_worker;self.beat_worker=None
        self.auto_beats_button.setEnabled(True);self.auto_beats_button.setText("Auto beats")
        if worker:worker.deleteLater()

    def cancel_beats(self):
        if self.beat_worker:
            self.beat_worker.requestInterruption();self.auto_beats_button.setText("Cancelling…")

    def edit_beat(self,mode):
        if self.beat_worker is not None:
            QMessageBox.information(self,"Beat tools","Wait for beat generation or cancel it first.");return
        item=self._beat_song()
        if item is None:return
        a,b=source_range(item);marks=list(item.get("beat_markers",[]));t=self.engine.t
        if mode=="clear":
            new=[m for m in marks if not a<=m<b]
        else:
            if not item["start"]<=t<item["start"]+item["duration"]:
                QMessageBox.information(self,"Beat tools","Place the playhead inside the selected song.");return
            src=a+round((t-item["start"])*clip_speed(item))
            if mode=="add":new=sorted(set(marks+[src]))
            else:
                candidates=[m for m in marks if a<=m<b]
                if not candidates:return
                near=min(candidates,key=lambda m:abs(m-src))
                if abs(near-src)>300*clip_speed(item):return
                new=[m for m in marks if m!=near]
        if new!=marks:
            self.checkpoint();item["beat_markers"]=new;self.timeline.canvas.update();self.save()

    def import_edit_draft(self):
        if self.beat_worker is not None or self.bg_controller.busy or self.caption_worker is not None:
            QMessageBox.information(self,"Import draft","Finish or cancel the current background task first.");return
        filename,_=QFileDialog.getOpenFileName(self,"Open local editable draft JSON","","JSON draft (*.json)")
        if not filename:return
        choice,ok=QInputDialog.getItem(self,"Import mode","Import from draft:",["Timeline + compatible effect presets","Compatible effect presets only"],0,False)
        if not ok:return
        presets_only=choice.startswith("Compatible")
        folder=None
        while True:
            try:state,warnings=read_draft(filename,folder,presets_only);break
            except Exception as exc:
                if str(exc).startswith("Missing media:") and not presets_only:
                    QMessageBox.information(self,"Relink draft media",str(exc))
                    folder=QFileDialog.getExistingDirectory(self,"Choose folder containing original media")
                    if folder:continue
                    return
                QMessageBox.warning(self,"Cannot import draft",str(exc));return
        presets=state.get("fx_presets",[])
        if presets_only and not presets:
            QMessageBox.information(self,"Import presets","No compatible named effects were found. Exact proprietary effect assets cannot be imported.");return
        info=f"{len(presets)} compatible local effect/transition presets."
        if not presets_only:info+=f"\n{len(state['clips'])} main track clips. Replaces this project's timeline (Undo available)."
        if warnings:info+="\n\n"+ "\n".join(warnings[:12])+(f"\n… {len(warnings)-12} more unsupported items" if len(warnings)>12 else "")
        info+="\n\nOriginal proprietary assets are not copied. Continue?"
        if QMessageBox.question(self,"Review draft import",info)!=QMessageBox.StandardButton.Yes:return
        self.engine.pause();self.checkpoint()
        merged=merge_presets(self.project.get("fx_presets",[]),presets)
        try:save_presets(presets)
        except OSError as exc:
            QMessageBox.warning(self,"Preset storage",f"Presets saved in this project only: {exc}")
        if not presets_only:
            for key in ("clips","tracks","media","resolution","aspect_ratio"):
                if key in state:self.project[key]=state[key]
        self.project["fx_presets"]=merged
        self.finish_bulk_edit()
        if not presets_only:
            self.ratio_combo.setCurrentText(self.project.get("aspect_ratio","Original"))
            self.engine.seek(0,False)
        self.saved.setText(f"Imported {len(presets)} compatible FX presets")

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

        self.timeline.refresh()
        self.timeline.canvas.select_ids({item["id"]},item["id"])
        self.update_text_preview()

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

    def drop_overlay(self,index,t):
        media=self.project["media"]
        if not 0<=index<len(media): return
        source=media[index]
        if media_kind(source)=="audio":
            self.add_audio_layer(index,t)
            return
        if media_kind(source) not in ("image","video"): return
        self.engine.pause(); self.checkpoint()
        item=add_overlay(self.project,source,t)
        self.finish_layer_add(item,t)

    def add_audio_layer(self,index,t):
        if not 0<=index<len(self.project["media"]): return
        source=self.project["media"][index]
        if media_kind(source)!="audio": return
        self.engine.pause();self.checkpoint()
        item=add_audio(self.project,source,t)
        self.finish_layer_add(item,t)

    def finish_layer_add(self,item,t):
        self.timeline.refresh()
        self.timeline.canvas.select_ids({item["id"]},item["id"])
        self.engine.seek(min(t,duration(self.project)),False)
        self.update_text_preview()
        self.timeline.ensureVisible(int(self.timeline.canvas.x(t)),0,20,10)
        self.save()

    def finish_layer_move(self,ids,primary=None):
        t=self.engine.t
        self.engine.invalidate_timeline()
        self.timeline.refresh()
        self.timeline.canvas.select_ids(ids,primary)
        self.engine.seek(min(t,duration(self.project)),False)
        self.update_text_preview()
        self.layer_audio.sync()
        self.save()

    def move_visual_clip(self, change):
        uid,start,target,before=change
        if self.caption_worker is not None or self.bg_controller.busy:return
        item=get_item(self.project,uid)
        clip=next((c for c in self.project["clips"] if c["id"]==uid),None)
        if not clip and (not item or item.get("type") not in ("text","overlay")):return
        self.engine.pause();self.checkpoint()
        if clip:
            item=move_main_to_overlay(self.project,uid,start,target,before)
        else:
            item=place_visual_item(self.project,item,start,target,before)
        if item:
            self.finish_layer_move({uid},uid)
            self.saved.setText("Saved")
        return item

    def reorder_visual_track(self,change):
        uid,target_id,before=change
        if self.caption_worker is not None:return
        tracks=ensure_tracks(self.project)
        track=next((tr for tr in tracks if tr["id"]==uid and tr["type"] in ("text","overlay")),None)
        target=next((tr for tr in tracks if tr["id"]==target_id and tr["type"] in ("text","overlay")),None)
        if track is None or track is target:return
        self.engine.pause();self.checkpoint()
        tracks.remove(track)
        tracks.insert(tracks.index(target)+int(not before) if target is not None else 0,track)
        self.finish_layer_move(set(self.timeline.canvas.selected_ids),self.timeline.canvas.selection)

    def audio_speed_changed(self):
        items=self.selected_objects("audio")
        if not items:return
        self.engine.pause()
        resolve_audio_collisions(self.project,items)
        self.finish_layer_move({i["id"] for i in items},self.timeline.canvas.selection)

    def edit_layer(self, change):

        mode, item_id, delta, t = change

        item = get_item(
            self.project,
            item_id
        )

        if not item:
            return

        self.engine.pause()
        self.checkpoint()

        start = item["start"]
        length = item["duration"]

        is_video = (
            item.get("media_type") in ("video", "audio")
        )

        if item.get("type") == "text":
            left, right = text_edit_bounds(self.project, item)
            start, length = item["start"], item["duration"]
            minimum = min(100, length)
            if mode == "layer_move":
                delta = max(left-start, min(delta, right-start-length))
            elif mode == "layer_left":
                delta = max(left-start, min(delta, length-minimum))
            elif mode == "layer_right":
                delta = max(minimum-length, min(delta, right-start-length))

        if mode == "layer_move":

            item["start"] = max(
                0,
                start + delta
            )

        elif mode == "layer_left":

            shift = max(
                -start,
                min(delta, length - min(100, length))
            )

            if is_video:

                source_in = item.get("source_in", 0)

                shift = max(
                    -int(source_in/clip_speed(item)),
                    shift
                )

                item["source_in"] = source_in + round(shift*clip_speed(item))

            if item.get("auto_caption"):
                for word in item.get("words", []):
                    word["start"] -= shift
                    word["end"] -= shift

            item["start"] = start + shift
            item["duration"] = length - shift
            if item.get("type")=="overlay":trim_overlay_keyframes(item,shift,item["duration"])

        elif mode == "layer_right":

            new_length = max(
                min(100, length),
                length + delta
            )

            if is_video:

                source_length = next(
                    (
                        media["duration"]
                        for media in self.project["media"]
                        if media["path"] == item["path"]
                    ),
                    round(length*clip_speed(item)) + item.get("source_in", 0)
                )

                new_length = min(
                    new_length,
                    int((source_length - item.get("source_in", 0))/clip_speed(item))
                )

            item["duration"] = new_length
            if item.get("type")=="overlay":trim_overlay_keyframes(item,0,new_length)

        if item.get("type") in ("overlay","audio"):
            from core.tracks import get_track
            track=get_track(self.project,item["track"])
            if track and any(x["id"]!=item["id"] and item["start"]<x["start"]+x["duration"] and item["start"]+item["duration"]>x["start"] for x in track.get("items",[])):
                track["items"].remove(item)
                target=find_free_track(self.project,item["type"],item["start"],item["duration"])
                item["track"]=target["id"]
                target["items"].append(item)
        self.timeline.refresh()
        self.engine.seek(min(self.engine.t,duration(self.project)),False)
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

        self.timeline.refresh()
        self.timeline.canvas.select_ids({item["id"]},item["id"])

        self.update_text_preview()

        self.timeline.ensureVisible(
            int(self.timeline.canvas.x(self.engine.t)),
            0,
            20,
            10
        )

        self.save()

    def select_video(self, clip_id):
        self._property_edit=None
        self.right_stack.setCurrentWidget(
            self.inspector
        )

        self.inspector.select_clip(clip_id,self.selected_objects("video"))
        self.sync_fx_panels()
        self.refresh_keyframe_controls()

    def select_layer(self, item_id):
        self._property_edit=None
        item = get_item(
            self.project,
            item_id
        )

        if item is None:
            return

        self.add_key.setText("◇")

        if item["type"] == "text":
            self.right_stack.setCurrentWidget(self.text_inspector)
            self.text_inspector.select_text(item,self.selected_objects("text"))
        elif item.get("type") == "overlay":
            self.right_stack.setCurrentWidget(self.overlay_inspector_scroll)
            self.overlay_inspector.select_overlay(item,self.selected_objects("overlay"))
            self.refresh_keyframe_controls()
        elif item.get("type") == "audio":
            self.right_stack.setCurrentWidget(self.audio_inspector)
            self.audio_inspector.select(item,self.selected_objects("audio"))
        else:

            self.right_stack.setCurrentWidget(
                self.inspector
            )

            self.inspector.show_project()

    def text_changed(self):

        self.refresh_keyframe_controls()
        self.saved.setText("Unsaved changes")

        self.timeline.canvas.update()

        self.update_text_preview()
        self.layer_audio.sync()

    def preview_tick(self):
        if hasattr(self,"render_cache"):self.render_cache.sync_busy()
        self.update_preview_load_state()
        if monotonic() >= getattr(self,"_next_preview_metrics",0.):
            self._last_preview_metrics=self.engine.active.widget.preview_metrics()
            self._next_preview_metrics=monotonic()+1.
            self.refresh_preview_status()
        surface = self.engine.active.widget
        t = self.engine.preview_time()
        sample = (self.engine.active is self.engine.a, t,
                  surface.viewport().width(), surface.viewport().height(),self.engine.clock_running(),self.engine.audio_seek_serial)
        if sample != self._last_overlay_sample:
            self.update_text_preview()

    def update_text_preview(self):
        # Use the visual clock (smooth between player position notifications).
        # Read the already-normalized timeline once; never sort/mutate tracks
        # several times per video frame.
        t = self.engine.preview_time()
        i = 0 if self.engine.active is self.engine.a else 1
        surface = self.engine.active.widget
        self._last_overlay_sample = (i == 0, t, surface.viewport().width(),
                                     surface.viewport().height(),self.engine.clock_running(),self.engine.audio_seek_serial)
        tracks = self.project.get("tracks", [])
        order = {track["id"]: len(tracks)-index for index, track in enumerate(tracks)}
        texts, overlays = [], []
        for track in tracks:
            kind = track.get("type")
            if kind not in ("text", "overlay") or track.get("hidden"):
                continue
            active = texts if kind == "text" else overlays
            active.extend(item for item in track.get("items", [])
                          if item["start"] <= t < item["start"] + item["duration"])
        self.text_overlays[i].update(self.project, t, active=texts, order=order)
        self.image_overlays[i].update(self.project, t, active=overlays, order=order)
        self.video_overlays.update(surface,overlays,t,order)
        self.caption_renderers[i].update(self.project, t, active=texts,order=order)

    def change_aspect_ratio(self, ratio):

        self.project["aspect_ratio"] = ratio

        self.preview_container.set_ratio(ratio)

        self.update_text_preview()

        if hasattr(self, "inspector"):

            if not self.timeline.canvas.selection:
                self.inspector.show_project()

        self.saved.setText("Unsaved changes")

    def update_preview_load_state(self):
        if hasattr(self,"timeline"):
            cache=getattr(self,"render_cache",None)
            self.timeline.canvas.media_cache.set_suspended(
                self.engine.want_play or self.engine.proxies.working()
                or bool(cache and cache.rendering))

    def on_proxy_working(self, _working):
        self.refresh_preview_status()

    def refresh_preview_status(self):
        if not hasattr(self,"preview_status"):
            return
        self.update_preview_load_state()
        e=self.engine
        chosen=e._clip_media
        quality=e.preview_quality
        size,decoded,shown=getattr(self,"_last_preview_metrics",((0,0),0.,0.))
        if e.static_mode:
            label="Still / audio preview"
        elif chosen and chosen.manual and chosen.state=="proxy":
            label="60 FPS clip effect / slow-mo preview ready"
        elif chosen and chosen.manual and chosen.state=="preparing":
            label="Effect preview ready • pause to switch" if e._deferred_proxy else "Preparing clip effect / slow-mo • original for now"
        elif chosen and chosen.manual and chosen.state=="failed":
            label="Effect preview unavailable • effect retained for export"
        elif chosen and chosen.state=="proxy":
            label=f"{quality} proxy ({PROFILE_LABEL.get(quality,quality)})"
        elif chosen and chosen.state=="preparing":
            if e._deferred_proxy:
                label=f"{quality} proxy ready • pause to switch"
            else:
                label=f"Preparing {quality} proxy • original for now"
        elif chosen and chosen.state=="failed":
            label=f"{quality} proxy unavailable • original"
        else:
            label=f"{quality} • original"
        if e.waiting and e.want_play:
            label+=" | Buffering clip"
        if all(size) and not e.static_mode and not e.waiting:
            label+=f" | {size[0]}×{size[1]}"
        if e.clock_running() and not e.static_mode and all(size):
            label+=f" | {shown:.0f} fps"
            if decoded-shown>3:label+=f" (decode {decoded:.0f})"
        surface=e.active.widget
        if surface._filter_enabled:
            label+=" | Adjust: "+surface.worker.backend
        if self.preview_status.text()!=label:self.preview_status.setText(label)

    def change_preview_quality(self, quality):

        self.project["preview_quality"] = quality

        smooth = quality != "Low"
        antialias = quality != "Low"

        for slot in (self.engine.a, self.engine.b):

            surface = slot.widget
            surface.set_preview_quality(quality)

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

        self.engine.set_preview_quality(quality)
        self.refresh_preview_status()
        self.saved.setText("Unsaved changes")

    def toggle_fullscreen(self):

        if self.isFullScreen():

            self.showNormal()

        else:

            self.showFullScreen()


    def generate_captions(self, options):

        if self.caption_worker is not None:
            return

        canvas = self.timeline.canvas
        selected = set(canvas.selected_ids)
        if not selected and canvas.selection:
            selected.add(canvas.selection)

        entries = [e for e in canvas.entries() if e[0]["id"] in selected]
        if len(entries) != 1:
            QMessageBox.warning(self, "Auto Captions", "Select exactly one video or audio clip on the timeline.")
            return

        clip, start, end, _, entry_key = entries[0]
        path = clip.get("path")
        kind = clip.get("media_type", clip.get("type", "video"))
        if (not path or kind not in ("video", "audio", "overlay")
                or Path(path).suffix.lower() in self.IMAGE_EXT or end <= start):
            QMessageBox.warning(self, "Auto Captions", "Select a video or audio clip containing speech.")
            return

        source_in = clip.get("in", 0) if isinstance(entry_key, int) else clip.get("source_in", 0)
        self.caption_speed = clip_speed(clip) if kind != "image" else 1.0
        self.caption_start = int(start)
        sources = [{"path": path, "in": int(source_in),
                    "out": int(source_in + round((end-start)*self.caption_speed)),
                    "start": int(start),
                    # Use the same audio stream selected in the inspector.
                    "audio_track": max(0, int(clip.get("audio_track", 0)))}]
        self.caption_source_id = clip["id"]
        self.engine.pause()

        self.caption_options = options

        self.caption_panel.set_running(True)

        self.caption_panel.set_progress(0)

        self.caption_panel.set_status(
            "Preparing transcription..."
        )

        self.caption_worker = TranscriptionWorker(
            sources=sources,

            language=options["language"],

            model_size=options["model"],

            parent=self
        )

        self.caption_worker.progress.connect(
            self.caption_panel.set_progress
        )

        self.caption_worker.status.connect(
            self.caption_panel.set_status
        )

        self.caption_worker.completed.connect(
            self.captions_completed
        )

        self.caption_worker.failed.connect(
            self.captions_failed
        )

        self.caption_worker.cancelled.connect(
            self.captions_cancelled
        )

        self.caption_worker.finished.connect(
            self.caption_worker_finished
        )

        # Prevent timeline edits during recognition

        self.timeline.setEnabled(False)

        self.caption_worker.start()


    def captions_completed(self, words):

        speed = getattr(self, "caption_speed", 1.0)
        if speed != 1:
            start = self.caption_start
            words = [{**word, "start":start+round((word["start"]-start)/speed),
                      "end":start+round((word["end"]-start)/speed)} for word in words]
            words = [word for word in words if word["end"] > word["start"]]
        if not words:

            self.caption_panel.set_progress(100)

            self.caption_panel.set_status(
                "No speech detected."
            )

            return

        try:

            self.checkpoint()
            items = create_captions(
                self.project,

                words,

                maximum=self.caption_options[
                    "maximum"
                ],

                template=self.caption_options[
                    "template"
                ],
                source_id=self.caption_source_id,
                font=self.caption_options.get("font", "Arial")
            )

            self.timeline.refresh()

            if items:

                first = items[0]

                self.timeline.canvas.select_ids([first["id"]])

                self.engine.seek(
                    first["start"],
                    False
                )

                self.select_layer(
                    first["id"]
                )

                self.timeline.ensureVisible(
                    int(self.timeline.canvas.x(
                        first["start"]
                    )),
                    0,
                    20,
                    10
                )

            self.update_text_preview()

            self.save()

            self.caption_panel.set_progress(100)

            self.caption_panel.set_status(
                f"Completed! "
                f"{len(items)} captions generated."
            )

        except Exception as error:

            self.captions_failed(str(error))


    def captions_failed(self, message):

        self.caption_panel.set_progress(0)

        self.caption_panel.set_status(
            "Transcription failed."
        )

        QMessageBox.warning(
            self,
            "Caption Error",
            message
        )


    def cancel_captions(self):

        if self.caption_worker:

            self.caption_worker.cancel()


    def captions_cancelled(self):

        self.caption_panel.set_progress(0)

        self.caption_panel.set_status(
            "Transcription cancelled."
        )


    def caption_worker_finished(self):

        worker = self.caption_worker

        self.caption_worker = None

        if worker:

            worker.deleteLater()

        self.caption_panel.set_running(False)

        self.timeline.setEnabled(True)


    def drop_media(self,i,t):
        if not 0<=i<len(self.project['media']): return
        source=self.project['media'][i]
        if media_kind(source)=='audio':
            self.add_audio_layer(i,t)
            return
        if media_kind(source) not in ('image','video'): return
        self.engine.pause();self.checkpoint()
        index=self.insertion_index(t)
        c=append_clip(self.project,source)
        self.project['clips'].pop()
        self.project['clips'].insert(index,c)
        self.timeline.canvas.selection=c['id']
        self.edited(sum(clip_duration(x) for x in self.project['clips'][:index]))
    def timeline_edit(self, change):

        mode, i, delta, t = change
        clips = self.project["clips"]

        if not 0 <= i < len(clips):
            return

        self.engine.pause()

        c = clips[i]

        start = sum(
            clip_duration(x)
            for x in clips[:i]
        )

        media = next(
            (
                m for m in self.project["media"]
                if m["path"] == c["path"]
            ),
            {}
        )

        is_image = (
            media.get("type") == "image"
            or Path(c["path"]).suffix.lower()
            in self.IMAGE_EXT
        )

        self.checkpoint()

        if mode == "move":

            target = self.insertion_index(t)

            clips.pop(i)

            target -= int(target > i)

            clips.insert(target, c)

            start = sum(
                clip_duration(x)
                for x in clips[:target]
            )

        elif mode == "left":

            if is_image:

                length = c["out"] - c["in"]

                c["in"] = 0
                c["out"] = max(100, length - delta)

            else:

                c["in"] = max(
                    0,
                    min(c["out"] - 100, c["in"] + round(delta*clip_speed(c)))
                )

        elif mode == "right":

            if is_image:

                # Images have no source duration limit

                c["out"] = max(
                    c["in"] + 100,
                    c["out"] + delta
                )

            else:

                limit = media.get(
                    "duration",
                    c["out"]
                )

                c["out"] = max(
                    c["in"] + 100,
                    min(limit, c["out"] + round(delta*clip_speed(c)))
                )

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
        media_type = "audio" if ext in self.AUDIO_EXT or (self.probe.hasAudio() and not self.probe.hasVideo()) else "video"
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
    def media_menu(self, pos):
        row = self.library.indexAt(pos).row()
        if row < 0: return
        menu = QMenu(self)
        remove = menu.addAction("Delete Media")
        if menu.exec(self.library.viewport().mapToGlobal(pos)) == remove:
            self.remove_media(row)

    def remove_media(self, row):
        if self.caption_worker is not None or not 0 <= row < len(self.project['media']): return
        path = self.project['media'][row]['path']
        if QMessageBox.question(self, "Delete media", "Remove this media and all timeline clips using it? Original file stays on disk.") != QMessageBox.StandardButton.Yes: return
        self.engine.pause(); self.checkpoint()
        self.project['media'][:] = [m for m in self.project['media'] if m['path'] != path]
        self.project['clips'][:] = [c for c in self.project['clips'] if c['path'] != path]
        for track in self.project.get('tracks', []):
            if 'items' in track: track['items'][:] = [i for i in track['items'] if i.get('path') != path]
        ensure_tracks(self.project)
        self.finish_bulk_edit()

    def timeline_menu(self, pos):
        from widgets.timeline import TRACK_HEIGHT
        canvas = self.timeline.canvas
        hit = next((e for e in canvas.entries() if canvas.track_y(e[3]) <= pos.y() < canvas.track_y(e[3])+TRACK_HEIGHT-6 and canvas.x(e[1]) <= pos.x() < canvas.x(e[2])), None)
        if not hit:return
        clip,start,end,row,ident=hit
        menu=QMenu(self)
        if isinstance(ident,int):
            lift=menu.addAction("Move to overlay")
            extract=menu.addAction("Extract Audio")
            chosen=menu.exec(canvas.mapToGlobal(pos))
            if chosen==lift:
                self.move_visual_clip((clip["id"],start,None,True))
                return
            if chosen!=extract or self.caption_worker is not None or clip.get("audio_extracted"):return
            from engine.export_video import probe
            import shutil
            try:
                if not any(s["codec_type"]=="audio" for s in probe(clip["path"],shutil.which("ffprobe") or "ffprobe")):
                    raise ValueError("No audio stream found.")
            except Exception as error:
                QMessageBox.warning(self,"Extract Audio",str(error));return
            self.engine.pause();self.checkpoint()
            add_item(self.project,"audio",start,end-start,path=clip["path"],name="Audio - "+clip["name"],media_type="audio",source_in=clip["in"],audio_track=clip.get("audio_track",0),speed=clip_speed(clip),audio=audio_settings(clip))
            clip["audio_extracted"]=True
            self.finish_bulk_edit()
        elif clip.get("type") in ("text","overlay"):
            tracks=canvas.tracks();main_row=next(i for i,tr in enumerate(tracks) if tr["type"]=="video")
            up=menu.addAction("Move layer up");up.setEnabled(row>0)
            down=menu.addAction("Move layer down");down.setEnabled(row+1<main_row)
            chosen=menu.exec(canvas.mapToGlobal(pos))
            if chosen==up and row>0:self.move_visual_clip((clip["id"],start,tracks[row-1]["id"],True))
            elif chosen==down and row+1<main_row:self.move_visual_clip((clip["id"],start,tracks[row+1]["id"],False))

    def refresh_library(self):
        self.library.set_media(self.project['media'])
    def add_clip(self):
        i=self.library.currentRow()
        if not 0<=i<len(self.project["media"]): return
        self.drop_media(i,self.engine.t if media_kind(self.project['media'][i])=='audio' else main_duration(self.project))
    def edited(self,t):
        self.engine.invalidate_timeline()
        self.engine.seek(min(t,duration(self.project)),False)
        self.timeline.refresh()
        self.timeline.canvas.select_ids({self.timeline.canvas.selection},self.timeline.canvas.selection)
        self.save()
    def split_clip(self):
        uid=self.timeline.canvas.selection
        item=get_item(self.project,uid)
        t=self.engine.t
        if item:
            offset=t-item['start']
            if item.get('auto_caption') or not 100<=offset<=item['duration']-100: return
            from core.tracks import get_track
            self.engine.pause();self.checkpoint()
            right=deepcopy(item);right['id']=uuid4().hex;right['start']=t;right['duration']-=offset
            if right.get('media_type') in ('audio','video'): right['source_in']=right.get('source_in',0)+round(offset*clip_speed(right))
            item['duration']=offset
            if item.get("type")=="overlay":
                trim_overlay_keyframes(item,0,offset)
                trim_overlay_keyframes(right,offset,right["duration"])
            get_track(self.project,item['track'])['items'].append(right)
            self.finish_bulk_edit()
            return
        self.engine.pause();self.checkpoint()
        if split(self.project,t): self.edited(t)
    def trim(self,left):
        if get_item(
            self.project,
            self.timeline.canvas.selection
        ):
            return
        self.engine.pause();t=self.engine.t;hit=locate(self.project,t)
        if not hit:return
        i,c,start=hit;cut=c['in']+round((t-start)*clip_speed(c))
        if min(cut-c['in'],c['out']-cut)<100:return
        c['in' if left else 'out']=cut;self.edited(start if left else t)
    def selected_objects(self,kind=None):
        canvas=self.timeline.canvas
        return [e[0] for e in canvas.entries() if e[0]["id"] in canvas.selected_ids
                and (kind is None or ("video" if isinstance(e[4],int) else e[0].get("type"))==kind)]

    def refresh_background_result(self, item, overlay=False):
        if overlay:
            start = item["start"]
            end = start + item["duration"]
        else:
            index = next((i for i,c in enumerate(self.project["clips"]) if c["id"] == item["id"]), None)
            if index is None:
                return
            start = self.engine.clip_start(index)
            end = start + clip_duration(item)
        current = start <= self.engine.t < end
        selected = self.timeline.canvas.selection == item["id"]
        if current or selected:
            self.engine.pause()
            t = self.engine.t if current else start
            self.engine.seek(min(t, duration(self.project)), False)
        self.timeline.canvas.update()
        self.update_text_preview()
        self.save()

    def open_export(self):
        from widgets.export_dialog import ExportDialog
        if self.bg_controller.busy:
            QMessageBox.information(self, "Export", "Wait for background removal to finish or cancel it.")
            return
        if self.caption_worker is not None:
            QMessageBox.warning(self, 'Export', 'Wait for caption generation to finish.')
            return
        self.engine.pause()
        self.render_cache.set_exporting(True)
        try:
            ExportDialog(self.project,self).exec()
        finally:
            self.render_cache.set_exporting(False)

    def setup_edit_shortcuts(self):
        self.clipboard_clips = []
        self.attribute_clipboard = None
        self.undo_stack = []
        self.redo_stack = []
        self.shortcuts = []
        canvas = self.timeline.canvas
        actions = {
            'Ctrl+A': ('Select all clips', lambda: canvas.select_ids([e[0]['id'] for e in canvas.entries()])),
            'Ctrl+Shift+A': ('Select all text', self.select_all_text),
            'Delete': ('Delete selection', self.delete_clip), 'Backspace': ('Delete selection', self.delete_clip),
            'Ctrl+C': ('Copy', self.copy_clips), 'Ctrl+X': ('Cut', lambda: (self.copy_clips(), self.delete_clip())),
            'Ctrl+V': ('Paste', self.paste_clips), 'Ctrl+Shift+C': ('Copy attributes', self.copy_attributes),
            'Ctrl+Shift+V': ('Paste attributes', self.paste_attributes),
            'Ctrl+Z': ('Undo bulk edit', lambda: self.restore_edit(False)), 'Ctrl+Shift+Z': ('Redo bulk edit', lambda: self.restore_edit(True)),
            'Ctrl+B': ('Split main video', self.split_clip), 'Ctrl+Shift+B': ('Split all at playhead', self.split_all),
            'A': ('Select mode', lambda: setattr(canvas,'split_mode',False)), 'B': ('Split mode', lambda: setattr(canvas,'split_mode',True)),
            '[': ('Select leftward', lambda: canvas.select_ids([e[0]['id'] for e in canvas.entries() if e[1]<self.engine.t])),
            ']': ('Select rightward', lambda: canvas.select_ids([e[0]['id'] for e in canvas.entries() if e[2]>self.engine.t])),
            'Ctrl++': ('Zoom in', lambda: self.zoom_slider.setValue(self.zoom_slider.value()+10)),
            'Ctrl+=': ('Zoom in', lambda: self.zoom_slider.setValue(self.zoom_slider.value()+10)),
            'Ctrl+-': ('Zoom out', lambda: self.zoom_slider.setValue(self.zoom_slider.value()-10)),
            'K': ('Pause', self.engine.pause), 'L': ('Play forward', lambda: self.engine.seek(self.engine.t,True)),
            'Q': ('Trim left', lambda: self.trim(True)), 'W': ('Trim right', lambda: self.trim(False)),
            'Shift+Alt+K': ('Add keyframe', self.add_current_keyframe), 'Ctrl+I': ('Import media', self.import_media),
            'Ctrl+F': ('Full screen', self.toggle_fullscreen), 'Esc': ('Exit full screen', lambda: self.showNormal() if self.isFullScreen() else None),
            'Ctrl+E': ('Export video', self.open_export),
            'Ctrl+Q': ('Close editor', self.close), 'Space': ('Play / pause', self.engine.toggle),
        }
        self.shortcut_actions = actions
        for key, (_, callback) in actions.items():
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda cb=callback: self.run_edit_shortcut(cb))
            self.shortcuts.append(shortcut)
        canvas.splitRequested.connect(self.split_selected_at_playhead)
        button = QPushButton('Select text')
        button.clicked.connect(self.select_all_text)
        self.left_tabs.setCornerWidget(button)
        self.menuBar().addAction('Shortcuts', self.show_shortcuts)
        QApplication.instance().focusChanged.connect(self.update_shortcut_focus)
        self.update_shortcut_focus(None, QApplication.focusWidget())

    def update_shortcut_focus(self, old, new):
        editing = False
        while new is not None:
            if isinstance(new, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)):
                editing = True
                break
            new = new.parentWidget()
        for shortcut in self.shortcuts:
            shortcut.setEnabled(not editing)

    def run_edit_shortcut(self, callback):
        if self.caption_worker is None:
            callback()

    def show_shortcuts(self):
        QMessageBox.information(self, 'Keyboard shortcuts', '\n'.join(f'{key}  —  {label}' for key,(label,_) in self.shortcut_actions.items()))

    def select_all_text(self):
        canvas = self.timeline.canvas
        canvas.select_ids([e[0]['id'] for e in canvas.entries() if e[0].get('type')=='text'])

    def before_inspector_change(self,kind,key,items):
        if hasattr(self,"render_cache"):self.render_cache.note_activity()
        # Group a continuous slider gesture / typing burst into one undo step.
        token=(kind,key,tuple(sorted(i["id"] for i in items)))
        now=monotonic()
        old=getattr(self,"_property_edit",None)
        if old is None or old[0]!=token or now-old[1]>.7:
            self.checkpoint()
        self._property_edit=(token,now)

    def checkpoint(self):
        self._property_edit=None
        self.undo_stack.append(deepcopy(self.project))
        self.undo_stack[:] = self.undo_stack[-30:]
        self.redo_stack.clear()

    def restore_edit(self, redo):
        self._property_edit=None
        source, target = (self.redo_stack,self.undo_stack) if redo else (self.undo_stack,self.redo_stack)
        if not source: return
        target.append(deepcopy(self.project))
        state = source.pop()
        cache_settings={k:v for k,v in self.project.items() if k.startswith("render_cache_")}
        self.project.clear(); self.project.update(state);self.project.update(cache_settings)
        self.finish_bulk_edit()

    def finish_bulk_edit(self):
        self.engine.invalidate_timeline()
        self.refresh_library()
        for panel in (self.effects_panel,self.transitions_panel):panel.set_presets(merge_presets(load_presets(),self.project.get("fx_presets",[])))
        self.timeline.canvas.select_ids(set())
        self.text_inspector.item = None
        self.text_inspector.items = []
        self.audio_inspector.item=None
        self.audio_inspector.items=[]
        self.overlay_inspector.item=None
        self.overlay_inspector.items=[]
        self.engine.seek(min(self.engine.t,duration(self.project)),False)
        self.timeline.refresh()
        self.update_text_preview()
        self.save()

    def delete_clip(self):
        ids = set(self.timeline.canvas.selected_ids)
        if not ids or self.caption_worker is not None: return
        self.checkpoint()
        self.project['clips'][:] = [c for c in self.project['clips'] if c['id'] not in ids]
        for track in ensure_tracks(self.project):
            if 'items' in track:
                track['items'][:] = [i for i in track['items'] if i['id'] not in ids]
        ensure_tracks(self.project)
        self.finish_bulk_edit()

    def copy_clips(self):
        self.clipboard_clips = [(deepcopy(e[0]),e[1],isinstance(e[4],int)) for e in self.timeline.canvas.entries() if e[0]['id'] in self.timeline.canvas.selected_ids]

    def paste_clips(self):
        if not self.clipboard_clips: return
        self.checkpoint()
        origin = min(e[1] for e in self.clipboard_clips)
        at = self.engine.t
        index = self.insertion_index(at)
        ids = []
        for item,start,video in self.clipboard_clips:
            item = deepcopy(item); item['id'] = uuid4().hex; ids.append(item['id'])
            if video:
                self.project['clips'].insert(index,item); index += 1
            else:
                item['start'] = at+start-origin
                track = find_free_track(self.project,item['type'],item['start'],item['duration'])
                item['track'] = track['id']; track['items'].append(item)
        self.finish_bulk_edit()
        self.timeline.canvas.select_ids(ids)

    def copy_attributes(self):
        items = self.selected_objects()
        if items:
            self.attribute_clipboard = (items[0].get('type','video'), {k:deepcopy(items[0][k]) for k in ('style','video','adjustments','audio') if k in items[0]})

    def paste_attributes(self):
        if not self.attribute_clipboard: return
        kind, attrs = self.attribute_clipboard
        items = [i for i in self.selected_objects() if i.get('type','video')==kind]
        if not items: return
        self.checkpoint()
        for item in items: item.update(deepcopy(attrs))
        self.timeline.canvas.select_ids(self.timeline.canvas.selected_ids,self.timeline.canvas.selection)
        self.engine.apply_clip_settings(); self.update_text_preview(); self.save()

    def split_selected_at_playhead(self):
        if self.timeline.canvas.selection:
            self.split_clip()

    def split_all(self):
        t = self.engine.t
        self.checkpoint()
        split(self.project,t)
        for track in ensure_tracks(self.project):
            for item in list(track.get('items',[])):
                offset = t-item['start']
                if item.get('auto_caption') or not 100<=offset<=item['duration']-100: continue
                right = deepcopy(item); right['id']=uuid4().hex; right['start']=t; right['duration']-=offset
                if right.get('media_type') in ('video','audio'): right['source_in']=right.get('source_in',0)+round(offset*clip_speed(right))
                item['duration']=offset
                if item.get("type")=="overlay":
                    trim_overlay_keyframes(item,0,offset)
                    trim_overlay_keyframes(right,offset,right["duration"])
                track['items'].append(right)
        self.finish_bulk_edit()

    def on_time(self, t):

        self.timeline.set_time(t)

        s = t // 1000

        label = f"{s // 60:02d}:{s % 60:02d}"
        if self.time.text() != label:
            self.time.setText(label)

        self.project["playhead"] = t / 1000

        self.refresh_keyframe_controls(t)
        if not self.engine.want_play:
            self.update_text_preview()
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
        if self.beat_worker is not None:
            self.cancel_beats();event.ignore();return
        if self.bg_controller.busy:
            self.bg_controller.cancel()
            event.ignore()
            return
        if (
            self.caption_worker is not None
            and self.caption_worker.isRunning()
        ):
            self.caption_worker.cancel()
            self.caption_panel.set_status(
                "Cancelling transcription..."
            )
            event.ignore()
            return
        self.engine.pause(refresh_proxy=False);self.project['name']=self.name.text().strip() or self.project['name']
        if not self.save():event.ignore();QMessageBox.warning(self,'Save failed','Could not save project');return
        self.render_cache.close()
        self.video_overlays.stop();self.layer_audio.stop();self.text_timer.stop();self.timer.stop();self.current=None;self.queue.clear();self.probe.stop();self.timeline.canvas.media_cache.close();self.engine.stop();event.accept()
        if not self._closing:self._closing=True;self.returnHome.emit()
