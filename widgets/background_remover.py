"""Inspector panel, brush editor, and single background-processing job controller."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
from time import monotonic
import numpy as np

from PySide6.QtCore import QObject, Signal, Qt, QPointF, QRectF, QProcess, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QProgressBar,
    QDialog, QSlider, QComboBox, QCheckBox, QColorDialog, QFileDialog, QMessageBox
)

from core.background import is_image, is_supported, source_range, result_state


MODELS = [
    ("ISNet Anime • recommended", "isnet-anime"),
    ("General (U2Net)", "u2net"),
    ("People", "u2net_human_seg"),
    ("Fast / lightweight", "u2netp"),
    ("Detailed (ISNet)", "isnet-general-use"),
]
QUALITY_MODES = [
    ("Anime Accurate • recommended", "accurate"),
    ("Fast • motion tracking", "turbo"),
    ("Balanced", "clean"),
    ("Full subjects • extra AI views (slowest)", "recover"),
    ("Soft matte", "soft"),
]


def format_time(seconds):
    seconds=max(0,int(seconds))
    hours,remainder=divmod(seconds,3600)
    minutes,seconds=divmod(remainder,60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def rgba_array(image):
    image=image.convertToFormat(QImage.Format.Format_RGBA8888)
    ptr=image.bits()
    if hasattr(ptr,"setsize"):
        ptr.setsize(image.bytesPerLine()*image.height())
    return np.frombuffer(ptr,np.uint8).reshape(image.height(),image.bytesPerLine())[:,:image.width()*4].reshape(image.height(),image.width(),4).copy()


class BrushCanvas(QWidget):
    changed=Signal()
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.image = QImage(str(path))
        if self.image.isNull():
            raise ValueError("Could not load the brush preview.")
        self.mask = QImage(self.image.size(), QImage.Format.Format_RGBA8888)
        self.mask.fill(Qt.GlobalColor.transparent)
        self.mode = "remove"
        self.brush = 35
        self.last = None
        self.strokes = 0
        self.history = []
        self.seed = None
        self.approved = None
        self.keep_base = True
        self.view = "marks"
        self._source = rgba_array(self.image)
        self._result = None
        self._overlay = None
        self.dragging = False
        self.setMinimumSize(380, 260)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def target(self):
        w, h = self.width(), self.height()
        scale = min(w/self.image.width(), h/self.image.height())
        iw, ih = self.image.width()*scale, self.image.height()*scale
        return QRectF((w-iw)/2, (h-ih)/2, iw, ih)

    def point(self, p):
        r = self.target()
        if not r.contains(p):
            return None
        return QPointF((p.x()-r.x())/r.width()*self.image.width(),
                       (p.y()-r.y())/r.height()*self.image.height())

    def invalidate(self):
        self.approved=None
        self._result=None
        # Rebuilding the tint on every mouse move makes the brush lag.
        if not self.dragging:
            self._overlay=None
        self.changed.emit()
        self.update()

    def set_seed(self,path):
        image=QImage(str(path)) if path else None
        if image is not None and image.isNull():
            raise ValueError("Could not load selection mask.")
        self.seed=image
        self.invalidate()

    def set_approved(self,path):
        image=QImage(str(path))
        if image.isNull():
            raise ValueError("Could not load refined selection.")
        self.approved=image
        self._result=None
        self._overlay=None
        self.update()

    def alpha(self,image):
        return rgba_array(image.scaled(self.image.size(),Qt.AspectRatioMode.IgnoreAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))[...,0]

    def result_image(self):
        if self._result is not None:
            return self._result
        if self.approved is not None:
            alpha=self.alpha(self.approved)
        else:
            strokes=rgba_array(self.mask)
            red=strokes[...,0]>strokes[...,1]
            green=strokes[...,1]>strokes[...,0]
            strength=strokes[...,3].astype(np.float32)/255
            alpha=(self.alpha(self.seed).astype(np.float32) if self.seed is not None else
                   np.full(self._source.shape[:2],255 if self.keep_base else 0,np.float32))
            alpha[red]*=1-strength[red]
            alpha[green]+=(255-alpha[green])*strength[green]
            alpha=np.clip(np.rint(alpha),0,255).astype(np.uint8)
        output=self._source.copy()
        output[...,3]=(output[...,3].astype(np.uint16)*alpha.astype(np.uint16)//255).astype(np.uint8)
        h,w=alpha.shape
        self._result=QImage(output.data,w,h,w*4,QImage.Format.Format_RGBA8888).copy()
        return self._result

    def selection_overlay(self):
        # Tint excluded areas while leaving original pixels visible, so the
        # user can paint a missing leg/object without guessing its outline.
        if self._overlay is None:
            alpha=rgba_array(self.result_image())[...,3]
            h,w=alpha.shape
            pixels=np.empty((h,w,4),np.uint8)
            pixels[...,:3]=(180,55,120)
            pixels[...,3]=((255-alpha.astype(np.uint16))*105//255).astype(np.uint8)
            self._overlay=QImage(pixels.data,w,h,w*4,QImage.Format.Format_RGBA8888).copy()
        return self._overlay

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#141414"))
        r = self.target()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.view=="result":
            painter.save()
            painter.setClipRect(r)
            step=16
            for y in range(int(r.top()),int(r.bottom())+1,step):
                for x in range(int(r.left()),int(r.right())+1,step):
                    painter.fillRect(x,y,step,step,QColor("#535353" if ((x-int(r.left()))//step+(y-int(r.top()))//step)%2 else "#333333"))
            painter.drawImage(r,self.result_image())
            painter.restore()
        else:
            painter.drawImage(r, self.image)
            if self.view=="marks":
                if self.seed is not None:
                    painter.drawImage(r,self.selection_overlay())
                painter.setOpacity(.48)
                painter.drawImage(r, self.mask)
        painter.end()

    def draw(self, start, end):
        painter = QPainter(self.mask)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        color = QColor("#ff2222" if self.mode == "remove" else "#22ff22")
        width = self.brush * self.image.width()/max(1, self.target().width())
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if start == end:
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(start,width/2,width/2)
        else:
            painter.drawLine(start,end)
        painter.end()
        self.invalidate()

    def mousePressEvent(self,event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = self.point(event.position() if hasattr(event,"position") else event.localPos())
        if point is not None:
            self.history.append((self.mask.copy(), self.strokes))
            self.history = self.history[-6:]
            self.strokes += 1
            self.dragging = True
            self.last = point
            self.draw(point, point)

    def mouseMoveEvent(self,event):
        if not self.dragging:
            return
        point = self.point(event.position() if hasattr(event,"position") else event.localPos())
        if point is not None:
            self.draw(self.last if self.last is not None else point,point)
            self.last = point
        else:
            self.last=None

    def mouseReleaseEvent(self,event):
        self.last = None
        if self.dragging:
            self.dragging = False
            self._overlay = None
            self.update()

    def undo(self):
        if self.history:
            self.mask,self.strokes=self.history.pop()
            self.invalidate()

    def clear(self):
        self.history.append((self.mask.copy(), self.strokes))
        self.history=self.history[-6:]
        self.mask.fill(Qt.GlobalColor.transparent)
        self.strokes=0
        self.invalidate()


class BrushDialog(QDialog):
    def __init__(self,path,video,parent=None,worker_python=None,job_folder=None,
                 model="isnet-anime",sensitivity=60,feather=1,seed_path=None,
                 mask_quality="accurate",auto_review=False):
        super().__init__(parent)
        self.setWindowTitle("Review Auto Remove" if auto_review else "Custom BG Remove")
        self.resize(820,650)
        self.path=str(path)
        self.folder=Path(job_folder or Path(path).parent)
        self.worker_python=worker_python or sys.executable
        self.model,self.sensitivity,self.feather=model,sensitivity,feather
        self.mask_quality=mask_quality
        self.auto_review=auto_review
        self.review_dirty=bool(auto_review)
        self.review_controls=()
        self.seed_path=seed_path
        self.approved_path=None
        self.pending_action=None
        self.apply_after=False
        self.proc=QProcess(self)
        self.proc.finished.connect(self.preview_finished)
        self.proc.errorOccurred.connect(self.preview_error)
        self.proc.readyReadStandardOutput.connect(self.preview_progress)
        self.proc.readyReadStandardError.connect(self.preview_errors)
        self.buffer=self.err=""
        layout=QVBoxLayout(self)
        note=QLabel("Red removes background. Green restores missing legs, clothes or objects. Review the cutout before applying." if auto_review else "Red removes background. Green restores the subject. Check the actual cutout before applying.")
        note.setWordWrap(True);layout.addWidget(note)
        if auto_review:
            settings=QHBoxLayout()
            self.review_model=QComboBox()
            for label,value in MODELS:
                self.review_model.addItem(label,value)
            self.review_model.setCurrentIndex(max(0,self.review_model.findData(model)))
            self.review_quality=QComboBox()
            for label,value in QUALITY_MODES:
                self.review_quality.addItem(label,value)
            self.review_quality.setCurrentIndex(max(0,self.review_quality.findData(mask_quality)))
            self.review_sensitivity=QSlider(Qt.Orientation.Horizontal)
            self.review_sensitivity.setRange(20,85)
            self.review_sensitivity.setValue(int(sensitivity))
            self.review_sensitivity.setToolTip("Higher keeps more foreground. Lower removes more background.")
            self.review_value=QLabel(str(int(sensitivity)))
            for widget in (self.review_model,self.review_quality,QLabel("Sensitivity"),self.review_sensitivity,self.review_value):
                settings.addWidget(widget)
            layout.addLayout(settings)
            self.review_controls=(self.review_model,self.review_quality,self.review_sensitivity)
        self.canvas=BrushCanvas(path,self)
        layout.addWidget(self.canvas,1)
        row=QHBoxLayout()
        self.remove=QPushButton("Remove brush")
        self.keep=QPushButton("Keep brush")
        for b in (self.remove,self.keep):
            b.setCheckable(True);row.addWidget(b)
        self.remove.clicked.connect(lambda:self.mode("remove"))
        self.keep.clicked.connect(lambda:self.mode("keep"))
        self.undo=QPushButton("Undo stroke");self.undo.clicked.connect(self.canvas.undo)
        self.clear=QPushButton("Clear strokes");self.clear.clicked.connect(self.canvas.clear)
        row.addWidget(self.undo);row.addWidget(self.clear);layout.addLayout(row)
        row=QHBoxLayout();row.addWidget(QLabel("Brush size"))
        brush=QSlider(Qt.Orientation.Horizontal);brush.setRange(4,120);brush.setValue(35)
        brush.valueChanged.connect(lambda n:setattr(self.canvas,"brush",n))
        row.addWidget(brush)
        self.base=QComboBox()
        self.base.addItem("Erase from original",True)
        self.base.addItem("Keep painted subject only",False)
        self.base.currentIndexChanged.connect(self.base_changed)
        row.addWidget(self.base);layout.addLayout(row)
        self.smart=QCheckBox("Smart refine"+(" and track moving subject" if video else ""))
        self.smart.setChecked(video and not auto_review)
        self.smart.toggled.connect(self.canvas.invalidate)
        self.smart.setToolTip("Use automatic boundary refinement. Turn off to erase/restore exactly what you paint.")
        self.smart.setVisible(not auto_review)
        layout.addWidget(self.smart)
        row=QHBoxLayout()
        self.ai=QPushButton("Retry AI" if auto_review else "AI Select Subject");self.ai.clicked.connect(lambda:self.launch_preview("ai_preview"))
        self.no_seed=QPushButton("Clear AI selection");self.no_seed.clicked.connect(self.clear_seed)
        self.no_seed.setVisible(not auto_review)
        self.base.setVisible(not auto_review)
        self.preview=QPushButton("Preview Cutout");self.preview.clicked.connect(self.preview_cutout)
        self.view=QComboBox()
        for label,value in (("Edit selection","marks"),("Cutout","result"),("Original","original")):
            self.view.addItem(label,value)
        self.view.currentIndexChanged.connect(self.view_changed)
        for b in (self.ai,self.no_seed,self.preview,self.view): row.addWidget(b)
        layout.addLayout(row)
        self.status=QLabel("Draw directly, or start with AI Select Subject and correct it using the brushes.")
        self.status.setWordWrap(True);layout.addWidget(self.status)
        self.preview_bar=QProgressBar()
        self.preview_bar.hide()
        layout.addWidget(self.preview_bar)
        self.preview_elapsed=QLabel()
        self.preview_elapsed.hide()
        layout.addWidget(self.preview_elapsed)
        self.preview_started=None
        self.preview_timer=QTimer(self)
        self.preview_timer.setInterval(1000)
        self.preview_timer.timeout.connect(self.refresh_preview_time)
        self.finished.connect(lambda *_:self.preview_timer.stop())
        row=QHBoxLayout();self.cancel=QPushButton("Cancel");self.cancel.clicked.connect(self.reject)
        self.apply=QPushButton("Process clip" if auto_review and video else "Apply");self.apply.clicked.connect(self.confirm)
        row.addWidget(self.cancel);row.addWidget(self.apply);layout.addLayout(row)
        self.controls=(self.canvas,self.remove,self.keep,self.undo,self.clear,brush,self.base,self.smart,
                       self.ai,self.no_seed,self.preview,self.view,self.apply)+self.review_controls
        self.canvas.changed.connect(self.edited)
        self.mode("remove")
        self.no_seed.setEnabled(bool(seed_path))
        if seed_path:
            self.canvas.set_seed(seed_path)
            self.status.setText("Previous cutout loaded. Use brushes to correct it.")
            self.view.setCurrentIndex(1)
        if auto_review:
            self.review_model.currentIndexChanged.connect(self.review_changed)
            self.review_quality.currentIndexChanged.connect(self.review_changed)
            self.review_sensitivity.valueChanged.connect(self.review_changed)
            self.apply.setEnabled(False)
            self.status.setText("Preparing a first-frame AI cutout. Correct missing parts before processing the full clip.")
            QTimer.singleShot(0,lambda:self.launch_preview("ai_preview"))

    def review_changed(self,*_):
        self.review_value.setText(str(self.review_sensitivity.value()))
        self.review_dirty=True
        self.apply.setEnabled(False)
        self.status.setText("Settings changed. Click Retry AI to preview the new cutout.")

    def view_changed(self,*_):
        self.canvas.view=self.view.currentData()
        self.canvas.update()

    def base_changed(self,*_):
        self.canvas.keep_base=self.base.currentData()
        self.canvas.invalidate()

    def edited(self):
        self.approved_path=None
        if not self.pending_action and not (self.auto_review and self.review_dirty):
            self.status.setText("Selection changed. Preview the refined cutout before applying." if self.smart.isChecked()
                                else "Exact brush selection updated.")

    def mode(self,mode):
        self.canvas.mode=mode
        self.remove.setChecked(mode=="remove")
        self.keep.setChecked(mode=="keep")
        self.remove.setStyleSheet("color:#ff6666;font-weight:bold" if mode=="remove" else "")
        self.keep.setStyleSheet("color:#69e585;font-weight:bold" if mode=="keep" else "")
        if self.view.currentData()=="original" or (self.auto_review and self.view.currentData()=="result"):
            self.view.setCurrentIndex(0)

    def clear_seed(self):
        self.seed_path=None
        self.canvas.set_seed(None)
        self.no_seed.setEnabled(False)

    def have_selection(self):
        if self.auto_review and (not self.seed_path or self.review_dirty):
            self.status.setText("Wait for the AI cutout or retry AI. Cancel to choose a different model.")
            return False
        if self.canvas.strokes or self.seed_path:
            return True
        self.status.setText("Draw at least one brush stroke or select the subject using AI.")
        return False

    def preview_cutout(self):
        if not self.have_selection():
            return
        if self.smart.isChecked():
            if self.approved_path:
                self.view.setCurrentIndex(1)
            else:
                self.launch_preview("mask_preview")
        else:
            self.view.setCurrentIndex(1)
            self.status.setText("Exact cutout preview. Apply when satisfied.")

    def refresh_preview_time(self):
        if self.preview_started is not None:
            self.preview_elapsed.setText("Elapsed: "+format_time(monotonic()-self.preview_started))

    def busy(self,value):
        if value:
            self.preview_started=monotonic()
            self.preview_bar.setRange(0,0)
            self.preview_bar.show()
            self.preview_elapsed.show()
            self.refresh_preview_time()
            self.preview_timer.start()
        else:
            self.preview_timer.stop()
            self.refresh_preview_time()
            self.preview_bar.hide()
        for widget in self.controls:
            widget.setEnabled(not value)
        if not value:
            self.no_seed.setEnabled(bool(self.seed_path))
            if self.auto_review:
                self.apply.setEnabled(bool(self.seed_path) and not self.review_dirty)

    def launch_preview(self,action):
        if self.pending_action:
            return
        if action=="mask_preview" and not self.have_selection():
            return
        try:
            if self.auto_review and action=="ai_preview":
                self.model=self.review_model.currentData()
                self.mask_quality=self.review_quality.currentData()
                self.sensitivity=self.review_sensitivity.value()
                self.review_dirty=True
            mask=self.folder/"brush-preview.png"
            if not self.canvas.mask.save(str(mask)):
                raise RuntimeError("Could not save brush marks.")
            output=self.folder/("ai-selection-"+uuid4().hex+".png" if action=="ai_preview" else "refined-selection.png")
            self.pending_output=str(output)
            job=dict(action=action,source=self.path,output=str(output),model=self.model,
                     sensitivity=self.sensitivity,feather=self.feather,mask_quality=self.mask_quality,mask=str(mask),
                     seed=self.seed_path,keep_base=self.base.currentData(),smart=self.smart.isChecked())
            path=self.folder/"brush-job.json"
            path.write_text(json.dumps(job,ensure_ascii=False),encoding="utf-8")
            worker=Path(__file__).resolve().parents[1]/"engine"/"background_worker.py"
            self.pending_action=action
            self.buffer=self.err=""
            self.busy(True)
            self.status.setText("Preparing selection…")
            self.proc.start(self.worker_python,[str(worker),str(path)])
        except Exception as error:
            self.pending_action=None
            self.busy(False)
            self.status.setText(str(error))

    def preview_progress(self):
        self.buffer+=bytes(self.proc.readAllStandardOutput()).decode(errors="replace")
        while "\n" in self.buffer:
            line,self.buffer=self.buffer.split("\n",1)
            if line.startswith("BG "):
                try:
                    data=json.loads(line[3:])
                    self.status.setText(data["message"])
                    if data.get("stage") in ("loading","inference"):
                        self.preview_bar.setRange(0,0)
                    else:
                        self.preview_bar.setRange(0,100)
                        self.preview_bar.setValue(int(data["progress"]))
                except (KeyError,ValueError,TypeError): pass

    def preview_errors(self):
        self.err=(self.err+bytes(self.proc.readAllStandardError()).decode(errors="replace"))[-4000:]

    def preview_error(self,error):
        if error==QProcess.ProcessError.FailedToStart:
            self.pending_action=None
            self.busy(False)
            self.status.setText("Could not start selection worker: "+self.proc.errorString())

    def preview_finished(self,code,status):
        action=self.pending_action
        if not action:
            return
        self.preview_progress();self.preview_errors()
        self.pending_action=None
        try:
            if code!=0 or status!=QProcess.ExitStatus.NormalExit:
                raise RuntimeError(self.err.strip().splitlines()[-1] if self.err.strip() else "Selection failed.")
            if action=="ai_preview":
                self.seed_path=self.pending_output
                self.review_dirty=False
                self.canvas.set_seed(self.seed_path)
                self.status.setText("Review the cutout: green restores missing parts; red removes background. Process clip when satisfied." if self.auto_review else "AI cutout ready. Correct using Remove/Keep brushes. Preview again if Smart is enabled.")
            else:
                self.approved_path=self.pending_output
                self.canvas.set_approved(self.approved_path)
                self.status.setText("Refined cutout ready. Apply if satisfied, or correct the brush marks.")
            self.view.setCurrentIndex(1)
            if self.apply_after and action=="mask_preview":
                QTimer.singleShot(0,self.accept)
        except Exception as error:
            self.status.setText(str(error))
        finally:
            self.apply_after=False
            self.busy(False)

    def confirm(self):
        if self.pending_action or not self.have_selection():
            return
        if self.smart.isChecked() and not self.approved_path:
            self.apply_after=True
            self.preview_cutout()
            return
        self.accept()

    def reject(self):
        self.preview_timer.stop()
        if self.pending_action:
            self.pending_action=None
            self.proc.kill()
            self.proc.waitForFinished(1500)
        super().reject()


class BackgroundController(QObject):
    updated=Signal()

    def __init__(self,editor):
        super().__init__(editor)
        self.editor=editor
        self.proc=QProcess(self)
        self.proc.readyReadStandardOutput.connect(self.read)
        self.proc.readyReadStandardError.connect(self.errors)
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.process_error)
        self.job=None
        self.phase=None
        self.progress=0
        self.message=""
        self.stage="idle"
        self.frames=0
        self.total_frames=0
        self.processing_fps=None
        self.eta_seconds=None
        self.started_at=None
        self.progress_timer=QTimer(self)
        self.progress_timer.setInterval(1000)
        self.progress_timer.timeout.connect(self.updated.emit)
        self.last_id=None
        self.last_message=""
        self.cancelled=False
        self.buffer=""
        self.err=""

    @property
    def busy(self):
        return self.job is not None

    def find(self,uid):
        for item in self.editor.project.get("clips",[]):
            if item["id"]==uid:
                return item,False
        for track in self.editor.project.get("tracks",[]):
            if track.get("type")=="overlay":
                for item in track.get("items",[]):
                    if item["id"]==uid:
                        return item,True
        return None,False

    def executable(self):
        root=Path(__file__).resolve().parents[1]
        local=root/".bg-venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
        return str(local) if local.is_file() else sys.executable

    def reset_progress(self,message):
        self.progress=0
        self.message=message
        self.stage="loading"
        self.frames=self.total_frames=0
        self.processing_fps=self.eta_seconds=None
        self.started_at=monotonic()
        self.progress_timer.start()

    def progress_details(self):
        details=[]
        if self.stage=="frames" and self.total_frames:
            fraction=min(1.,self.frames/self.total_frames)
            details.append(f"{self.frames}/{self.total_frames} frames • {fraction*100:.1f}% processed")
        if self.started_at is not None:
            details.append("Elapsed: "+format_time(monotonic()-self.started_at))
        if self.stage=="frames":
            if self.processing_fps is not None:
                details.append(f"{self.processing_fps:.2f} frames/s")
            if self.eta_seconds is not None:
                details.append("Mask ETA: "+format_time(self.eta_seconds))
            elif self.frames:
                details.append("Calculating time remaining…")
        return "  •  ".join(details)

    def start(self,uid,mode,background="#000000",background_image=None,model="isnet-anime",sensitivity=60,feather=1,mask_quality="accurate",review=False):
        if self.busy:
            return
        item,overlay=self.find(uid)
        if not is_supported(item,overlay):
            return
        source=Path(item["path"])
        if not source.is_file():
            QMessageBox.warning(self.editor,"Background Remover","Source file is missing.")
            return
        ffmpeg, ffprobe=shutil.which("ffmpeg"),shutil.which("ffprobe")
        if (not overlay or not is_image(item)) and (not ffmpeg or not ffprobe):
            QMessageBox.warning(self.editor,"Background Remover","Install FFmpeg and FFprobe and add them to PATH.")
            return
        start,end=source_range(item,overlay)
        if end<=start:
            return
        self.editor.engine.pause()
        folder=Path(self.editor.manager.project_path(self.editor.project["id"]))/"cache"/"background"/uuid4().hex
        try:
            folder.mkdir(parents=True,exist_ok=False)
        except OSError as error:
            QMessageBox.warning(self.editor,"Background Remover",str(error));return
        transparent_video=overlay and not is_image(item)
        self.job=dict(id=uid,source=item["path"],**{"in":start,"out":end},
                      overlay=overlay,image=is_image(item),mode=mode,
                      background=background,background_image=background_image,model=model,sensitivity=sensitivity,feather=feather,
                      mask_quality=mask_quality,review=bool(review),
                      first_mask=str(folder/"first-mask.png"),preview_path=None if overlay and not transparent_video else str(folder/"preview.mp4"),
                      alpha_video=transparent_video,preview_layout="rgb_alpha_sbs" if transparent_video else None,
                      ffmpeg=ffmpeg,ffprobe=ffprobe,folder=str(folder),
                      output=str(folder/("foreground.mkv" if transparent_video else "foreground.png" if overlay else "processed.mp4")),
                      cutout=str(folder/"foreground.png"))
        self.cancelled=False
        self.reset_progress("Preparing…")
        if mode=="custom" or review:
            self.phase="sample"
            self.message="Loading brush preview…"
            sample=dict(self.job,action="sample",output=str(folder/"sample.png"))
            self.launch(sample)
        else:
            self.phase="processing"
            self.launch(self.job)
        self.updated.emit()

    def launch(self,job):
        self.buffer=self.err=""
        path=Path(self.job["folder"])/"job.json"
        try:
            path.write_text(json.dumps(job,ensure_ascii=False),encoding="utf-8")
        except OSError as error:
            self.finish_job("Failed: "+str(error),False)
            return
        worker=Path(__file__).resolve().parents[1]/"engine"/"background_worker.py"
        self.proc.start(self.executable(),[str(worker),str(path)])

    def read(self):
        self.buffer+=bytes(self.proc.readAllStandardOutput()).decode(errors="replace")
        while "\n" in self.buffer:
            line,self.buffer=self.buffer.split("\n",1)
            if line.startswith("BG ") and self.job and not self.cancelled:
                try:
                    record=json.loads(line[3:])
                    self.stage=record.get("stage","done" if int(record["progress"])==100 else self.stage)
                    # Only the full successful job may display 100%. Sampling
                    # and first-frame review are separate, preparatory steps.
                    if self.phase=="processing":
                        limit=99
                        self.progress=max(self.progress,min(limit,int(record["progress"])))
                    self.message=str(record["message"])
                    self.frames=int(record.get("frames",self.frames))
                    self.total_frames=int(record.get("total_frames",self.total_frames))
                    self.processing_fps=record.get("processing_fps")
                    self.eta_seconds=record.get("eta_seconds")
                    self.updated.emit()
                except (ValueError,KeyError,TypeError):
                    pass

    def errors(self):
        self.err=(self.err+bytes(self.proc.readAllStandardError()).decode(errors="replace"))[-4000:]

    def cancel(self):
        if not self.busy:
            return
        self.cancelled=True
        self.stage="cancelling"
        self.message="Cancelling…"
        self.updated.emit()
        if self.proc.state()!=QProcess.ProcessState.NotRunning:
            pid=self.proc.processId()
            if os.name=="nt" and pid:
                try:
                    subprocess.run(["taskkill","/PID",str(pid),"/T","/F"],capture_output=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW,timeout=5)
                except (OSError,subprocess.TimeoutExpired):
                    pass
                self.proc.kill()
            else:
                self.proc.terminate()
                QTimer.singleShot(1800,lambda:self.proc.kill() if self.busy and self.cancelled and
                                  self.proc.state()!=QProcess.ProcessState.NotRunning else None)
        else:
            self.finish_job("Cancelled",False)

    def process_error(self,error):
        if error==QProcess.ProcessError.FailedToStart and self.busy:
            self.finish_job("Could not start background worker: "+self.proc.errorString(),False)

    def finished(self,code,status):
        if not self.busy:
            return
        self.read();self.errors()
        if self.cancelled:
            self.finish_job("Cancelled",False);return
        if code!=0 or status!=QProcess.ExitStatus.NormalExit:
            self.finish_job("Failed: "+(self.err.strip() or self.proc.errorString()),False);return
        if self.phase=="sample":
            try:
                item,_=self.find(self.job["id"])
                old=(item or {}).get("bg_removal",{})
                seed=old.get("first_mask") if self.job["mode"]=="custom" else None
                if not seed or not Path(seed).is_file() or old.get("source")!=self.job["source"] or old.get("in")!=self.job["in"]:
                    seed=None
                self.phase="brush"
                self.stage="review"
                self.message="Reviewing first-frame selection…"
                self.updated.emit()
                dialog=BrushDialog(Path(self.job["folder"])/"sample.png",not self.job["image"],self.editor,
                                   worker_python=self.executable(),job_folder=self.job["folder"],
                                   model=self.job["model"],sensitivity=self.job["sensitivity"],
                                   feather=self.job["feather"],seed_path=seed,mask_quality=self.job["mask_quality"],
                                   auto_review=self.job["mode"]=="auto")
                if dialog.exec()!=QDialog.DialogCode.Accepted:
                    self.finish_job("Cancelled",False);return
                mask=Path(self.job["folder"])/"brush.png"
                if not dialog.canvas.mask.save(str(mask)):
                    raise RuntimeError("Could not save brush mask.")
                self.job.update(mask=str(mask),keep_base=dialog.base.currentData(),smart=dialog.smart.isChecked(),
                                seed=dialog.seed_path,initial_mask=dialog.approved_path)
                if self.job["mode"]=="auto":
                    self.job["review_seed"]=dialog.seed_path
                    self.job.update(model=dialog.model,sensitivity=dialog.sensitivity,mask_quality=dialog.mask_quality)
            except Exception as error:
                self.finish_job("Failed: "+str(error),False);return
            self.reset_progress("Preparing removal…")
            self.phase="processing"
            self.launch(self.job);self.updated.emit();return
        job=self.job
        item,overlay=self.find(job["id"])
        if (item is None or item.get("path")!=job["source"] or overlay!=job["overlay"]
                or source_range(item,overlay)!=(job["in"],job["out"])):
            self.finish_job("Clip changed during processing. Please reapply.",False);return
        output=Path(job["output"])
        if not output.is_file() or not output.stat().st_size:
            self.finish_job("Worker did not produce a valid result.",False);return
        self.editor.checkpoint()
        item["bg_removal"]={"path":str(output),"source":job["source"],"in":job["in"],"out":job["out"],
                           "mode":job["mode"],"background":job["background"],
                           "background_image":job.get("background_image"),
                           "model":job["model"],"sensitivity":job["sensitivity"],"feather":job["feather"],
                           "mask_quality":job["mask_quality"],"review":job["review"]}
        if job.get("alpha_video"):
            item["bg_removal"].update(alpha_video=True,preview_layout=job["preview_layout"])
        for key in ("first_mask","preview_path"):
            if job.get(key) and Path(job[key]).is_file():
                item["bg_removal"][key]=job[key]
        if Path(job["cutout"]).is_file():
            item["bg_removal"]["cutout"]=job["cutout"]
        self.finish_job("Background removed • ready for playback",True)
        self.editor.refresh_background_result(item,overlay)

    def finish_job(self,message,success):
        if not self.busy:
            return
        folder=Path(self.job["folder"])
        self.progress_timer.stop()
        if success and self.started_at is not None:
            message+=" • "+format_time(monotonic()-self.started_at)
        self.last_id=self.job["id"];self.last_message=message
        self.progress=100 if success else 0
        self.stage="done" if success else "idle"
        self.started_at=None
        self.job=None;self.phase=None;self.message=message
        if success:
            for name in ("job.json","sample.png","brush-job.json","brush-preview.png","brush.png","refined-selection.png"):
                try:
                    (folder/name).unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            shutil.rmtree(folder,ignore_errors=True)
        self.updated.emit()

    def reset(self,uid):
        if self.busy:
            return
        item,overlay=self.find(uid)
        if item and item.get("bg_removal"):
            self.editor.checkpoint()
            item.pop("bg_removal",None)
            self.last_id=uid;self.last_message="Original restored"
            self.updated.emit()
            self.editor.refresh_background_result(item,overlay)


class BackgroundPanel(QWidget):
    def __init__(self,controller,parent=None):
        super().__init__(parent)
        self.controller=controller
        self.uid=None
        self.overlay=False
        self.bg="#000000";self.bg_image=None
        layout=QVBoxLayout(self);layout.setContentsMargins(0,8,0,8);layout.setSpacing(6)
        title=QLabel("Background Remover")
        title.setStyleSheet("color:#EBC451;font-weight:600;")
        layout.addWidget(title)
        self.auto=QPushButton("Auto Remove")
        self.custom=QPushButton("Custom BG Remove")
        self.auto.clicked.connect(lambda:self.start("auto"))
        self.custom.clicked.connect(lambda:self.start("custom"))
        self.model=QComboBox()
        for title,value in MODELS:
            self.model.addItem(title,value)
        layout.addWidget(self.model)
        self.quality=QComboBox()
        for label,value in QUALITY_MODES:
            self.quality.addItem(label,value)
        self.quality.setToolTip("Anime Accurate uses a fresh AI mask for every changed frame and retains soft edges. Full subjects adds overlapping AI views and is much slower.")
        layout.addWidget(self.quality)
        self.review=QCheckBox("Review before processing")
        self.review.setChecked(False)
        self.review.setToolTip("Check a first-frame cutout and correct missing parts before processing the video.")
        layout.addWidget(self.review)
        row=QHBoxLayout();row.addWidget(QLabel("Sensitivity"))
        self.sensitivity=QSlider(Qt.Orientation.Horizontal);self.sensitivity.setRange(20,85);self.sensitivity.setValue(60)
        self.sensitivity.setToolTip("Higher keeps more foreground; lower removes more background. Try 65–75 if limbs are missing.")
        row.addWidget(self.sensitivity);layout.addLayout(row)
        row=QHBoxLayout();row.addWidget(QLabel("Edge softness"))
        self.feather=QSlider(Qt.Orientation.Horizontal);self.feather.setRange(0,5);self.feather.setValue(1)
        row.addWidget(self.feather);layout.addLayout(row)
        self.model.currentIndexChanged.connect(self.model_changed)
        layout.addWidget(self.auto);layout.addWidget(self.custom)
        self.bg_label=QLabel("Main track background: Black")
        self.bg_label.setWordWrap(True)
        layout.addWidget(self.bg_label)
        row=QHBoxLayout()
        self.color=QPushButton("Color");self.color.clicked.connect(self.choose_color)
        self.image=QPushButton("Image");self.image.clicked.connect(self.choose_background)
        row.addWidget(self.color);row.addWidget(self.image)
        layout.addLayout(row)
        self.status=QLabel("Ready")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.bar=QProgressBar()
        self.bar.setRange(0,100);self.bar.setValue(0)
        layout.addWidget(self.bar)
        self.progress_detail=QLabel()
        self.progress_detail.setWordWrap(True)
        self.progress_detail.hide()
        layout.addWidget(self.progress_detail)
        row=QHBoxLayout()
        self.cancel=QPushButton("Cancel");self.cancel.clicked.connect(controller.cancel)
        self.reset=QPushButton("Reset BG Remove");self.reset.clicked.connect(lambda:controller.reset(self.uid))
        row.addWidget(self.cancel);row.addWidget(self.reset);layout.addLayout(row)
        controller.updated.connect(self.refresh)
        self.setVisible(False)

    def model_changed(self,*_):
        anime=self.model.currentData()=="isnet-anime"
        self.quality.setCurrentIndex(self.quality.findData("accurate" if anime else "turbo"))
        self.sensitivity.setValue(60 if anime else 50)

    def select(self,item,overlay=False):
        uid=item.get("id") if is_supported(item,overlay) else None
        if self.uid!=uid:
            bg=(item or {}).get("bg_removal",{})
            self.bg=bg.get("background","#000000")
            self.bg_image=bg.get("background_image")
            self.model.setCurrentIndex(max(0,self.model.findData(bg.get("model","isnet-anime"))))
            # Existing clip settings are preserved; new anime clips default
            # to the accurate one-click workflow, not fast interpolation.
            anime=self.model.currentData()=="isnet-anime"
            self.quality.setCurrentIndex(max(0,self.quality.findData(bg.get("mask_quality","accurate" if anime else "turbo"))))
            self.review.setChecked(bool(bg.get("review",False)))
            self.sensitivity.setValue(int(bg.get("sensitivity",60 if anime else 50)))
            self.feather.setValue(int(bg.get("feather",1)))
        self.uid=uid;self.overlay=overlay
        self.refresh()

    def choose_color(self):
        color=QColorDialog.getColor(QColor(self.bg),self,"Replacement background")
        if color.isValid():
            self.bg=color.name();self.bg_image=None;self.refresh()

    def choose_background(self):
        path,_=QFileDialog.getOpenFileName(self,"Replacement background image","","Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.bg_image=path;self.refresh()

    def start(self,mode):
        if self.uid:
            self.controller.start(self.uid,mode,self.bg,self.bg_image,self.model.currentData(),self.sensitivity.value(),self.feather.value(),
                                  self.quality.currentData(),self.review.isChecked())

    def refresh(self):
        if not self.uid:
            self.hide();return
        item,overlay=self.controller.find(self.uid)
        if not is_supported(item,overlay):
            self.hide();return
        self.show();self.overlay=overlay
        c=self.controller;running=c.busy;own=running and c.job["id"]==self.uid
        for widget in (self.auto,self.custom,self.color,self.image,self.reset,self.model,self.sensitivity,self.feather,self.quality,self.review):
            widget.setEnabled(not running)
        self.cancel.setVisible(own);self.cancel.setEnabled(own and not c.cancelled)
        self.reset.setVisible(bool(item.get("bg_removal")) and not running)
        for widget in (self.bg_label,self.color,self.image):
            widget.setVisible(not overlay)
        self.bg_label.setText("Replacement: "+(Path(self.bg_image).name if self.bg_image else self.bg))
        self.auto.setToolTip("Remove the background and preserve transparency." if overlay else "Remove the background and replace it.")
        self.bar.setVisible(own or result_state(item,overlay)=="ready")
        self.progress_detail.setVisible(own)
        if own:
            if c.phase!="processing" or c.stage in ("loading","inference"):
                self.bar.setRange(0,0)
            else:
                self.bar.setRange(0,100)
                self.bar.setValue(c.progress)
            self.status.setText(c.message)
            self.progress_detail.setText(c.progress_details())
        elif running:
            self.bar.setRange(0,100)
            self.bar.setValue(100 if result_state(item,overlay)=="ready" else 0)
            self.status.setText("Processing another clip…")
        else:
            state=result_state(item,overlay)
            self.bar.setRange(0,100)
            self.bar.setValue(100 if state=="ready" else 0)
            if state in ("stale","missing"):
                self.status.setText("Cache missing or clip extended. Reapply or reset.")
            elif c.last_id==self.uid and c.last_message:
                self.status.setText(c.last_message[:480])
                self.status.setToolTip(c.last_message)
            else:
                self.status.setText("Background removed" if state=="ready" else "Ready")
