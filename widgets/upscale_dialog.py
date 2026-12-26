"""Independent Home-screen video upscaling tool."""
from pathlib import Path
import os
import sys
import time

from PySide6.QtCore import Qt, QThread, Signal, QUrl, QSettings, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QLabel, QPushButton, QLineEdit,
    QComboBox, QVBoxLayout, QHBoxLayout, QFormLayout, QProgressBar,
    QMessageBox, QWidget, QScrollArea, QApplication,
)

from engine.upscaler import Cancelled, PRESETS, Upscaler, probe_media, target_size, content_size
from engine.ai_upscaler import AI_MODES, AIUpscaler, NCNN_MODES, default_ncnn, ai_geometry
from theme import ACCENT

FILTER = "Video files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.flv *.mpeg *.mpg);;All files (*)"


def time_text(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class ProbeThread(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path

    def run(self):
        try:
            self.loaded.emit(probe_media(self.path))
        except Exception as exc:
            self.failed.emit(str(exc))


class UpscaleThread(QThread):
    message = Signal(str)
    progress = Signal(int, float, str)
    completed = Signal(str, str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, source, destination, info, level, mode, cpu, ncnn, parent):
        super().__init__(parent)
        self.args = source, destination, info, level
        self.mode, self.cpu, self.ncnn = mode, cpu, ncnn
        self.engine = AIUpscaler() if mode in AI_MODES else Upscaler()

    def run(self):
        try:
            options = dict(status=self.message.emit, progress=self.progress.emit)
            if self.mode in AI_MODES:
                route = self.engine.run(*self.args, self.mode, self.ncnn, **options)
            else:
                route = self.engine.run(*self.args, self.mode, self.cpu, **options)
            self.completed.emit(self.args[1], route)
        except Cancelled:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))

    def cancel(self):
        self.engine.cancel()


class UpscaleDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Video Upscaler")
        self.setMinimumSize(460, 340)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setSizeGripEnabled(True)
        self.setAcceptDrops(True)
        self.source = ""
        self.info = None
        self.worker = None
        self.probe = None
        self.saved_path = ""
        self.default_output = ""
        self.closing = False
        self.started_at = None
        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.setInterval(1000)
        self.elapsed_timer.timeout.connect(self.refresh_elapsed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(8)

        # Scroll the settings, not the footer. Small laptop screens and
        # high-DPI scaling must never push export controls off-screen.
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setMinimumHeight(100)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(8, 8, 12, 8)
        root.setSpacing(10)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll, 1)

        heading = QLabel("Video Upscaler")
        heading.setObjectName("heading")
        root.addWidget(heading)
        intro = QLabel("Resize videos and Shorts up to 4K without opening a project.")
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        root.addWidget(intro)

        drop = QFrame()
        drop.setStyleSheet(f"QFrame {{background: #171717; border: 1px dashed {ACCENT}; border-radius: 8px;}} QLabel {{border: none; background: transparent;}}")
        drop_layout = QVBoxLayout(drop)
        drop_layout.setContentsMargins(15, 15, 15, 15)
        self.import_btn = QPushButton("＋  Import video")
        self.import_btn.setMinimumHeight(40)
        self.import_btn.clicked.connect(self.pick_source)
        drop_layout.addWidget(self.import_btn, alignment=Qt.AlignCenter)
        self.source_label = QLabel("Or drag and drop a video here")
        self.source_label.setAlignment(Qt.AlignCenter)
        self.source_label.setTextFormat(Qt.PlainText)
        self.source_label.setWordWrap(True)
        drop_layout.addWidget(self.source_label)
        self.source_meta = QLabel("")
        self.source_meta.setAlignment(Qt.AlignCenter)
        self.source_meta.setWordWrap(True)
        self.source_meta.setObjectName("muted")
        drop_layout.addWidget(self.source_meta)
        root.addWidget(drop)

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        self.resolution = QComboBox()
        for level, name in PRESETS.items():
            self.resolution.addItem(name, level)
        self.resolution.setCurrentIndex(2)
        self.resolution.currentIndexChanged.connect(self.update_target)
        form.addRow("Resolution", self.resolution)
        self.dimensions = QLabel("Select a video")
        self.dimensions.setObjectName("accent")
        form.addRow("Output size", self.dimensions)

        self.mode = QComboBox()
        self.mode.addItem("Normal · Fastest", "fast")
        self.mode.addItem("Normal · Balanced", "balanced")
        self.mode.addItem("Enhanced · Sharp detail", "detail")
        self.mode.addItem("Restore · Denoise + sharpen", "restore")
        for mode, label in AI_MODES.items():
            self.mode.addItem(label, mode)
        form.addRow("Upscaling method", self.mode)
        self.acceleration = QComboBox()
        self.acceleration.addItem("Auto · GPU if available", False)
        self.acceleration.addItem("CPU only", True)
        form.addRow("Acceleration", self.acceleration)

        self.setup_btn = QPushButton("AI setup / models…")
        self.setup_btn.clicked.connect(self.show_ai_setup)
        self.engine_info = QLabel("")
        self.engine_info.setWordWrap(True)
        setup_row = QHBoxLayout()
        setup_row.addWidget(self.engine_info,1)
        setup_row.addWidget(self.setup_btn)
        setup_widget=QWidget()
        setup_widget.setLayout(setup_row)
        form.addRow("Engine",setup_widget)

        self.settings=QSettings("VideoEditor","Upscaler")
        self.ncnn_path=QLineEdit(self.settings.value("ncnn_path",default_ncnn(),type=str))
        self.ncnn_path.setPlaceholderText("Real-ESRGAN ncnn executable")
        self.ncnn_browse=QPushButton("Browse…")
        self.ncnn_browse.clicked.connect(self.choose_ncnn)
        self.ncnn_path.textChanged.connect(self.update_ready)
        ncnn_row=QHBoxLayout()
        ncnn_row.addWidget(self.ncnn_path,1)
        ncnn_row.addWidget(self.ncnn_browse)
        self.ncnn_widget=QWidget()
        self.ncnn_widget.setLayout(ncnn_row)
        self.ncnn_label=QLabel("Vulkan engine")
        form.addRow(self.ncnn_label,self.ncnn_widget)

        out_row = QHBoxLayout()
        self.output = QLineEdit()
        self.output.setPlaceholderText("Output MP4 path")
        self.output.textChanged.connect(self.update_ready)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.clicked.connect(self.pick_destination)
        out_row.addWidget(self.output, 1)
        out_row.addWidget(self.browse_btn)
        out_widget = QWidget()
        out_widget.setLayout(out_row)
        form.addRow("Save to", out_widget)
        root.addLayout(form)

        self.hint = QLabel("Original aspect ratio, frame timing and audio are retained. Fast scaling is not AI detail restoration.")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        root.addStretch(1)

        # Persistent status and export actions outside the scroll area.
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setMinimumHeight(19)
        outer.addWidget(self.bar)
        self.status = QLabel("Waiting for a video")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.stats = QLabel("")
        self.stats.setTextFormat(Qt.PlainText)
        self.stats.setObjectName("muted")
        self.stats.setWordWrap(True)
        outer.addWidget(self.stats)
        self.elapsed_label=QLabel("")
        self.elapsed_label.setObjectName("muted")
        self.elapsed_label.hide()
        outer.addWidget(self.elapsed_label)

        buttons = QHBoxLayout()
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        self.secondary_btn = QPushButton("Cancel")
        self.secondary_btn.clicked.connect(self.secondary_action)
        self.secondary_btn.setEnabled(False)
        self.start_btn = QPushButton("Export / Start upscaling")
        self.start_btn.setObjectName("primary")
        self.start_btn.setMinimumHeight(40)
        self.start_btn.clicked.connect(self.start)
        buttons.addWidget(self.close_btn)
        buttons.addStretch()
        buttons.addWidget(self.secondary_btn)
        buttons.addWidget(self.start_btn)
        outer.addLayout(buttons)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.mode_changed()
        screen = self.screen() if hasattr(self, "screen") else QApplication.primaryScreen()
        if screen:
            area = screen.availableGeometry()
            self.resize(min(720, max(460, area.width() - 36)),
                        min(650, max(340, area.height() - 72)))
        else:
            self.resize(720, 560)

    def mode_changed(self,*_):
        mode=self.mode.currentData()
        ai=mode in AI_MODES
        ncnn=mode in NCNN_MODES
        self.ncnn_widget.setVisible(ncnn)
        self.ncnn_label.setVisible(ncnn)
        self.acceleration.setEnabled(not ai and not self.worker and not self.probe)
        desc={
            "fast":"Fast GPU/CPU scaling. Recommended for long videos.",
            "balanced":"Bicubic resize with higher compression quality.",
            "detail":"Lanczos resize with gentle sharpening; no neural inference.",
            "restore":"Temporal/spatial noise reduction, Lanczos and sharpen; no neural inference.",
            "ai_lite":"Lightweight FSRCNN-small, reduced neural resolution and low-memory encoder. Recommended on 4 GB RAM.",
            "ai_fast":"Learned FSRCNN super-resolution. CPU · lower hardware requirements.",
            "ai_quality":"Deep EDSR super-resolution. CPU · significantly slower.",
            "ai_anime":"Real-ESRGAN anime video model. Vulkan-compatible GPU required.",
            "ai_general":"Real-ESRGAN x4plus, for realistic footage. Vulkan GPU required.",
        }
        self.engine_info.setText(desc.get(mode,""))
        self.update_target()
        self.update_ready()

    def choose_ncnn(self):
        file,_=QFileDialog.getOpenFileName(self,"Select Real-ESRGAN executable",self.ncnn_path.text(),
            "Executable (*.exe);;All files (*)" if os.name=="nt" else "All files (*)")
        if file:
            self.ncnn_path.setText(file)
            self.settings.setValue("ncnn_path",file)

    def show_ai_setup(self):
        box=QMessageBox(self)
        box.setWindowTitle("AI upscaler setup")
        box.setText("CPU AI: install an isolated OpenCV runtime once. FSRCNN and EDSR models are downloaded automatically on first use.\n\nVulkan AI: download the official Real-ESRGAN portable ZIP, extract it, and select its executable in an Anime or Realistic mode. Keep its models folder with the executable. No video is uploaded.")
        install=box.addButton("Install CPU AI",QMessageBox.ActionRole)
        download=box.addButton("Download Real-ESRGAN",QMessageBox.ActionRole)
        folder=box.addButton("Open setup folder",QMessageBox.ActionRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        clicked=box.clickedButton()
        if clicked==download:
            QDesktopServices.openUrl(QUrl("https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0"))
        elif clicked==folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1])))
        elif clicked==install:
            script=Path(__file__).resolve().parents[1]/"setup_ai_upscaler.py"
            if os.name=="nt":
                # The batch file keeps its terminal visible for installation results.
                try:
                    os.startfile(str(script.with_name("Setup_AI_Upscaler.bat")))
                except OSError as exc:
                    QMessageBox.warning(self,"Setup",f"Run Setup_AI_Upscaler.bat manually. {exc}")
            else:
                QMessageBox.information(self,"Install CPU AI",f"Run this command in a terminal:\n{sys.executable} {script}")

    def dragEnterEvent(self, event):
        if not self.worker and not self.probe and event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if self.worker or self.probe:
            return
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.load_source(url.toLocalFile())
                event.acceptProposedAction()
                break

    def pick_source(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Import video", "", FILTER)
        if filename:
            self.load_source(filename)

    def load_source(self, filename):
        if self.worker or self.probe:
            return
        if not Path(filename).is_file():
            QMessageBox.warning(self, "Video Upscaler", "Select a readable video file.")
            return
        self.source = filename
        self.info = None
        self.saved_path = ""
        self.source_label.setText(Path(filename).name)
        self.source_label.setToolTip(filename)
        self.source_meta.setText("Reading video information…")
        self.status.setText("Reading video information…")
        self.stats.clear()
        self.elapsed_label.hide()
        self.bar.setFormat("%p%")
        self.bar.setRange(0, 0)
        self.secondary_btn.setEnabled(False)
        self.secondary_btn.setText("Cancel")
        self.output.clear()
        self.default_output = ""
        self.probe = ProbeThread(filename, self)
        self.probe.loaded.connect(self.source_loaded)
        self.probe.failed.connect(self.probe_failed)
        self.probe.finished.connect(self.probe_finished)
        self.set_controls(False)
        self.probe.start()

    def source_loaded(self, info):
        self.info = info
        self.source_meta.setText(f"{info.width} × {info.height}  ·  "
                                 f"{info.fps:.2f} FPS  ·  {time_text(info.duration)}"
                                 + (f"  ·  rotation {info.rotation}°" if info.rotation else ""))
        self.update_target()
        self.status.setText("Ready to upscale")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)

    def probe_failed(self, message):
        self.info = None
        self.source_meta.clear()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.status.setText("Could not read video")
        QMessageBox.warning(self, "Import failed", message)

    def probe_finished(self):
        worker = self.probe
        self.probe = None
        if worker:
            worker.deleteLater()
        self.set_controls(True)
        if self.closing:
            self.reject()

    def update_target(self, *_):
        if not self.info:
            self.dimensions.setText("Select a video")
            return
        level = self.resolution.currentData()
        w, h = target_size(self.info, level)
        self.dimensions.setText(f"{w} × {h} px" + ("  ·  Portrait" if h > w else ""))
        source = Path(self.source)
        mode=self.mode.currentData()
        suffix="" if mode=="fast" else "_"+mode
        suggested = str(source.with_name(f"{source.stem}_{level}p{suffix}.mp4"))
        if not self.output.text() or self.output.text() == self.default_output:
            self.output.setText(suggested)
        self.default_output = suggested
        mode=self.mode.currentData()
        note="Original aspect ratio and audio are retained."
        if mode in AI_MODES:
            iw,ih,factor=ai_geometry(self.info,level,mode)
            note+=f" Neural input {iw}×{ih}, {factor}× model; final resize to selected resolution. AI normalizes variable-FPS footage to the detected average FPS. First-time setup may be required."
            if mode=="ai_lite":
                note+=" Lite reduces neural input to save RAM and time; it may lose fine source detail. Final 4K resolution is not full 4K neural reconstruction."
        else:
            note+=" Original frame timing retained. This is non-AI scaling."
        self.hint.setText(note
                          + (" Very wide/tall input: black padding keeps the selected minimum size." if content_size(self.info, level) != (w, h) else "")
                          + (" HDR source detected; output is standard 8-bit H.264 and may lose HDR appearance." if self.info.hdr else ""))

    def pick_destination(self):
        filename, _ = QFileDialog.getSaveFileName(self, "Save upscaled video",
                                                   self.output.text(), "MP4 video (*.mp4)")
        if filename:
            if not filename.lower().endswith(".mp4"):
                filename += ".mp4"
            self.output.setText(filename)

    def update_ready(self, *_):
        self.start_btn.setEnabled(bool(self.info and self.output.text().strip() and not self.worker and not self.probe))

    def set_controls(self, enabled):
        for widget in (self.import_btn, self.resolution, self.mode,
                       self.output, self.browse_btn,self.setup_btn,self.ncnn_path,self.ncnn_browse):
            widget.setEnabled(enabled)
        self.acceleration.setEnabled(enabled and self.mode.currentData() not in AI_MODES)
        self.update_ready()

    def start(self):
        if not self.info or self.worker or self.probe:
            return
        destination = self.output.text().strip()
        path = Path(destination).expanduser()
        if path.suffix.lower() != ".mp4":
            QMessageBox.warning(self, "Invalid output", "Choose an MP4 output path.")
            return
        if path.resolve() == Path(self.source).resolve():
            QMessageBox.warning(self, "Invalid output", "Do not choose the original video.")
            return
        if not path.parent.is_dir():
            QMessageBox.warning(self, "Invalid output", "The output folder does not exist.")
            return
        if path.exists() and QMessageBox.question(self, "Replace output?",
                "This output file already exists. Replace it after the new video finishes?") != QMessageBox.Yes:
            return
        mode=self.mode.currentData()
        if mode in NCNN_MODES:
            exe=Path(self.ncnn_path.text() or default_ncnn()).expanduser()
            if not exe.is_file() or not (exe.parent/"models").is_dir():
                QMessageBox.warning(self,"AI engine missing","Use AI setup / models to get the official Real-ESRGAN portable package, extract it, then select its executable.")
                return
            self.settings.setValue("ncnn_path",str(exe))
        if mode in AI_MODES and QMessageBox.question(self,"AI processing",
                "AI enhancement processes every frame and can be much slower than normal resizing, especially on a low-end PC. First-time CPU AI requires the optional model download. Continue?") != QMessageBox.Yes:
            return
        self.saved_path = ""
        self.bar.setRange(0, 0)
        self.status.setText("Preparing upscaler…")
        self.stats.clear()
        self.bar.setFormat("%p%")
        self.started_at=time.monotonic()
        self.elapsed_label.show()
        self.refresh_elapsed()
        self.elapsed_timer.start()
        self.secondary_btn.setText("Cancel")
        self.secondary_btn.setEnabled(True)
        self.worker = UpscaleThread(self.source, str(path.resolve()), self.info,
                                     self.resolution.currentData(), self.mode.currentData(),
                                     self.acceleration.currentData(), self.ncnn_path.text(), self)
        self.worker.message.connect(self.status.setText)
        self.worker.progress.connect(self.on_progress)
        self.worker.completed.connect(self.on_completed)
        self.worker.failed.connect(self.on_failed)
        self.worker.cancelled.connect(self.on_cancelled)
        self.worker.finished.connect(self.on_finished)
        self.set_controls(False)
        self.worker.start()

    def refresh_elapsed(self):
        if self.started_at is not None:
            self.elapsed_label.setText("Elapsed time: "+time_text(time.monotonic()-self.started_at))

    def finish_elapsed(self):
        self.refresh_elapsed()
        self.elapsed_timer.stop()
        self.started_at=None

    def on_progress(self, percent, seconds, speed):
        if self.closing:
            return
        ai=self.worker is not None and self.worker.mode in AI_MODES
        if ai and self.info.duration>0:
            fraction=min(99.99,max(0,seconds/self.info.duration*100)) if percent<100 else 100.
            self.bar.setRange(0,10000)
            self.bar.setValue(round(fraction*100))
            self.bar.setFormat(f"{fraction:.2f}%")
            frames=round(seconds*self.info.fps)
            total=round(self.info.duration*self.info.fps)
            detail=f"Frames {frames:,} / ~{total:,} · Video {seconds:.2f}s / {self.info.duration:.2f}s"
        else:
            self.bar.setFormat("%p%")
            self.bar.setRange(0, 100 if percent >= 0 else 0)
            if percent >= 0:
                self.bar.setValue(percent)
            detail = f"Processed {time_text(seconds)}"
            if self.info.duration > 0:
                detail += f" / {time_text(self.info.duration)}"
        if speed and speed != "N/A":
            detail += f"   ·   Speed {speed}"
            try:
                rate = float(speed.rstrip("x"))
                if rate > 0 and self.info.duration > seconds:
                    detail += f"   ·   ETA {time_text((self.info.duration-seconds)/rate)}"
            except ValueError:
                pass
        self.stats.setText(detail)

    def on_completed(self, path, route):
        self.finish_elapsed()
        self.bar.setFormat("%p%")
        self.saved_path = path
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.status.setText("Completed successfully · " + route)
        self.stats.setText(path)
        self.secondary_btn.setText("Open folder")
        self.secondary_btn.setEnabled(True)

    def on_failed(self, message):
        self.finish_elapsed()
        self.bar.setFormat("%p%")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.status.setText("Upscaling failed")
        self.secondary_btn.setEnabled(False)
        if not self.closing:
            QMessageBox.critical(self, "Upscaling failed", message)

    def on_cancelled(self):
        self.finish_elapsed()
        self.bar.setFormat("%p%")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.status.setText("Cancelled · original video unchanged")
        self.secondary_btn.setEnabled(False)

    def on_finished(self):
        worker = self.worker
        self.worker = None
        if worker:
            worker.deleteLater()
        self.set_controls(True)
        if self.closing:
            self.reject()

    def secondary_action(self):
        if self.worker and not self.saved_path:
            self.status.setText("Cancelling…")
            self.secondary_btn.setEnabled(False)
            self.worker.cancel()
        elif self.saved_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.saved_path).parent)))

    def reject(self):
        if self.worker or self.probe:
            if self.closing:
                return
            if QMessageBox.question(self, "Close Video Upscaler?",
                    "Stop the current operation and close this window?") != QMessageBox.Yes:
                return
            self.closing = True
            if self.worker:
                self.worker.cancel()
            self.status.setText("Waiting for operation to stop…")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker or self.probe:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
