from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QTextEdit, QPushButton,
    QFontComboBox, QSpinBox, QSlider,
    QColorDialog, QCheckBox, QTabWidget,
    QScrollArea, QComboBox
)


from widgets.batch_controls import (MixedNumber, selection_targets, before_edit, mixed,
                                   blocked, load_check, check_value, load_combo)


class TextInspector(QWidget):

    changed = Signal()

    def __init__(self, parent=None):

        super().__init__(parent)

        self.item = None
        self.items = []
        self.loading = False
        self.rows = {}
        self.bindings = {}
        self.checks = {}
        self.target_provider = None
        self.before_change = None

        layout = QVBoxLayout(self)
        self.selection_label = QLabel()
        self.selection_label.setStyleSheet("color:#EBC451;")
        layout.addWidget(self.selection_label)
        self.selection_label.hide()

        self.tabs = QTabWidget()

        layout.addWidget(self.tabs)

        # Basic tab

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        basic = QWidget()
        self.basic_layout = QVBoxLayout(basic)

        scroll.setWidget(basic)

        self.tabs.addTab(scroll, "Basic")

        self.basic_layout.addWidget(
            QLabel("Text Content")
        )

        self.content = QTextEdit()
        self.content.setMaximumHeight(85)

        self.content.textChanged.connect(
            self.update_text
        )

        self.basic_layout.addWidget(self.content)
        self.caption_animation = QComboBox()
        self.caption_animation.addItems(["highlight", "pop", "karaoke", "none"])
        self.caption_animation.currentTextChanged.connect(lambda v: self.set_style("caption_animation", v) if v else None)
        self.caption_animation_label = QLabel("Caption animation")
        self.basic_layout.addWidget(self.caption_animation_label)
        self.basic_layout.addWidget(self.caption_animation)

        self.basic_layout.addWidget(
            QLabel("Font")
        )

        self.font = QFontComboBox()

        self.font.currentFontChanged.connect(
            lambda font:
            self.set_style("font", font.family())
        )

        self.font.activated.connect(lambda _i: self.set_style("font",self.font.currentFont().family()))
        self.basic_layout.addWidget(self.font)

        # Formatting

        formatting = QHBoxLayout()

        for name, key in [
            ("Bold", "bold"),
            ("Italic", "italic"),
            ("Underline", "underline")
        ]:

            check = QCheckBox(name)

            check.stateChanged.connect(lambda state, k=key: self.set_check(k,state))

            self.checks[key] = check

            formatting.addWidget(check)

        self.basic_layout.addLayout(formatting)

        self.color_button = QPushButton("Text Color")

        self.color_button.clicked.connect(
            lambda: self.pick_color("color")
        )

        self.basic_layout.addWidget(
            self.color_button
        )

        self.stroke_button = QPushButton("Stroke Color")

        self.stroke_button.clicked.connect(
            lambda: self.pick_color("stroke_color")
        )

        self.basic_layout.addWidget(
            self.stroke_button
        )
        self.active_color_button = QPushButton("Highlight Color")
        self.active_color_button.clicked.connect(lambda: self.pick_color("active_color"))
        self.basic_layout.addWidget(self.active_color_button)
        self.active_color_button.hide()

        self.add_slider("Font Size", "size", 8, 300, 48)
        self.add_slider("Stroke", "stroke_width", 0, 20, 0)

        self.basic_layout.addWidget(
            QLabel("TRANSFORM")
        )

        self.add_slider("Scale", "scale", 10, 500, 100)
        self.add_slider("Position X", "x", -100, 100, 0)
        self.add_slider("Position Y", "y", -100, 100, 0)
        self.add_slider("Rotation", "rotation", -180, 180, 0)
        self.add_slider("Opacity", "opacity", 0, 100, 100)

        self.basic_layout.addStretch()

        # Animation tab

        animation = QWidget()
        animation_layout = QVBoxLayout(animation)

        self.animations = {}

        options = {
            "animation_in": [
                "None", "Fade In", "Zoom In",
                "Slide Left", "Slide Right",
                "Slide Up", "Typewriter"
            ],

            "animation_out": [
                "None", "Fade Out",
                "Zoom Out", "Slide Down"
            ],

            "animation_loop": [
                "None", "Pulse", "Blink", "Bounce"
            ]
        }

        for key, values in options.items():

            animation_layout.addWidget(
                QLabel(key.replace("_", " ").title())
            )

            combo = QComboBox()
            combo.addItems(values)

            combo.currentTextChanged.connect(
                lambda value, k=key:
                self.set_style(k, value)
            )

            self.animations[key] = combo

            animation_layout.addWidget(combo)

        animation_layout.addWidget(
            QLabel("Animation Duration (ms)")
        )

        self.animation_duration = QSpinBox()

        self.animation_duration.setRange(100, 5000)
        self.animation_duration.setValue(500)

        self.animation_duration_binding = MixedNumber(self.animation_duration,
            lambda value:self.set_style("animation_duration", value))

        animation_layout.addWidget(
            self.animation_duration
        )

        animation_layout.addStretch()

        self.tabs.addTab(animation, "Animation")

    def add_slider(
        self, label, key, minimum, maximum, default
    ):

        row = QHBoxLayout()

        title = QLabel(label)
        title.setMinimumWidth(75)

        slider = QSlider(Qt.Horizontal)

        slider.setRange(minimum, maximum)
        slider.setValue(default)

        spin = QSpinBox()

        spin.setRange(minimum, maximum)
        spin.setValue(default)
        spin.setFixedWidth(60)

        self.bindings[key] = MixedNumber(spin,lambda value,k=key:self.set_style(k,value),slider)

        row.addWidget(title)
        row.addWidget(slider, 1)
        row.addWidget(spin)

        self.basic_layout.addLayout(row)

        self.rows[key] = (slider, spin, default)

    def targets(self):
        return selection_targets(self.item,self.items,self.target_provider)

    @staticmethod
    def style_value(item,key,default):
        # Caption defaults differ from ordinary text in older projects.
        if item.get("auto_caption"):
            default = {"size":36,"stroke_width":3,"bold":True,"y":65,
                       "active_color":"#FFE135"}.get(key,default)
        return item.get("style",{}).get(key,default)

    def select_text(self, item, items=None):
        from PySide6.QtGui import QFont
        self.loading = True
        self.item = item
        self.items = selection_targets(item,items or [item])
        self.selection_label.setText(f"{len(self.items)} text clips selected")
        self.selection_label.setVisible(len(self.items)>1)
        self.content.setReadOnly(len(self.items)>1)
        self.content.setToolTip("Text content stays independent in a multi-selection." if len(self.items)>1 else "")
        self.content.setPlainText(item.get("text", "Default Text"))
        self.font.setCurrentFont(QFont(self.style_value(item,"font","Arial")))
        fonts=[self.style_value(i,"font","Arial") for i in self.items]
        self.font.setToolTip("Mixed fonts — select a font to apply it to all selected text." if mixed(fonts) else "")
        for key, check in self.checks.items():
            load_check(check,[self.style_value(i,key,False) for i in self.items])
        for key, (_,_,default) in self.rows.items():
            self.bindings[key].load([int(self.style_value(i,key,default)) for i in self.items])
        for key, combo in self.animations.items():
            load_combo(combo,[self.style_value(i,key,"None") for i in self.items])
        self.animation_duration_binding.load([self.style_value(i,"animation_duration",500) for i in self.items])
        captions=[i for i in self.items if i.get("auto_caption")]
        load_combo(self.caption_animation,[self.style_value(i,"caption_animation","highlight") for i in captions])
        self.caption_animation.setVisible(bool(captions))
        self.caption_animation_label.setVisible(bool(captions))
        self.active_color_button.setVisible(bool(captions))
        self.update_colors()
        self.loading = False

    def update_text(self):
        targets=self.targets()
        if self.loading or len(targets)!=1:
            return
        item=targets[0]
        text=self.content.toPlainText()
        if item.get("text")==text:
            return
        before_edit(self,"content",targets)
        item["text"]=text
        item["name"]=text
        if item.get("auto_caption"):
            item["words"]=[{"text":text,"start":0,"end":item["duration"]}]
        self.changed.emit()

    def set_check(self,key,state):
        if self.loading:
            return
        value=check_value(state)
        if value is not None:
            self.set_style(key,value)
            load_check(self.checks[key],[value])

    def set_style(self, key, value):
        if self.loading:
            return
        targets=self.targets()
        if key in ("caption_animation","active_color"):
            targets=[i for i in targets if i.get("auto_caption")]
        if not targets or all(i.get("style",{}).get(key)==value for i in targets):
            return
        before_edit(self,key,targets)
        for item in targets:
            item.setdefault("style",{})[key]=value
        if key in ("color","stroke_color","active_color"):
            self.update_colors()
        if key=="font":
            self.font.setToolTip("")
        self.changed.emit()

    def pick_color(self, key):
        targets=self.targets()
        if key=="active_color":
            targets=[i for i in targets if i.get("auto_caption")]
        if not targets:
            return
        color = QColorDialog.getColor(QColor(self.style_value(targets[0],key,"#FFFFFF")),self)
        if color.isValid():
            self.set_style(key,color.name())

    def update_colors(self):
        targets=self.targets()
        if not targets:
            return
        for key,button,label,default in (
            ("color",self.color_button,"Text Color","#FFFFFF"),
            ("stroke_color",self.stroke_button,"Stroke Color","#000000"),
            ("active_color",self.active_color_button,"Highlight Color","#FFE135")):
            items=[i for i in targets if i.get("auto_caption")] if key=="active_color" else targets
            if not items:
                continue
            values=[self.style_value(i,key,default) for i in items]
            button.setText(label+(" (Mixed)" if mixed(values) else ""))
            button.setStyleSheet("border: 2px solid #888888;" if mixed(values) else f"border: 2px solid {values[0]};")
