from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSlider,
    QSpinBox,
    QPushButton, QCheckBox
)


from core.overlays import overlay_style
from core.keyframes import get_keyframes, add_keyframe
from widgets.batch_controls import (MixedNumber, selection_targets, before_edit,
                                   load_check, check_value)


class OverlayInspector(QWidget):

    changed = Signal()

    def __init__(self, parent=None, bg_controller=None):

        super().__init__(parent)

        self.item = None
        self.items = []
        self.target_provider = None
        self.before_change = None
        self.time_provider = None
        self.loading = False
        self.rows = {}
        self.bindings = {}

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
        self.add_slider("Blur", "blur", 0, 100, 0)

        reset = QPushButton("Reset Transform")

        reset.clicked.connect(
            self.reset_settings
        )

        self.layout.addWidget(reset)
        self.audio=QCheckBox("Include overlay audio")
        self.audio.stateChanged.connect(self.toggle_audio)
        self.layout.addWidget(self.audio)
        self.bg_panel = None
        if bg_controller is not None:
            from widgets.background_remover import BackgroundPanel
            self.bg_panel = BackgroundPanel(bg_controller)
            self.layout.addWidget(self.bg_panel)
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

        self.bindings[key] = MixedNumber(spin,lambda value,k=key:self.set_value(k,value),slider)

        row.addWidget(label)
        row.addWidget(slider, 1)
        row.addWidget(spin)

        self.layout.addLayout(row)

        self.rows[key] = (
            slider,
            spin,
            default
        )

    def targets(self):
        return selection_targets(self.item,self.items,self.target_provider)

    def select_overlay(self, item, items=None):
        self.loading=True
        self.item=item
        self.items=selection_targets(item,items or [item])
        count=len(self.items)
        videos=[i for i in self.items if i.get("media_type")=="video"]
        self.audio.setVisible(bool(videos))
        load_check(self.audio,[not i.get("muted",True) for i in videos])
        if self.bg_panel is not None:
            self.bg_panel.select(item if count==1 else None,overlay=True)
        self.name.setText(f"{count} overlays selected" if count>1 else item.get("name","Overlay"))
        for key,(_,_,default) in self.rows.items():
            values=[round(overlay_style(i,self.time_provider() if self.time_provider else i["start"]).get(key,default))
                    if count==1 else int(i.get("style",{}).get(key,default)) for i in self.items]
            self.bindings[key].load(values)
        self.loading=False

    def refresh_animated_values(self, time):
        targets=self.targets()
        if self.loading or len(targets)!=1:
            return
        item=targets[0]
        style=overlay_style(item,time)
        for key,(_,_,default) in self.rows.items():
            if get_keyframes(item,"style",key):
                self.bindings[key].load([round(style.get(key,default))])

    def set_value(self,key,value):
        targets=self.targets()
        if self.loading or not targets:
            return
        if all(i.get("style",{}).get(key)==value and not get_keyframes(i,"style",key) for i in targets):
            return
        before_edit(self,key,targets)
        for item in targets:
            frames=get_keyframes(item,"style",key)
            item.setdefault("style",{})[key]=value
            if frames:
                if len(targets)>1:
                    for frame in frames:
                        frame["value"]=value
                else:
                    now=self.time_provider() if self.time_provider else item["start"]
                    local=max(0,min(item["duration"]-1,now-item["start"]))
                    add_keyframe(item,"style",key,local,value)
        self.changed.emit()

    def toggle_audio(self,state):
        checked=check_value(state)
        targets=[i for i in self.targets() if i.get("media_type")=="video"]
        if self.loading or checked is None or not targets:
            return
        before_edit(self,"audio",targets)
        for item in targets:
            item["muted"]=not checked
        load_check(self.audio,[checked])
        self.changed.emit()

    def reset_settings(self):
        targets=self.targets()
        if self.loading or not targets:
            return
        before_edit(self,"reset.transform",targets)
        # Write every default directly, including rows where the primary was
        # already at its default and no valueChanged signal would be emitted.
        for item in targets:
            item.get("keyframes",{}).pop("style",None)
        for key,(_,_,default) in self.rows.items():
            for item in targets:
                item.setdefault("style",{})[key]=default
            self.bindings[key].load([default])
        self.changed.emit()
