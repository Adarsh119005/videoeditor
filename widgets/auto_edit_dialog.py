"""Auto Edit workspace. Creates an ordinary, fully editable project."""
from pathlib import Path
from copy import deepcopy
import tempfile,shutil
from PySide6.QtCore import Qt,QThread,Signal
from PySide6.QtWidgets import (QDialog,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QPushButton,
    QLineEdit,QComboBox,QSpinBox,QCheckBox,QListWidget,QAbstractItemView,QFileDialog,
    QScrollArea,QProgressBar,QMessageBox,QFrame)
from engine.auto_edit import generate,Cancelled,MOODS

STYLE="""
QDialog {background:#141616;color:#f2f2f2;}
QLabel {color:#e2e2e2;}
QFrame#autoCard {background:#202222;border:1px solid #343737;border-radius:8px;}
QListWidget,QComboBox,QSpinBox,QLineEdit {background:#292b2b;color:#f2f2f2;border:1px solid #3d4242;border-radius:5px;padding:6px;}
QListWidget::item {padding:5px;}
QListWidget::item:selected {background:#665522;color:white;}
QPushButton {background:#2c3030;color:#eee;border:1px solid #464b4b;border-radius:5px;padding:7px 12px;}
QPushButton:hover {background:#424542;}
QPushButton:disabled {color:#777;}
QPushButton#autoPrimary {background:#EBC451;border:0;color:#171717;font-weight:bold;padding:11px 16px;}
QPushButton#autoPrimary:disabled {background:#464646;color:#999;}
QProgressBar {background:#2d3030;color:#fff;border:0;border-radius:5px;text-align:center;height:15px;}
QProgressBar::chunk {background:#EBC451;border-radius:5px;}
QScrollArea {border:0;background:transparent;}
"""

class AutoEditWorker(QThread):
    progress=Signal(str,int)
    def __init__(self,settings,folder,parent=None):
        super().__init__(parent);self.settings=settings;self.folder=folder
        self.result=None;self.error=None;self.cancelled=False
    def run(self):
        try:self.result=generate(self.settings,self.folder,self.progress.emit,self.isInterruptionRequested)
        except Cancelled:self.cancelled=True
        except Exception as e:self.error=str(e)
    def cancel(self):self.requestInterruption()


def commit_project(manager,payload,folder,name):
    """Save generated assets inside the new project. Original uploads are
    referenced, not moved/copied. Clean up only a newly created project on error."""
    project=manager.create_project(name)
    new_dir=Path(manager.project_path(project["id"]))
    dest=new_dir/"cache"/"auto_edit";root=Path(folder).resolve()
    copied={}
    def remap(value):
        if isinstance(value,dict):return {k:remap(v) for k,v in value.items()}
        if isinstance(value,list):return [remap(v) for v in value]
        if isinstance(value,str):
            try:p=Path(value)
            except (OSError,ValueError):return value
            if p.is_absolute() and p.is_relative_to(root):
                if not p.is_file():raise FileNotFoundError("Generated Auto Edit asset is missing: "+p.name)
                if value not in copied:
                    dest.mkdir(parents=True,exist_ok=True)
                    target=dest/p.name
                    shutil.copy2(p,target)
                    copied[value]=str(target.resolve())
                return copied[value]
        return value
    try:
        project.update(remap(deepcopy(payload)))
        manager.save_project(project)
        return project
    except Exception:
        shutil.rmtree(new_dir,ignore_errors=True)
        raise


class AutoEditDialog(QDialog):
    def __init__(self,manager,parent=None):
        super().__init__(parent);self.manager=manager
        self.setWindowTitle("AI / Auto Edit");self.resize(750,690);self.setMinimumSize(580,470)
        self.setStyleSheet(STYLE)
        self.worker=None;self.workdir=None;self.project=None;self.paths=[];self.song_path="";self.bg_image="";self.cancel_requested=False
        self._default_title=MOODS["fight"]["title"]
        root=QVBoxLayout(self);root.setContentsMargins(18,15,18,14);root.setSpacing(10)
        title=QLabel("AI / Auto Edit");title.setStyleSheet("font-size:22px;font-weight:700;")
        root.addWidget(title)
        small=QLabel("Choose clips, music and a mood. Generate a timeline you can preview, modify and export.")
        small.setWordWrap(True);small.setStyleSheet("color:#a7aaab;");root.addWidget(small)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content=QWidget();body=QVBoxLayout(content);body.setContentsMargins(0,0,6,0);body.setSpacing(11)
        scroll.setWidget(content);root.addWidget(scroll,1);self.controls=content
        media_card=QFrame();media_card.setObjectName("autoCard");m=QVBoxLayout(media_card)
        label=QLabel("Source clips");label.setStyleSheet("font-weight:bold;");m.addWidget(label)
        self.clips=QListWidget();self.clips.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);self.clips.setMinimumHeight(92);self.clips.setMaximumHeight(135);m.addWidget(self.clips)
        buttons=QHBoxLayout()
        add=QPushButton("+ Add videos");add.clicked.connect(self.add_clips);buttons.addWidget(add)
        remove=QPushButton("Remove selected");remove.clicked.connect(self.remove_clips);buttons.addWidget(remove)
        buttons.addStretch();m.addLayout(buttons)
        songrow=QHBoxLayout();self.song=QLineEdit();self.song.setReadOnly(True);self.song.setPlaceholderText("Optional song or audio file")
        songrow.addWidget(self.song,1)
        browse=QPushButton("Choose song");browse.clicked.connect(self.choose_song);songrow.addWidget(browse)
        clear=QPushButton("Clear");clear.clicked.connect(self.clear_song);songrow.addWidget(clear);m.addLayout(songrow)
        body.addWidget(media_card)
        card=QFrame();card.setObjectName("autoCard");v=QFormLayout(card);v.setContentsMargins(12,10,12,10);v.setSpacing(8)
        self.name=QLineEdit("Auto Edit");v.addRow("Project name",self.name)
        self.mood=self.combo([("Fight / Action","fight"),("Comedy / Reaction","comedy"),("Sad / Emotional","sad")]);v.addRow("Edit type",self.mood)
        self.seconds=QSpinBox();self.seconds.setRange(3,60);self.seconds.setValue(25);self.seconds.setSuffix(" s");v.addRow("Target duration",self.seconds)
        self.beat_density=self.combo([("Auto • mood-based","mood"),("Every detected beat","every"),("Every 2 beats","two")]);v.addRow("Beat cuts",self.beat_density)
        self.ratio=self.combo([("9:16 • Shorts / Reels","9:16"),("16:9 • Landscape","16:9"),("1:1 • Square","1:1"),("4:5 • Portrait","4:5")]);v.addRow("Aspect ratio",self.ratio)
        self.fill=self.combo([("Fill / center crop",True),("Fit / show full frame",False)]);v.addRow("Framing",self.fill)
        self.intensity=self.combo([("Pro • zoom + motion + grade","pro"),("Fast • cuts + static grade","clean")]);v.addRow("Effects",self.intensity)
        self.keep_order=QCheckBox("Keep source order (recommended for dialogue)");self.keep_order.setChecked(True);v.addRow(self.keep_order)
        self.flash=QCheckBox("Add restrained impact light accents");self.flash.setChecked(False);v.addRow(self.flash)
        self.flash.setToolTip("At most three spaced, low-opacity two-frame light accents. Disable for flash-sensitive viewers.")
        self.song_start=QSpinBox();self.song_start.setRange(0,3600);self.song_start.setSuffix(" s");v.addRow("Song start",self.song_start)
        self.song_volume=QSpinBox();self.song_volume.setRange(0,200);self.song_volume.setValue(100);self.song_volume.setSuffix("%");v.addRow("Song volume",self.song_volume)
        self.source_volume=QSpinBox();self.source_volume.setRange(0,200);self.source_volume.setValue(100);self.source_volume.setSuffix("%");v.addRow("Original clip audio",self.source_volume)
        body.addWidget(card)
        title_card=QFrame();title_card.setObjectName("autoCard");tc=QFormLayout(title_card);tc.setContentsMargins(12,10,12,10);tc.setSpacing(8)
        self.title=QLineEdit(self._default_title);self.title.setMaxLength(160);self.title.setPlaceholderText("Type title; separate phrases with |");tc.addRow("Title / beat words",self.title)
        self.title_mode=self.combo([("Kinetic titles (no AI model)","kinetic"),("AI text behind character • freeze","freeze"),("AI text behind character • moving","motion"),("No titles","none")]);tc.addRow("Title style",self.title_mode)
        self.model=self.combo([("Fast • U2NetP (low RAM)","u2netp"),("Anime • ISNet Anime","isnet-anime"),("General • ISNet","isnet-general-use")]);tc.addRow("AI model",self.model)
        self.backdrop=self.combo([("Keep original scene","original"),("Darken the scene","dark"),("Remove background • solid dark","solid"),("Replace with your image","image")]);tc.addRow("AI backdrop",self.backdrop)
        bgrow=QHBoxLayout();self.bg_path=QLineEdit();self.bg_path.setReadOnly(True);self.bg_path.setPlaceholderText("Choose a background image");bgrow.addWidget(self.bg_path,1)
        self.bg_browse=QPushButton("Browse");self.bg_browse.clicked.connect(self.choose_background);bgrow.addWidget(self.bg_browse);tc.addRow("Background image",bgrow)
        self.ai_note=QLabel("");self.ai_note.setWordWrap(True);self.ai_note.setStyleSheet("color:#aeb0af;font-size:11px;");tc.addRow(self.ai_note)
        body.addWidget(title_card);body.addStretch()
        self.status=QLabel("Add at least one source video to begin.");self.status.setWordWrap(True);root.addWidget(self.status)
        self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.hide();root.addWidget(self.progress)
        footer=QHBoxLayout();footer.addStretch()
        self.cancel=QPushButton("Close");self.cancel.clicked.connect(self.close_or_cancel);footer.addWidget(self.cancel)
        self.start=QPushButton("Generate editable project");self.start.setObjectName("autoPrimary");self.start.clicked.connect(self.start_job);footer.addWidget(self.start);root.addLayout(footer)
        self.mood.currentIndexChanged.connect(self.mood_changed);self.title_mode.currentIndexChanged.connect(self.update_state)
        self.intensity.currentIndexChanged.connect(self.update_state);self.backdrop.currentIndexChanged.connect(self.update_state);self.update_state()
    @staticmethod
    def combo(pairs):
        widget=QComboBox()
        for label,data in pairs:widget.addItem(label,data)
        return widget
    def add_clips(self):
        paths,_=QFileDialog.getOpenFileNames(self,"Choose source videos","","Videos (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mpeg *.mpg *.ts *.mts *.3gp);;All files (*)")
        for p in paths:
            p=str(Path(p).resolve())
            if p not in self.paths and len(self.paths)<24:
                self.paths.append(p);self.clips.addItem(Path(p).name)
                self.clips.item(self.clips.count()-1).setToolTip(p)
        self.update_state()
    def remove_clips(self):
        rows=sorted({self.clips.row(i) for i in self.clips.selectedItems()},reverse=True)
        for i in rows:self.paths.pop(i);self.clips.takeItem(i)
        self.update_state()
    def choose_song(self):
        path,_=QFileDialog.getOpenFileName(self,"Choose music","","Audio and video (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma *.mp4 *.mkv *.mov *.webm);;All files (*)")
        if path:
            self.song_path=str(Path(path).resolve());self.song.setText(Path(path).name);self.song.setToolTip(self.song_path)
            self.source_volume.setValue(self.default_source_volume())
            self.update_state()
    def choose_background(self):
        path,_=QFileDialog.getOpenFileName(self,"Choose background image","","Images (*.png *.jpg *.jpeg *.webp *.bmp);;All files (*)")
        if path:
            self.bg_image=str(Path(path).resolve())
            self.bg_path.setText(Path(path).name);self.bg_path.setToolTip(self.bg_image)
    def clear_song(self):
        self.song_path="";self.song.clear();self.source_volume.setValue(100);self.update_state()
    def default_source_volume(self):
        return {"fight":15,"comedy":80,"sad":35}[self.mood.currentData()] if self.song_path else 100
    def mood_changed(self,*_):
        m=self.mood.currentData()
        if self.title.text()==self._default_title:self.title.setText(MOODS[m]["title"])
        self._default_title=MOODS[m]["title"]
        self.keep_order.setChecked(m!="fight")
        self.source_volume.setValue(self.default_source_volume());self.update_state()
    def update_state(self,*_):
        idle=self.worker is None
        ai=self.title_mode.currentData() in ("freeze","motion")
        self.model.setEnabled(ai);self.backdrop.setEnabled(ai)
        custom_bg=ai and self.backdrop.currentData()=="image";self.bg_path.setEnabled(custom_bg);self.bg_browse.setEnabled(custom_bg)
        self.title.setEnabled(self.title_mode.currentData()!="none")
        self.song_start.setEnabled(bool(self.song_path));self.song_volume.setEnabled(bool(self.song_path));self.beat_density.setEnabled(bool(self.song_path))
        self.flash.setEnabled(self.mood.currentData()=="fight" and self.intensity.currentData()=="pro")
        self.start.setEnabled(idle and bool(self.paths))
        if ai:
            self.ai_note.setText("First use may download a rembg model. Freeze uses editable PNG layers; moving uses a short 540p/15fps rendered reveal and may be slow on 4 GB RAM. If AI fails, a normal title is used and reported.")
        else:self.ai_note.setText("Enter your own text. Separate phrases with | to place titles on edit beats.")
        if idle:self.status.setText(f"{len(self.paths)} video clip(s) • "+("music selected" if self.song_path else "no song • visual pacing"))
    def settings(self):
        return dict(clips=list(self.paths),song=self.song_path,mood=self.mood.currentData(),
                    duration=self.seconds.value()*1000,ratio=self.ratio.currentData(),fill=self.fill.currentData(),beat_density=self.beat_density.currentData(),
                    intensity=self.intensity.currentData(),keep_order=self.keep_order.isChecked(),
                    flash=self.flash.isEnabled() and self.flash.isChecked(),song_start=self.song_start.value()*1000,
                    song_volume=self.song_volume.value(),source_volume=self.source_volume.value(),
                    title=self.title.text(),title_mode=self.title_mode.currentData(),model=self.model.currentData(),
                    backdrop=self.backdrop.currentData(),bg_image=self.bg_image)
    def start_job(self):
        if self.worker is not None or not self.paths:return
        self.cancel_requested=False
        self._name=self.name.text().strip() or "Auto Edit"
        try:self.workdir=tempfile.TemporaryDirectory(prefix="videoeditor-autoedit-")
        except OSError as exc:QMessageBox.warning(self,"Auto Edit",str(exc));return
        self.worker=AutoEditWorker(self.settings(),self.workdir.name,self)
        self.worker.progress.connect(self.on_progress);self.worker.finished.connect(self.on_finished)
        self.controls.setEnabled(False);self.start.setEnabled(False);self.cancel.setText("Cancel")
        self.progress.setValue(0);self.progress.show();self.status.setText("Analyzing source clips…")
        self.worker.start()
    def on_progress(self,label,value):
        if self.worker is not None and not self.worker.isInterruptionRequested():
            self.status.setText(label);self.progress.setValue(max(0,min(100,value)))
    def on_finished(self):
        worker=self.worker
        if worker is None:return
        self.worker=None
        try:
            if self.cancel_requested or worker.cancelled or worker.isInterruptionRequested():
                self.status.setText("Cancelled. No project was created.")
            elif worker.error or worker.result is None:
                QMessageBox.warning(self,"Auto Edit failed",worker.error or "No edit was produced.")
            else:
                self.project=commit_project(self.manager,worker.result,self.workdir.name,self._name)
                meta=self.project["auto_edit"]
                tempo=f" • {meta['bpm']:.1f} BPM" if meta.get("bpm") else ""
                note=f"Created {len(self.project['clips'])} clips • {self.project['duration']:.1f} seconds"+tempo
                if meta["warnings"]:note+="\n\n"+"\n".join(meta["warnings"])
                QMessageBox.information(self,"Auto Edit ready",note+"\n\nYour editable timeline will open now.")
                self.accept()
        except Exception as exc:
            QMessageBox.warning(self,"Could not save project",str(exc))
        finally:
            worker.deleteLater()
            if self.workdir:self.workdir.cleanup();self.workdir=None
            self.controls.setEnabled(True);self.cancel.setEnabled(True);self.cancel.setText("Close");self.progress.hide()
            self.update_state()
    def close_or_cancel(self):
        if self.worker is not None:
            self.cancel_requested=True;self.worker.cancel();self.cancel.setEnabled(False);self.status.setText("Cancelling…")
        else:self.reject()
    def reject(self):
        if self.worker is not None:self.close_or_cancel()
        else:super().reject()
    def closeEvent(self,event):
        if self.worker is not None:self.close_or_cancel();event.ignore()
        else:super().closeEvent(event)
