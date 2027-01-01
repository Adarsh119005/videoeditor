from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,
                              QSlider,QSpinBox,QDoubleSpinBox,QCheckBox,QComboBox)
from core.audio_mix import audio_settings,track_volume
from core.editing import clip_speed
from core.audio_tracks import list_tracks

from widgets.batch_controls import (MixedNumber, selection_targets, before_edit,
                                   mixed, blocked, load_check, check_value)

class AudioInspector(QWidget):
    changed=Signal()
    speedChanged=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self.item=None;self.items=[];self.target_provider=None;self.before_change=None;self.loading=False;self.track_provider=None
        box=QVBoxLayout(self);title=QLabel("AUDIO SETTINGS")
        title.setStyleSheet("font-weight:bold;color:#EBC451;");box.addWidget(title)
        self.name=QLabel();self.name.setWordWrap(True);box.addWidget(self.name)
        self.stream=QComboBox();box.addWidget(QLabel("Audio stream"));box.addWidget(self.stream)
        self.stream.activated.connect(lambda i:self.set_value("audio_track",i))
        row=QHBoxLayout();row.addWidget(QLabel("Clip volume"))
        self.volume=QSlider(Qt.Orientation.Horizontal);self.volume.setRange(0,200)
        self.value=QSpinBox();self.value.setRange(0,200);self.value.setSuffix("%")
        self.volume_binding=MixedNumber(self.value,lambda v:self.set_value("volume",v),self.volume)
        row.addWidget(self.volume,1);row.addWidget(self.value);box.addLayout(row)
        self.track_label=QLabel("Track volume")
        row=QHBoxLayout();row.addWidget(self.track_label)
        self.track_slider=QSlider(Qt.Orientation.Horizontal);self.track_slider.setRange(0,200)
        self.track_value=QSpinBox();self.track_value.setRange(0,200);self.track_value.setSuffix("%")
        self.track_binding=MixedNumber(self.track_value,self.set_track_volume,self.track_slider)
        hint="Volume of every audio clip on the selected track(s). Applied in preview and final export, independently of clip volume."
        self.track_slider.setToolTip(hint);self.track_value.setToolTip(hint);self.track_label.setToolTip(hint)
        row.addWidget(self.track_slider,1);row.addWidget(self.track_value);box.addLayout(row)
        self.fades={};self.fade_bindings={}
        for key,label in (("fade_in","Fade in"),("fade_out","Fade out")):
            row=QHBoxLayout();row.addWidget(QLabel(label));spin=QDoubleSpinBox()
            spin.setRange(0,60);spin.setSingleStep(.1);spin.setSuffix(" s")
            self.fade_bindings[key]=MixedNumber(spin,lambda v,k=key:self.set_value(k,v))
            row.addWidget(spin);box.addLayout(row);self.fades[key]=spin
        row=QHBoxLayout();row.addWidget(QLabel("Speed"))
        self.speed=QDoubleSpinBox();self.speed.setRange(.25,4.);self.speed.setDecimals(2);self.speed.setSingleStep(.01);self.speed.setSuffix("x");self.speed.setKeyboardTracking(False)
        self.speed_binding=MixedNumber(self.speed,self.set_speed);row.addWidget(self.speed);box.addLayout(row)
        self.speed.setToolTip("Retimes the selected audio clip; pitch is preserved on export. The timeline length changes automatically.")
        self.mute=QCheckBox("Mute clip");self.mute.stateChanged.connect(self.mute_changed);box.addWidget(self.mute)
        box.addStretch()
    def targets(self):
        return selection_targets(self.item,self.items,self.target_provider)

    def selected_tracks(self,items=None):
        if self.track_provider is None:return []
        tracks=[];seen=set()
        for item in self.targets() if items is None else items:
            track=self.track_provider(item)
            if track is not None and track.get("id") not in seen:
                seen.add(track.get("id"));tracks.append(track)
        return tracks

    def set_track_volume(self,value):
        if self.loading:return
        tracks=self.selected_tracks()
        if not tracks or all(track_volume(t)==value for t in tracks):return
        before_edit(self,"track.volume",tracks)
        for track in tracks:track["volume"]=value
        self.changed.emit()

    def select(self,item,items=None):
        self.loading=True;self.item=item
        self.items=selection_targets(item,items or [item])
        count=len(self.items)
        self.name.setText(f"{count} audio clips selected" if count>1 else item.get("name","Audio"))
        self.volume_binding.load([round(audio_settings(i)["volume"]) for i in self.items])
        self.speed_binding.load([clip_speed(i) for i in self.items])
        tracks=self.selected_tracks(self.items)
        self.track_label.setText("Track volume" if len(tracks)<=1 else f"{len(tracks)} track volumes")
        self.track_slider.setEnabled(bool(tracks));self.track_value.setEnabled(bool(tracks))
        self.track_binding.load([round(track_volume(t)) for t in tracks] or [100])
        for key,binding in self.fade_bindings.items():
            binding.load([audio_settings(i)[key] for i in self.items])
        load_check(self.mute,[bool(i.get("muted")) for i in self.items])
        same=len({i.get("path") for i in self.items})==1
        tracks=list_tracks(item["path"]) if same else []
        with blocked(self.stream):
            self.stream.clear()
            self.stream.addItems(tracks or ["Default stream" if same else "Select one media source"])
            indices=[int(i.get("audio_track",0)) for i in self.items]
            self.stream.setPlaceholderText("Mixed")
            self.stream.setCurrentIndex(-1 if same and mixed(indices) else min(max(0,indices[0]),self.stream.count()-1))
        self.stream.setEnabled(same and len(tracks)>1)
        self.loading=False

    def mute_changed(self,state):
        value=check_value(state)
        if not self.loading and value is not None:
            self.set_value("muted",value)
            load_check(self.mute,[value])

    def set_value(self,key,value):
        targets=self.targets()
        if self.loading or not targets:
            return
        if key=="audio_track" and (value<0 or len({i.get("path") for i in targets})!=1):
            return
        before_edit(self,key,targets)
        for item in targets:
            if key in ("audio_track","muted"):item[key]=value
            else:
                # Migrate legacy settings without resetting another slider.
                item["audio"]={**audio_settings(item),key:value}
        self.changed.emit()

    def set_speed(self,value):
        targets=self.targets()
        if self.loading or not targets:return
        speed=max(.25,min(4.,float(value)))
        if all(abs(clip_speed(i)-speed)<1e-6 for i in targets):return
        before_edit(self,"speed",targets)
        for item in targets:
            # Keep the same trimmed source interval instead of changing the
            # amount of audio played when the timeline duration changes.
            source_span=max(1,round(item["duration"]*clip_speed(item)))
            item["speed"]=speed
            item["duration"]=max(1,round(source_span/speed))
        self.speedChanged.emit()
