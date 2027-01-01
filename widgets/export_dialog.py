from pathlib import Path
from copy import deepcopy
import shutil,os,json,sys,subprocess,re
from uuid import uuid4

from PySide6.QtCore import QProcess,QUrl,Qt,QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QLineEdit,
    QPushButton,QCheckBox,QComboBox,QProgressBar,QFileDialog,QMessageBox,QFrame,QScrollArea,QWidget)
from engine.export_video import (validate,duration_ms,layers,output_size,video_bitrate,
                                 normalized_options,RESOLUTIONS,FPS_OPTIONS)
from engine.render_cache import profile,profile_for_export,summary,RENDER_DIR,label
try:from core.text_styles import LOADED_FONTS
except ImportError:LOADED_FONTS=[]

STYLE="""
QDialog {background:#161819;color:#ecedeb;}
QLabel {color:#d9dbd9;background:transparent;}
QFrame#exportCard {background:#202325;border:1px solid #33383a;border-radius:10px;}
QLineEdit,QComboBox {background:#292d2f;color:#eeeeee;border:1px solid #404547;border-radius:6px;padding:6px 8px;min-height:18px;}
QCheckBox {color:#eeeeee;spacing:8px;padding:4px 2px;}
QCheckBox::indicator {width:15px;height:15px;border:1px solid #687173;border-radius:3px;background:#292d2f;}
QCheckBox::indicator:checked {background:#e5b950;border-color:#e5b950;}
QPushButton {background:#2c3032;color:#eeeeee;border:1px solid #414749;border-radius:6px;padding:8px 15px;}
QPushButton:hover {background:#414749;}
QPushButton:disabled,QComboBox:disabled,QLineEdit:disabled {color:#666e70;}
QPushButton#exportPrimary {background:#e5b950;color:#151819;font-weight:bold;border:0;}
QPushButton#exportPrimary:disabled {background:#444748;color:#777;}
QProgressBar {border:0;background:#303537;border-radius:4px;text-align:center;color:white;height:8px;}
QProgressBar::chunk {background:#e5b950;border-radius:4px;}
QScrollArea {background:transparent;border:0;}
QWidget#exportScroll {background:transparent;}
QScrollBar:vertical {background:#171b1d;width:10px;border:none;}
QScrollBar::handle:vertical {background:#596164;border-radius:4px;min-height:28px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0px;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
"""

class ExportDialog(QDialog):
    def __init__(self,project,parent=None):
        super().__init__(parent)
        self.project=deepcopy(project);self.setWindowTitle("Export project")
        self.cache_controller=getattr(parent,"render_cache",None)
        self.cache_directory=self.cache_controller.directory if self.cache_controller else RENDER_DIR
        self.cache_profile=profile(project.get("render_cache_profile"))
        self._cache_summary_key=None
        self._cache_summary=(0,0)
        self.resize(790,640);self.setMinimumSize(690,530);self.setStyleSheet(STYLE)
        self.phase='idle';self.cancelled=False;self.job=None;self.targets=[];self.temps=[];self.stage=1;self.stage_count=1
        root=QVBoxLayout(self);root.setContentsMargins(18,14,18,14);root.setSpacing(12)
        title=QLabel("Export project");title.setStyleSheet("font-size:21px;font-weight:700;color:#f2f2ef;")
        root.addWidget(title)
        outputs=QHBoxLayout()
        self.video=QCheckBox("Video file");self.video.setChecked(True)
        self.audio=QCheckBox("Separate audio file");self.audio.setChecked(False)
        outputs.addWidget(self.video);outputs.addWidget(self.audio);outputs.addStretch()
        root.addLayout(outputs)
        content=QHBoxLayout();content.setSpacing(14);root.addLayout(content,1)
        left=QFrame();left.setObjectName("exportCard");left.setFixedWidth(220)
        l=QVBoxLayout(left);l.setContentsMargins(12,12,12,12);l.setSpacing(10)
        preview=QLabel("Current preview");preview.setStyleSheet("font-weight:600;");l.addWidget(preview)
        self.cover=QLabel();self.cover.setFixedSize(194,186);self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setStyleSheet("background:#0d0f10;border-radius:6px;color:#818b8d;")
        self.preview_size=None
        try:
            viewport=parent.engine.active.widget.viewport()
            if viewport.width()>0 and viewport.height()>0:
                self.preview_size=[viewport.width(),viewport.height()]
            pix=viewport.grab()
            if not pix.isNull(): self.cover.setPixmap(pix.scaled(self.cover.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
            else:self.cover.setText("Timeline preview")
        except (AttributeError,RuntimeError):self.cover.setText("Timeline preview")
        l.addWidget(self.cover)
        self.summary=QLabel();self.summary.setWordWrap(True);self.summary.setStyleSheet("color:#c1c7c5;font-size:12px;")
        l.addWidget(self.summary);l.addStretch()
        content.addWidget(left)
        right=QScrollArea();right.setWidgetResizable(True)
        inside=QWidget();inside.setObjectName("exportScroll")
        body=QVBoxLayout(inside);body.setContentsMargins(0,0,6,0);body.setSpacing(10)
        right.setWidget(inside);content.addWidget(right,1)
        output=QFrame();output.setObjectName("exportCard");form=QFormLayout(output);form.setContentsMargins(12,10,12,10);form.setSpacing(8)
        safe=re.sub(r'[<>:"/\\|?*]','_',project.get('name','Export')).strip(' .') or 'Export'
        self.name=QLineEdit(safe);form.addRow("File name",self.name)
        dest=QHBoxLayout();self.folder=QLineEdit(str(Path.home()/"Videos"));self.browse_button=QPushButton("Browse")
        self.browse_button.clicked.connect(self.browse);dest.addWidget(self.folder,1);dest.addWidget(self.browse_button)
        form.addRow("Save in",dest);body.addWidget(output)
        video=QFrame();video.setObjectName("exportCard");v=QVBoxLayout(video);v.setContentsMargins(12,10,12,10)
        self.video_card=video
        heading=QLabel("Video settings");heading.setStyleSheet("font-weight:600;color:#f0f1ed;");v.addWidget(heading)
        self.video_options=QWidget();vf=QFormLayout(self.video_options);vf.setContentsMargins(0,0,0,0);vf.setSpacing(7)
        self.resolution=self.combo([(str(x)+"p",x) for x in RESOLUTIONS],self.cache_profile["resolution"]);vf.addRow("Resolution",self.resolution)
        self.bitrate=self.combo([("Smaller file","compact"),("Recommended","recommended"),("Higher quality","high")],"recommended");vf.addRow("Bit rate",self.bitrate)
        self.codec=self.combo([("H.264 (AVC)","h264"),("H.265 (HEVC)","h265")],"h264");vf.addRow("Codec",self.codec)
        self.encoder=self.combo([("Auto (hardware if available)","auto"),("CPU only","cpu")],"auto")
        self.encoder.setToolTip("Test the GPU video encoder at the selected resolution and FPS. If unavailable or it fails, use CPU. Hardware changes encoding/compression, not timeline effects.")
        vf.addRow("Encoder",self.encoder)
        self.render_mode=self.combo([("Fast (native FFmpeg)","fast"),("Accurate (original precision)","accurate")],"fast")
        self.render_mode.setToolTip("Fast: native filters, sparse static graphics and bounded-memory clip batches when supported. Moderate color grades use an 8-bit RGB path with small rounding differences. Complex or animated effects use the existing renderer. Resolution, frame rate and bitrate are unchanged.")
        vf.addRow("Render mode",self.render_mode)
        self.format=self.combo([("MP4","mp4"),("MOV","mov"),("MKV","mkv")],"mp4");vf.addRow("Container",self.format)
        self.fps=self.combo([(str(x)+" fps",x) for x in FPS_OPTIONS],self.cache_profile["fps"]);vf.addRow("Frame rate",self.fps)
        self.hq_scale=QCheckBox("High-quality scaling (Lanczos)");self.hq_scale.setChecked(self.cache_profile["hq_scale"]);vf.addRow(self.hq_scale)
        self.optical=QCheckBox("Global Optical Flow fallback (60 fps)");self.optical.setChecked(bool(self.cache_profile["optical"]));self.optical.setToolTip("Optional legacy global interpolation. A clip-specific Speed tab choice overrides this; per-clip modes work even when this is unchecked.");vf.addRow(self.optical)
        self.flow_quality=self.combo([("Balanced (DIS / FFmpeg)","fast"),("Fastest (low-memory motion)","fastest"),("High quality (FFmpeg, slow)","quality")],self.cache_profile["optical"] or "fast")
        self.flow_quality.setToolTip("Fastest: low-resolution motion for weaker PCs; original decoded frames are retained. Balanced: higher-resolution motion and detail. DIS uses OpenCV for eligible exports up to 1080p; FFmpeg is the fallback and handles higher resolutions. High quality uses slower FFmpeg interpolation. Optical Flow only affects eligible videos at 60 fps.")
        vf.addRow("Motion quality",self.flow_quality)
        color=QLabel("Rec. 709 SDR");color.setStyleSheet("color:#9ea7a5;");vf.addRow("Color space",color)
        self.use_cache=QCheckBox("Use ready adjustment cache");self.use_cache.setChecked(True)
        self.use_cache.setToolTip("Reuse lossless adjusted frames when internal render size, FPS, scaling and motion settings match. Missing clips render normally.")
        vf.addRow(self.use_cache)
        self.cache_hint=QLabel("");self.cache_hint.setWordWrap(True)
        self.cache_hint.setStyleSheet("color:#a5aeac;font-size:11px;")
        vf.addRow(self.cache_hint)
        self.prepare_cache=QPushButton("Prepare cache for these settings")
        self.prepare_cache.setToolTip("Return to the editor and render adjusted clips in the background for these export settings.")
        self.prepare_cache.clicked.connect(self.prepare_adjustment_cache)
        vf.addRow(self.prepare_cache)
        v.addWidget(self.video_options)
        body.addWidget(video)
        audio=QFrame();audio.setObjectName("exportCard");a=QVBoxLayout(audio);a.setContentsMargins(12,10,12,10)
        self.audio_card=audio
        heading=QLabel("Audio settings");heading.setStyleSheet("font-weight:600;color:#f0f1ed;");a.addWidget(heading)
        self.audio_options=QWidget();af=QFormLayout(self.audio_options);af.setContentsMargins(0,0,0,0)
        self.audio_format=self.combo([("MP3","mp3"),("WAV (PCM)","wav"),("M4A (AAC)","m4a"),("FLAC (lossless)","flac")],"mp3")
        af.addRow("Format",self.audio_format)
        self.audio_bitrate=self.combo([(str(n)+" kbps",n) for n in (128,192,256,320)],192);af.addRow("Audio bitrate",self.audio_bitrate)
        a.addWidget(self.audio_options)
        msg=QLabel("Uncheck Video to export audio only. When both are selected, two files are created.");msg.setWordWrap(True);msg.setStyleSheet("color:#a5aeac;")
        a.addWidget(msg);body.addWidget(audio);body.addStretch()
        self.status=QLabel("Ready");self.status.setWordWrap(True);root.addWidget(self.status)
        self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.setValue(0);self.progress.setVisible(False);root.addWidget(self.progress)
        footer=QHBoxLayout();self.estimate=QLabel();footer.addWidget(self.estimate,1)
        self.cancel=QPushButton("Close");self.cancel.clicked.connect(self.stop);footer.addWidget(self.cancel)
        self.go=QPushButton("Export");self.go.setObjectName("exportPrimary");self.go.clicked.connect(self.start_or_open);footer.addWidget(self.go);root.addLayout(footer)
        self.controls=(self.name,self.folder,self.browse_button,self.video,self.audio,self.video_options,self.audio_options)
        for widget in (self.video,self.audio,self.optical,self.hq_scale,self.use_cache):widget.toggled.connect(self.update_options)
        for widget in (self.resolution,self.bitrate,self.codec,self.encoder,self.format,self.fps,self.audio_format,self.audio_bitrate,self.flow_quality,self.render_mode):
            widget.currentIndexChanged.connect(self.update_options)
        self.name.textChanged.connect(self.update_options)
        self.folder.textChanged.connect(self.update_options)
        self.proc=QProcess(self);self.proc.readyReadStandardOutput.connect(self.read);self.proc.readyReadStandardError.connect(self.errors)
        self.proc.finished.connect(self.export_finished);self.proc.errorOccurred.connect(self.error)
        self.encoder_label="";self.motion_label="";self.cache_label="";self.render_path_label="";self.err=self.buffer='';self.total=max(1,duration_ms(self.project)*1000)
        self.update_options()
    @staticmethod
    def combo(values,default):
        box=QComboBox()
        for text,value in values:box.addItem(text,value)
        box.setCurrentIndex(max(0,box.findData(default)));return box
    def options(self):
        return normalized_options(dict(resolution=self.resolution.currentData(),fps=self.fps.currentData(),
            codec=self.codec.currentData(),format=self.format.currentData(),bitrate=self.bitrate.currentData(),encoder=self.encoder.currentData(),
            audio_format=self.audio_format.currentData(),audio_bitrate=self.audio_bitrate.currentData(),
            hq_scale=self.hq_scale.isChecked(),render_mode=self.render_mode.currentData()))
    def selected_cache_profile(self):
        optical=self.flow_quality.currentData() if self.fps.currentData()==60 and self.optical.isChecked() else False
        return profile_for_export(self.options(),optical)

    def prepare_adjustment_cache(self):
        if self.phase!="idle" or self.cache_controller is None:return
        self.cache_controller.set_profile(self.selected_cache_profile())
        self.cache_controller.render_all()
        self.reject()

    def update_options(self,*_):
        idle=self.phase=='idle'
        self.video_card.setVisible(self.video.isChecked())
        self.audio_card.setVisible(self.audio.isChecked())
        self.video_options.setEnabled(idle and self.video.isChecked())
        self.audio_options.setEnabled(idle and self.audio.isChecked())
        flow_allowed=idle and self.video.isChecked() and self.fps.currentData()==60
        self.optical.setEnabled(flow_allowed)
        self.flow_quality.setEnabled(flow_allowed and self.optical.isChecked())
        self.audio_bitrate.setEnabled(idle and (self.video.isChecked() or (self.audio.isChecked() and self.audio_format.currentData() in ('mp3','m4a'))))
        # Audio bitrate also applies to AAC in the video. Keep a sensible default
        # when the audio section is disabled.
        self.go.setEnabled(idle and (self.video.isChecked() or self.audio.isChecked()) or self.phase=='done')
        o=self.options();seconds=duration_ms(self.project)/1000;kbps=0;lines=[]
        selected=self.selected_cache_profile()
        key=tuple(selected.items())
        if key!=self._cache_summary_key:
            self._cache_summary=summary(self.project,selected,self.cache_directory)
            self._cache_summary_key=key
        ready,count=self._cache_summary
        self.cache_hint.setText(f"{ready}/{count} adjusted video clips cached for {label(selected)}. "
                                + ("Remaining clips render normally." if ready<count else ""))
        self.prepare_cache.setEnabled(idle and self.video.isChecked() and self.cache_controller is not None and ready<count)
        self.use_cache.setEnabled(idle and self.video.isChecked() and count>0)
        if self.video.isChecked():
            w,h=output_size(self.project,o);vb=video_bitrate(self.project,o);kbps+=vb+o['audio_bitrate']
            lines.append(f"Video\n{w} × {h} • {o['fps']} fps\n{o['codec'].upper()} / {o['format'].upper()}\n~{vb/1000:.1f} Mbps")
        if self.audio.isChecked():
            ak={'wav':1536,'flac':900}.get(o['audio_format'],o['audio_bitrate']);kbps+=ak
            lines.append(f"Audio\n{o['audio_format'].upper()} • 48 kHz stereo")
        self.summary.setText("\n\n".join(lines) if lines else "Select an output.")
        self.estimate.setText(f"{int(seconds//60):02d}:{int(seconds%60):02d}  •  Estimated {seconds*kbps/8000:.1f} MB")
    def set_phase(self,phase):
        self.phase=phase;idle=phase=='idle';running=phase=='rendering'
        for widget in self.controls:widget.setEnabled(idle)
        self.go.setVisible(not running);self.go.setText("Open Folder" if phase=='done' else "Export")
        self.cancel.setText("Cancel" if running else "Close");self.cancel.setEnabled(True)
        self.progress.setVisible(running or phase=='done');self.update_options()
    def browse(self):
        if self.phase!='idle':return
        folder=QFileDialog.getExistingDirectory(self,"Choose export folder",self.folder.text())
        if folder:self.folder.setText(folder)
    def start_or_open(self):
        if self.phase=='done':
            if self.targets and self.targets[0].parent.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.targets[0].parent)))
            else:QMessageBox.warning(self,"Open Folder","Export folder no longer exists.")
        elif self.phase=='idle':self.start()
    def start(self):
        if self.phase!='idle' or self.proc.state()!=QProcess.ProcessState.NotRunning:return
        self.job=None;self.targets=[];self.temps=[]
        try:
            video=self.video.isChecked();audio=self.audio.isChecked()
            if not(video or audio):raise ValueError("Select video or audio.")
            validate(self.project,video=video)
            ffmpeg=shutil.which('ffmpeg');ffprobe=shutil.which('ffprobe')
            if not ffmpeg or not ffprobe:raise ValueError('Install FFmpeg and FFprobe and add them to PATH.')
            name=self.name.text().strip()
            if not name or re.search(r'[<>:"/\\|?*\x00-\x1f]',name) or name.endswith(('.', ' ')):
                raise ValueError("Enter a valid file name without a path or extension.")
            if name.upper().split('.')[0] in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:
                raise ValueError("Choose a different file name.")
            if not self.folder.text().strip():raise ValueError("Choose an export folder.")
            folder=Path(self.folder.text().strip()).expanduser().resolve()
            o=self.options();requested=[]
            if video:requested.append(('video',o['format']))
            if audio:requested.append(('audio',o['audio_format']))
            self.targets=[folder/(name+'.'+ext) for mode,ext in requested]
            sources=list(self.project.get('clips',[]))+[i for _,i in layers(self.project) if i.get('path')]+self.project.get('media',[])
            protected={Path(c['path']).resolve() for c in sources if c.get('path')}
            protected.update(Path(path).resolve() for c in sources for k in ('path','cutout','preview_path') if (path:=c.get('bg_removal',{}).get(k)))
            if any(t.resolve() in protected for t in self.targets):raise ValueError("Choose a destination different from the source media.")
            exists=[str(t) for t in self.targets if t.exists()]
            if exists and QMessageBox.question(self,"Replace existing files?","\n".join(exists))!=QMessageBox.StandardButton.Yes:return
            folder.mkdir(parents=True,exist_ok=True)
            uid=uuid4().hex;self.temps=[folder/('.export-'+uid+'-'+mode+'.'+ext) for mode,ext in requested]
            self.job=folder/('.export-'+uid+'.json')
            optical=self.flow_quality.currentData() if video and o['fps']==60 and self.optical.isChecked() else False
            self.job.write_text(json.dumps(dict(project=self.project,outputs=[dict(mode=mode,path=str(path)) for (mode,_),path in zip(requested,self.temps)],
                ffmpeg=ffmpeg,ffprobe=ffprobe,optical=optical,options=o,preview_size=self.preview_size,fonts=list(LOADED_FONTS),
                use_render_cache=self.use_cache.isChecked(),render_cache_dir=str(self.cache_directory)),ensure_ascii=False),encoding='utf-8')
        except Exception as error:
            self.cleanup();QMessageBox.warning(self,"Export",str(error));return
        self.cancelled=False;self.encoder_label="";self.motion_label="";self.cache_label="";self.render_path_label="";self.err=self.buffer='';self.stage=1;self.stage_count=len(requested)
        self.progress.setValue(0);self.set_phase('rendering');self.status.setText("Preparing export…")
        worker=Path(__file__).resolve().parents[1]/'engine'/'export_worker.py'
        self.proc.start(sys.executable,[str(worker),str(self.job)])
    def read(self):
        self.buffer+=bytes(self.proc.readAllStandardOutput()).decode(errors='replace')
        while '\n' in self.buffer:
            line,self.buffer=self.buffer.split('\n',1);line=line.strip()
            if line.startswith('EXPORT_STAGE='):
                try:
                    ratio,mode=line.split('=',1)[1].split(':',1);self.stage,self.stage_count=map(int,ratio.split('/'))
                    self.status.setText(f"Exporting {mode} ({self.stage}/{self.stage_count})…")
                except ValueError:pass
            elif line.startswith("EXPORT_ENCODER="):
                self.encoder_label=line.split("=",1)[1]
                self.cache_label=""
                self.status.setText(f"Exporting video ({self.stage}/{self.stage_count})… | {self.encoder_label}")
            elif line.startswith("EXPORT_RENDER_PATH="):
                self.render_path_label=line.split("=",1)[1]
                self.status.setText(" | ".join(s for s in (f"Exporting video ({self.stage}/{self.stage_count})…",self.encoder_label,self.render_path_label,self.motion_label) if s))
            elif line.startswith("EXPORT_GPU_COLOR="):
                self.encoder_label+=" | "+line.split("=",1)[1]
                self.status.setText(" | ".join(s for s in (f"Exporting video ({self.stage}/{self.stage_count})…",self.encoder_label,self.render_path_label,self.motion_label) if s))
            elif line.startswith("EXPORT_MOTION="):
                self.motion_label=line.split("=",1)[1]
                self.status.setText(" | ".join(s for s in (f"Exporting video ({self.stage}/{self.stage_count})…",self.encoder_label,self.render_path_label,self.motion_label) if s))
            elif line.startswith("EXPORT_RETRY="):
                self.progress.setValue(int(100*(self.stage-1)/self.stage_count))
                self.status.setText(line.split("=",1)[1])
            elif line.startswith("EXPORT_CACHE="):
                try:
                    n,total=map(int,line.split("=",1)[1].split("/"))
                    if total:
                        self.cache_label=f"Reused cache: {n}/{total}"
                        self.status.setText(" | ".join(s for s in (f"Exporting video ({self.stage}/{self.stage_count})…",self.encoder_label,self.render_path_label,self.motion_label,self.cache_label) if s))
                except ValueError:pass
            elif line.startswith('out_time_us='):
                try:
                    frac=max(0,min(1,int(line.split('=')[1])/self.total))
                    n=int(100*(self.stage-1+frac)/self.stage_count)
                    self.progress.setValue(max(self.progress.value(),min(99,n)))
                except (ValueError,ZeroDivisionError):pass
    def errors(self):
        self.err=(self.err+bytes(self.proc.readAllStandardError()).decode(errors='replace'))[-5000:]
    def stop(self):
        if self.phase!='rendering':self.reject();return
        if self.cancelled:return
        self.cancelled=True;self.cancel.setEnabled(False);self.status.setText("Cancelling…")
        if self.proc.state()!=QProcess.ProcessState.NotRunning:
            pid=self.proc.processId()
            if os.name=='nt' and pid:
                try:subprocess.run(['taskkill','/PID',str(pid),'/T','/F'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=5)
                except (OSError,subprocess.TimeoutExpired):pass
                self.proc.kill()
            else:
                self.proc.terminate()
                QTimer.singleShot(2500,lambda:self.proc.kill() if self.phase=='rendering' and self.cancelled else None)
        else:self.export_finished(-1,QProcess.ExitStatus.CrashExit)
    def error(self,error):
        if error==QProcess.ProcessError.FailedToStart:self.export_finished(-1,QProcess.ExitStatus.CrashExit)
    def cleanup(self):
        for path in [self.job]+self.temps:
            if path:
                try:path.unlink(missing_ok=True)
                except OSError:pass
                if path in self.temps:
                    for folder in path.parent.glob(path.name+"-work-*"):
                        try:
                            if folder.is_dir() and not folder.is_symlink():shutil.rmtree(folder)
                        except OSError:pass
    def export_finished(self,code,status):
        if self.phase!='rendering':return
        self.read();self.errors()
        try:
            if not self.cancelled and code==0 and status==QProcess.ExitStatus.NormalExit:
                if not self.temps or any(not p.is_file() or not p.stat().st_size for p in self.temps):raise OSError("Export did not produce all requested files.")
                # Commit only after all requested encodes have completed.
                for temp,target in zip(self.temps,self.targets):os.replace(temp,target)
                self.cleanup();self.progress.setValue(100)
                self.status.setText("Export completed: "+", ".join(p.name for p in self.targets))
                self.set_phase('done');return
            self.status.setText("Cancelled" if self.cancelled else "Export failed: "+(self.err or self.proc.errorString()))
        except OSError as error:self.status.setText("Export failed: "+str(error))
        self.cleanup();self.set_phase('idle')
    def closeEvent(self,event):
        if self.phase=='rendering':self.stop();event.ignore()
        else:super().closeEvent(event)
    def reject(self):
        if self.phase=='rendering':self.stop()
        else:super().reject()
