"""Direct video editing dialog. Separate process isolates AI RAM usage and
keeps the main editor responsive. The previous editable Auto Edit is unchanged."""
from pathlib import Path
import os,sys,json,shutil,tempfile,subprocess,threading,time
from PySide6.QtCore import Qt,QUrl,QProcess,QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtMultimedia import QMediaPlayer,QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QDialog,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,
    QPushButton,QLineEdit,QComboBox,QSpinBox,QCheckBox,QFileDialog,QScrollArea,QProgressBar,
    QMessageBox,QFrame,QSlider,QTextEdit,QApplication)

STYLE='''
QDialog {background:#151515;color:#eee;}
QLabel {color:#eee;}
QFrame#editCard {background:#202020;border:1px solid #363636;border-radius:7px;}
QComboBox,QSpinBox,QLineEdit,QTextEdit {background:#292929;color:#eee;border:1px solid #454545;border-radius:4px;padding:5px;}
QPushButton {background:#2d2d2d;color:#eee;border:1px solid #444;border-radius:5px;padding:6px 10px;}
QPushButton:hover {background:#444;}
QPushButton:disabled {color:#888;background:#282828;}
QPushButton#primary {background:#deb13b;color:#111;border:0;font-weight:bold;padding:10px 16px;}
QPushButton#primary:disabled {background:#494949;color:#aaa;}
QProgressBar {background:#303030;color:#eee;text-align:center;border:0;border-radius:4px;min-height:17px;}
QProgressBar::chunk {background:#deb13b;border-radius:4px;}
QScrollArea {border:0;background:transparent;}
'''

def clock(ms):
    ms=max(0,int(ms));s,ms=divmod(ms,1000);m,s=divmod(s,60);h,m=divmod(m,60)
    return f'{h:02}:{m:02}:{s:02}.{ms:03}'

def time_value(text):
    parts=text.strip().split(':')
    if not 1<=len(parts)<=3:raise ValueError('Invalid time: '+text)
    import math
    ns=[float(p) for p in parts]
    if not all(math.isfinite(n) and n>=0 for n in ns):raise ValueError('Invalid time: '+text)
    return sum(n*60**i for i,n in enumerate(reversed(ns)))

class BadassEditDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent);self.setWindowTitle('Badass Auto Edit');self.resize(790,710);self.setMinimumSize(550,450);self.setStyleSheet(STYLE)
        self.root_path=Path(__file__).resolve().parents[1];self.process=None;self.jobdir=None;self.cancel_path=None;self.cancelled=False;self.plan_only=False;self.output_path=None;self.rendered=None;self.buffer=b'';self.error='';self.diagnostics='';self.last_result=False;self.mask_warnings=[];self.stop_at=None;self.stop_phase=0;self.kill_helpers=[]
        self.worker_timer=QTimer(self);self.worker_timer.setInterval(150);self.worker_timer.timeout.connect(self.poll_worker)
        root=QVBoxLayout(self);root.setContentsMargins(16,13,16,13);root.setSpacing(8)
        heading=QLabel('Badass Auto Edit');heading.setStyleSheet('font-size:22px;font-weight:700;');root.addWidget(heading)
        desc=QLabel('Choose a source range and music. Automatically cut on beats, add cinematic styling and moving character-behind-text shots.');desc.setWordWrap(True);desc.setStyleSheet('color:#aaa;');root.addWidget(desc)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);root.addWidget(scroll,1)
        self.controls=QWidget();scroll.setWidget(self.controls);body=QVBoxLayout(self.controls);body.setContentsMargins(0,0,5,0);body.setSpacing(10)
        media=QFrame();media.setObjectName('editCard');m=QVBoxLayout(media);body.addWidget(media)
        self.clip=QLineEdit();self.clip.setReadOnly(True);self.clip.setPlaceholderText('Choose source video / episode');m.addLayout(self.file_row(self.clip,'Choose video',self.choose_clip))
        self.preview=QVideoWidget();self.preview.setMinimumHeight(160);self.preview.setMaximumHeight(220);self.preview.setStyleSheet('background:#080808;');m.addWidget(self.preview)
        self.player=QMediaPlayer(self);self.audio=QAudioOutput(self);self.audio.setVolume(.35);self.player.setAudioOutput(self.audio);self.player.setVideoOutput(self.preview)
        playrow=QHBoxLayout();self.play=QPushButton('Play');self.play.clicked.connect(self.play_pause);playrow.addWidget(self.play)
        self.seek=QSlider(Qt.Orientation.Horizontal);self.seek.setRange(0,0);self.seek.sliderMoved.connect(self.player.setPosition);playrow.addWidget(self.seek,1)
        self.position=QLabel('00:00:00.000 / 00:00:00.000');playrow.addWidget(self.position);m.addLayout(playrow)
        self.player.positionChanged.connect(self.update_position);self.player.durationChanged.connect(self.update_duration);self.player.playbackStateChanged.connect(self.play_state)
        self.player.errorOccurred.connect(self.preview_error)
        self.preview_note=QLabel('Preview the clip, scrub and mark the exact section to edit.');self.preview_note.setStyleSheet('color:#b1b1b1;');self.preview_note.setWordWrap(True);m.addWidget(self.preview_note)
        range_row=QHBoxLayout();self.start=QLineEdit('00:00:00.000');self.end=QLineEdit();self.end.setPlaceholderText('End of video');self.start.setToolTip('First allowed source timestamp; seconds or HH:MM:SS.mmm.');self.end.setToolTip('Last allowed source timestamp. Blank = end of file.')
        for name,field,fun in [('Mark start',self.start,self.mark_start),('Mark end',self.end,self.mark_end)]:
            b=QPushButton(name);b.clicked.connect(fun);range_row.addWidget(b);range_row.addWidget(field,1)
        m.addLayout(range_row)
        self.song=QLineEdit();self.song.setReadOnly(True);self.song.setPlaceholderText('Optional local song / music');row=self.file_row(self.song,'Choose song',self.choose_song);clear=QPushButton('Clear');clear.clicked.connect(self.clear_song);row.addWidget(clear);m.addLayout(row)
        settings=QFrame();settings.setObjectName('editCard');f=QFormLayout(settings);f.setSpacing(7);body.addWidget(settings)
        self.mood=self.combo([('Badass / Fight','fight'),('Comedy / Reaction','comedy'),('Sad / Cinematic','sad')]);f.addRow('Edit type',self.mood)
        self.duration=self.spin(1,60,20,' s');f.addRow('Output duration',self.duration)
        self.hook=self.combo([('Start exactly at marked time','start'),('Find strongest opening in selected range','best')]);f.addRow('Opening shot',self.hook)
        self.order=self.combo([('Keep story order','chronological'),('Remix best shots / non-repeating','montage')]);f.addRow('Source order',self.order)
        self.pacing=self.combo([('Smart pacing / beat sync','auto'),('Every detected beat','every'),('Every second beat','two')]);f.addRow('Auto cuts',self.pacing)
        self.song_start=QLineEdit('auto');self.song_start.setToolTip('Enter auto to find an energetic section, or type exact music start time.');f.addRow('Song start',self.song_start)
        self.song_volume=self.spin(0,200,100,'%');f.addRow('Music volume',self.song_volume)
        self.original_volume=self.spin(0,200,100,'%');f.addRow('Original clip audio',self.original_volume)
        self.effects=self.combo([('Cinematic • color + speed + impact shake','pro'),('Clean • cuts + light grading','clean')]);f.addRow('Effects',self.effects)
        self.words=QLineEdit('POWER | FOCUS | RISE');self.words.setToolTip('Separate phrases using |. Without |, each word is a separate title.');f.addRow('Your text',self.words)
        self.text_mode=self.combo([('AI • text behind moving character','behind'),('Front titles • no AI model','front'),('No text','none')]);f.addRow('Text style',self.text_mode)
        self.model=self.combo([('Fast / light AI (U2NetP)','u2netp'),('Anime quality (ISNet Anime)','isnet-anime'),('Realistic quality (ISNet General)','isnet-general-use')]);f.addRow('AI model',self.model)
        self.mask=self.combo([('Fast • update mask every 6 frames',6),('Balanced • every 3 frames',3),('Quality • every frame (slow)',1)]);f.addRow('AI mask quality',self.mask)
        self.mask_fallback=self.combo([('Use front text and continue','front'),('Keep video, skip text when AI misses','skip')]);self.mask_fallback.setToolTip('If no subject can be separated, continue rendering instead of stopping. Valid masks still place text behind the character.');f.addRow('If AI misses subject',self.mask_fallback)
        setup=QPushButton('AI setup / model help');setup.clicked.connect(self.setup_help);f.addRow('',setup)
        self.text_mode.currentIndexChanged.connect(self.text_changed);self.text_changed()
        self.ratio=self.combo([('9:16 • Shorts','9:16'),('16:9 • Landscape','16:9'),('1:1 • Square','1:1'),('4:5 • Portrait','4:5')]);f.addRow('Aspect ratio',self.ratio)
        self.framing=self.combo([('Fill • crop center','fill'),('Fit • retain whole image','fit')]);f.addRow('Framing',self.framing)
        self.resolution=self.combo([('720p • low memory (recommended)',720),('1080p • Full HD',1080),('480p • quick test',480)]);f.addRow('Resolution',self.resolution)
        self.fps=self.combo([('24 FPS • faster',24),('30 FPS • smooth',30),('60 FPS • slowest',60)]);self.fps.setCurrentIndex(1);f.addRow('Frame rate',self.fps)
        self.preset=self.combo([('Very fast • quality / speed','veryfast'),('Ultra fast • bigger file','ultrafast'),('Fast • better compression','fast')]);f.addRow('Encoder',self.preset)
        self.output=QLineEdit(str(Path.home()/'Desktop'/'badass_edit.mp4'));f.addRow('Save to',self.file_row(self.output,'Browse',self.choose_output))
        self.rights=QLabel('Use footage and music you own or are permitted to use. AI editing does not prevent copyright claims.');self.rights.setWordWrap(True);self.rights.setStyleSheet('color:#aaa;');body.addWidget(self.rights)
        self.plan=QTextEdit();self.plan.setReadOnly(True);self.plan.setMinimumHeight(110);self.plan.setPlaceholderText('Analyze cuts to see selected source times, shot lengths, speed and text.');body.addWidget(self.plan)
        self.progress=QProgressBar();self.progress.setRange(0,100);root.addWidget(self.progress)
        self.status=QLabel('Ready. Choose a video.');self.status.setWordWrap(True);root.addWidget(self.status)
        buttons=QHBoxLayout();self.close_btn=QPushButton('Close');self.close_btn.clicked.connect(self.reject);buttons.addWidget(self.close_btn)
        self.open_btn=QPushButton('Open video');self.open_btn.setEnabled(False);self.open_btn.clicked.connect(self.open_video);buttons.addWidget(self.open_btn)
        buttons.addStretch();self.cancel_btn=QPushButton('Cancel');self.cancel_btn.clicked.connect(self.cancel_job);self.cancel_btn.setEnabled(False);buttons.addWidget(self.cancel_btn)
        self.analyze_btn=QPushButton('Analyze cuts');self.analyze_btn.clicked.connect(lambda:self.start_job(True));buttons.addWidget(self.analyze_btn)
        self.render_btn=QPushButton('Export Auto Edit');self.render_btn.setObjectName('primary');self.render_btn.clicked.connect(lambda:self.start_job(False));buttons.addWidget(self.render_btn);root.addLayout(buttons)

    def combo(self,options):
        c=QComboBox()
        for label,data in options:c.addItem(label,data)
        return c
    def spin(self,lo,hi,value,suffix):
        s=QSpinBox();s.setRange(lo,hi);s.setValue(value);s.setSuffix(suffix);return s
    def file_row(self,field,label,fun):
        row=QHBoxLayout();row.addWidget(field,1);b=QPushButton(label);b.clicked.connect(fun);row.addWidget(b);return row
    def choose_clip(self):
        path,_=QFileDialog.getOpenFileName(self,'Choose source video','','Video (*.mp4 *.mov *.mkv *.avi *.webm *.m4v);;All files (*)')
        if not path:return
        self.player.stop();self.clip.setText(path);self.start.setText('00:00:00.000');self.end.clear();self.player.setSource(QUrl.fromLocalFile(path));self.player.pause();self.seek.setValue(0)
        self.preview_note.setText('Scrub the source and mark start/end. Time fields can also be typed manually.');self.output.setText(str(Path(path).with_name(Path(path).stem+'_badass.mp4')));self.status.setText('Choose a song and edit settings, or analyze cuts.')
    def choose_song(self):
        path,_=QFileDialog.getOpenFileName(self,'Choose your music','','Audio or video (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.mp4 *.mkv);;All files (*)')
        if path:self.song.setText(path);self.original_volume.setValue(0)
    def clear_song(self):self.song.clear();self.original_volume.setValue(100)
    def choose_output(self):
        path,_=QFileDialog.getSaveFileName(self,'Save Auto Edit',self.output.text(),'MP4 video (*.mp4)')
        if path:self.output.setText(path if path.lower().endswith('.mp4') else path+'.mp4')
    def play_pause(self):
        if not self.clip.text():self.choose_clip();return
        if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:self.player.pause()
        else:self.player.play()
    def play_state(self,state):self.play.setText('Pause' if state==QMediaPlayer.PlaybackState.PlayingState else 'Play')
    def update_position(self,pos):
        if not self.seek.isSliderDown():self.seek.setValue(pos)
        self.position.setText(clock(pos)+' / '+clock(self.player.duration()))
    def update_duration(self,dur):
        self.seek.setRange(0,max(0,int(dur)))
        if dur>0 and not self.end.text().strip():self.end.setText(clock(dur))
        self.update_position(self.player.position())
    def preview_error(self,*_):self.preview_note.setText('Source preview could not play this codec. You can still type exact start/end times; FFmpeg handles export.')
    def mark_start(self):self.start.setText(clock(self.player.position()))
    def mark_end(self):self.end.setText(clock(self.player.position()))
    def text_changed(self):
        mode=self.text_mode.currentData();self.model.setEnabled(mode=='behind');self.mask.setEnabled(mode=='behind');self.mask_fallback.setEnabled(mode=='behind');self.words.setEnabled(mode!='none')
    def python_path(self,need_ai):
        if need_ai:
            p=self.root_path/'.bg-venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
            if p.is_file():return str(p)
        return sys.executable
    def setup_help(self):
        exe=self.python_path(True);cmd=f'"{exe}" -m pip install "rembg[cpu]" pillow numpy opencv-python-headless'
        box=QMessageBox(self);box.setWindowTitle('Local AI setup');box.setText('AI behind-text uses rembg. If the editor already has a working background remover, its .bg-venv is reused. Otherwise install the runtime once. Models download on first use; Front text requires no AI model.');box.setInformativeText(cmd+'\n\nFast: U2NetP. Anime: ISNet Anime (slower). On 4 GB RAM, choose 720p or 480p and fast masks.');copy=box.addButton('Copy install command',QMessageBox.ButtonRole.ActionRole);box.addButton('Close',QMessageBox.ButtonRole.RejectRole);box.exec()
        if box.clickedButton()==copy:QApplication.clipboard().setText(cmd)
    def set_busy(self,busy):
        self.controls.setEnabled(not busy);self.analyze_btn.setEnabled(not busy);self.render_btn.setEnabled(not busy);self.close_btn.setEnabled(not busy);self.cancel_btn.setEnabled(busy)
        self.open_btn.setEnabled(not busy and self.rendered is not None and Path(self.rendered).is_file())
        if not busy:self.cancel_btn.setText('Cancel');self.text_changed()
    def start_job(self,plan_only):
        if self.process is not None:return
        try:
            if not Path(self.clip.text()).is_file():raise ValueError('Choose a source video first.')
            if self.song.text() and not Path(self.song.text()).is_file():raise ValueError('Choose a valid music file.')
            begin=time_value(self.start.text());end=self.end.text().strip()
            if end and time_value(end)-begin<.5:raise ValueError('Mark at least 0.5 seconds between start and end.')
            if str(self.song_start.text()).strip().lower()!='auto':time_value(self.song_start.text())
            if not self.output.text().strip():raise ValueError('Choose a save path.')
            out=Path(self.output.text()).expanduser().resolve()
            if out.suffix.lower()!='.mp4':raise ValueError('Save as an MP4 file.')
            if any(out==Path(p).resolve() for p in (self.clip.text(),self.song.text()) if p):raise ValueError('Save to a different file than your original media.')
            overwrite=False
            if out.exists() and not plan_only:
                overwrite=QMessageBox.question(self,'Replace file?',f'{out.name} already exists. Replace it?')==QMessageBox.StandardButton.Yes
                if not overwrite:return
            if plan_only:self.jobdir=Path(tempfile.mkdtemp(prefix='badass_plan_'))
            else:
                out.parent.mkdir(parents=True,exist_ok=True);self.jobdir=Path(tempfile.mkdtemp(prefix='.badass_job_',dir=out.parent))
            self.cancel_path=self.jobdir/'cancel.flag';self.plan_only=plan_only;self.output_path=out;self.buffer=b'';self.error='';self.diagnostics='';self.last_result=False;self.cancelled=False;self.mask_warnings=[];self.stop_at=None;self.stop_phase=0;self.rendered=None
            self.status.setToolTip('')
            argv=[str(self.root_path/'edit_clean.py'),self.clip.text()]
            if self.song.text():argv.append(self.song.text())
            pairs={'start':self.start.text(),'duration':self.duration.value(),'hook':self.hook.currentData(),'order':self.order.currentData(),'mood':self.mood.currentData(),'pacing':self.pacing.currentData(),'song-start':self.song_start.text().strip() or 'auto','song-volume':self.song_volume.value(),'original-volume':self.original_volume.value(),'effects':self.effects.currentData(),'words':self.words.text(),'text-mode':self.text_mode.currentData(),'model':self.model.currentData(),'mask-stride':self.mask.currentData(),'mask-fallback':self.mask_fallback.currentData(),'ratio':self.ratio.currentData(),'framing':self.framing.currentData(),'resolution':self.resolution.currentData(),'fps':self.fps.currentData(),'preset':self.preset.currentData(),'out':str(out),'work-dir':str(self.jobdir),'cancel-file':str(self.cancel_path)}
            if end:pairs['end']=end
            for k,v in pairs.items():argv.extend(['--'+k,str(v)])
            if overwrite:argv.append('--overwrite')
            if plan_only:argv.append('--plan-only')
            self.player.stop();self.progress.setValue(0);self.status.setText('Starting local analysis…');self.set_busy(True);self.plan.clear()
            p=QProcess(self);self.process=p;p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            p.readyReadStandardOutput.connect(lambda:self.read_output() if self.process is p else None)
            p.finished.connect(lambda code,state:self.finished(code,state) if self.process is p else None)
            p.errorOccurred.connect(lambda error:self.process_error(error) if self.process is p else None)
            p.setWorkingDirectory(str(self.root_path));p.start(self.python_path(not plan_only and self.text_mode.currentData()=='behind'),argv)
            if self.process is p:self.worker_timer.start()
        except Exception as e:
            self.cleanup();self.set_busy(False);QMessageBox.warning(self,'Auto Edit',str(e))
    def read_output(self):
        if self.process is None:return
        self.buffer+=bytes(self.process.readAllStandardOutput())
        while b'\n' in self.buffer:
            line,self.buffer=self.buffer.split(b'\n',1);self.read_line(line)
    def read_line(self,line):
        line=line.decode('utf8','replace').strip()
        if not line.startswith('EDIT '):
            self.diagnostics=(self.diagnostics+'\n'+line)[-5000:]
            if 'download' in line.lower() and not self.cancelled:self.status.setText('Downloading the AI model (first run only)…')
            return
        try: data=json.loads(line[5:])
        except json.JSONDecodeError:return
        if not self.cancelled:
            self.status.setText(data.get('message',''))
            if not data.get('error'):self.progress.setValue(min(99,max(self.progress.value(),int(data.get('progress',0)))))
        if data.get('error'):self.error=data['error']
        if data.get('plan'):
            self.show_plan(data['plan'])
            if self.plan_only:self.mark_result_ready()
        if data.get('warning'):
            self.mask_warnings.append(data['warning'])
            self.plan.append('Note: '+data['warning'])
        if data.get('output'):
            result=Path(data['output']).resolve()
            if result==self.output_path and result.is_file():
                self.rendered=str(result);self.mark_result_ready()
    def mark_result_ready(self):
        self.last_result=True
        self.cancel_btn.setEnabled(False)
        if not self.cancelled:
            self.status.setText('Result saved. Closing worker…' if not self.plan_only else 'Cut plan ready. Closing worker…')
            self.progress.setValue(99)
        # A success message can be emitted before Python has exited.
        # Never let a native-library shutdown hold the dialog indefinitely.
        if self.stop_at is None:self.stop_at=time.monotonic();self.stop_phase=0
    def show_plan(self,p):
        rows=[f'{p["width"]} × {p["height"]} • {p["duration"]:.2f}s • {len(p["shots"])} shots • '+(f'~{p["bpm"]} BPM' if p['bpm'] else 'preset pacing'),f'Selected: {clock(p["source_start"]*1000)} – {clock(p["source_end"]*1000)} | Song start: {clock(p["song_start"]*1000)}']
        for n,s in enumerate(p['shots'],1):
            rows.append(f'{n:02d}. {clock(s["start"]*1000)} → {clock(s["end"]*1000)} | {s["frames"]/p["fps"]:.2f}s | {s["speed"]:.2f}×'+(' | '+s['text'] if s.get('text') else ''))
        rows.extend('Note: '+x for x in p['notices']);self.plan.setPlainText('\n'.join(rows))
    def cancel_job(self):
        p=self.process
        if p is None:return
        if self.last_result:
            # Output was atomically saved already. Finish cleanup, do not
            # claim we cancelled or delete the completed video.
            if self.stop_at is None:self.stop_at=time.monotonic();self.stop_phase=0
            self.force_stop(p,hard=True);return
        if self.cancelled:
            self.force_stop(p,hard=True);return
        self.cancelled=True;self.status.setText('Cancelling…');self.cancel_btn.setEnabled(False)
        if self.cancel_path:
            try:self.cancel_path.touch()
            except OSError:pass  # external termination handles this case
        self.stop_at=time.monotonic();self.stop_phase=0
        self.poll_worker()
    def force_stop(self,p,hard=False):
        if p is not self.process:return
        if p.state()==QProcess.ProcessState.NotRunning:
            self.finished(p.exitCode(),p.exitStatus());return
        pid=int(p.processId())
        if os.name=='nt' and pid>0 and not hard:
            # Target only this job's process tree, not every python/ffmpeg
            # instance. Allow taskkill to enumerate children before killing
            # the QProcess handle as a second independent fallback.
            try:
                exe=str(Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'taskkill.exe')
                self.kill_helpers.append(subprocess.Popen([exe,'/PID',str(pid),'/T','/F'],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
            except OSError:p.kill()
        else:p.kill()
    def poll_worker(self):
        self.kill_helpers=[k for k in self.kill_helpers if k.poll() is None]
        p=self.process
        if p is None:self.worker_timer.stop();return
        # QProcess's NotRunning transition is also observed directly; do
        # not rely exclusively on its finished signal.
        if p.state()==QProcess.ProcessState.NotRunning:
            self.finished(p.exitCode(),p.exitStatus());return
        if self.stop_at is None:return
        elapsed=time.monotonic()-self.stop_at
        if self.stop_phase==0 and elapsed>=1.0:
            self.stop_phase=1;self.force_stop(p)
        elif self.stop_phase==1 and elapsed>=1.8:
            self.stop_phase=2;self.force_stop(p,hard=True)
        elif self.stop_phase==2 and elapsed>=3.2:
            self.stop_phase=3;self.force_stop(p,hard=True)
        elif self.stop_phase>=3 and elapsed>=5:
            # Don't falsely display Cancelled if the OS has not ended it.
            # Keep a retry button and clearly report the exceptional state.
            self.status.setText('Worker has not exited yet. Retry force stop.')
            self.cancel_btn.setText('Force stop');self.cancel_btn.setEnabled(True)
    def process_error(self,err):
        if self.process is None:return
        if err==QProcess.ProcessError.FailedToStart:
            self.error='Could not start Python worker: '+self.process.errorString();self.finished(-1,None)
    def cleanup(self):
        folder=self.jobdir
        self.jobdir=None;self.cancel_path=None
        if folder is None:return
        # Temp files on Windows may still be releasing file handles. Keep
        # the cancel flag alive briefly and retry removal off the UI thread.
        was_cancelled=self.cancelled
        def remove_job():
            if was_cancelled:time.sleep(1.4)
            for _ in range(5):
                try:shutil.rmtree(folder);return
                except FileNotFoundError:return
                except OSError:time.sleep(.5)
        threading.Thread(target=remove_job,daemon=True,name='auto-edit-cleanup').start()
    def finished(self,code,_status):
        p=self.process
        if p is None:return
        self.read_output()
        if self.buffer:self.read_line(self.buffer);self.buffer=b''
        self.process=None;self.stop_at=None;self.worker_timer.stop();p.deleteLater()
        self.cleanup();self.set_busy(False)
        # Final output event is emitted only after an atomic MP4 commit.
        # A forced shutdown after that event doesn't invalidate the result.
        completed=self.last_result and (self.plan_only or (self.rendered is not None and Path(self.rendered).is_file()))
        if completed:
            self.progress.setValue(100)
            if self.plan_only:self.status.setText('Cut plan ready. Export when satisfied.')
            elif self.mask_warnings:self.status.setText(f'Export complete • AI fallback used in {len(self.mask_warnings)} shot(s). See cut plan for details.');self.status.setToolTip('\n'.join(self.mask_warnings))
            else:self.status.setText('Export complete. Open video to watch your edit.')
            return
        if self.cancelled or code==130:
            self.status.setText('Cancelled. Original media unchanged.');self.progress.setValue(0);return
        msg=self.error or self.diagnostics.strip()[-1800:] or 'Worker exited unexpectedly.'
        self.status.setText('Auto Edit failed: '+msg);QMessageBox.critical(self,'Auto Edit failed',msg)
    def open_video(self):
        if self.rendered and Path(self.rendered).is_file():QDesktopServices.openUrl(QUrl.fromLocalFile(self.rendered))
    def reject(self):
        if self.process:
            if QMessageBox.question(self,'Cancel Auto Edit?','The edit is still running. Cancel it?')==QMessageBox.StandardButton.Yes:self.cancel_job()
            return
        self.player.stop();super().reject()
    def closeEvent(self,event):
        if self.process:event.ignore();self.reject()
        else:self.player.stop();event.accept()
