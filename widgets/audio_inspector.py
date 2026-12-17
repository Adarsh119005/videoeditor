from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,
                              QSlider,QSpinBox,QDoubleSpinBox,QCheckBox,QComboBox)
from core.adjustments import DEFAULT_AUDIO
from core.audio_tracks import list_tracks

from widgets.batch_controls import (MixedNumber, selection_targets, before_edit,
                                   mixed, blocked, load_check, check_value)

class AudioInspector(QWidget):
    changed=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self.item=None;self.items=[];self.target_provider=None;self.before_change=None;self.loading=False
        box=QVBoxLayout(self);title=QLabel("AUDIO SETTINGS")
        title.setStyleSheet("font-weight:bold;color:#EBC451;");box.addWidget(title)
        self.name=QLabel();self.name.setWordWrap(True);box.addWidget(self.name)
        self.stream=QComboBox();box.addWidget(QLabel("Audio stream"));box.addWidget(self.stream)
        self.stream.activated.connect(lambda i:self.set_value("audio_track",i))
        row=QHBoxLayout();row.addWidget(QLabel("Volume"))
        self.volume=QSlider(Qt.Orientation.Horizontal);self.volume.setRange(0,200)
        self.value=QSpinBox();self.value.setRange(0,200);self.value.setSuffix("%")
        self.volume_binding=MixedNumber(self.value,lambda v:self.set_value("volume",v),self.volume)
        row.addWidget(self.volume,1);row.addWidget(self.value);box.addLayout(row)
        self.fades={};self.fade_bindings={}
        for key,label in (("fade_in","Fade in"),("fade_out","Fade out")):
            row=QHBoxLayout();row.addWidget(QLabel(label));spin=QDoubleSpinBox()
            spin.setRange(0,60);spin.setSingleStep(.1);spin.setSuffix(" s")
            self.fade_bindings[key]=MixedNumber(spin,lambda v,k=key:self.set_value(k,v))
            row.addWidget(spin);box.addLayout(row);self.fades[key]=spin
        self.mute=QCheckBox("Mute clip");self.mute.stateChanged.connect(self.mute_changed);box.addWidget(self.mute)
        box.addStretch()
    def targets(self):
        return selection_targets(self.item,self.items,self.target_provider)

    def select(self,item,items=None):
        self.loading=True;self.item=item
        self.items=selection_targets(item,items or [item])
        count=len(self.items)
        self.name.setText(f"{count} audio clips selected" if count>1 else item.get("name","Audio"))
        self.volume_binding.load([int(i.get("audio",{}).get("volume",100)) for i in self.items])
        for key,binding in self.fade_bindings.items():
            binding.load([float(i.get("audio",{}).get(key,0)) for i in self.items])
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
            else:item.setdefault("audio",dict(DEFAULT_AUDIO))[key]=value
        self.changed.emit()
