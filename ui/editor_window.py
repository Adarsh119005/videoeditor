import json
from pathlib import Path
from PySide6.QtCore import Qt,Signal,QTimer,QUrl,QSize,QMimeData
from PySide6.QtWidgets import (QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QSplitter,QLabel,QPushButton,QLineEdit,QMessageBox,QFileDialog,QListWidget,QSlider)
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtGui import QDrag
from widgets.icons import get_icon
from theme import ACCENT
from config import AUTOSAVE_INTERVAL
from core.editing import duration,locate,append_clip,split
from engine.playback import Playback
from widgets.timeline import Timeline

class MediaList(QListWidget):
    def startDrag(self, actions):
        if self.currentRow()<0:return
        mime=QMimeData();mime.setData('application/x-editor-media',str(self.currentRow()).encode());drag=QDrag(self);drag.setMimeData(mime);drag.exec(Qt.CopyAction)

class EditorWindow(QMainWindow):
    returnHome=Signal()
    def __init__(self,manager,project):
        super().__init__();self.manager=manager;self.project=project;self._last_saved=self.snapshot();self._closing=False
        self.setWindowTitle(project['name']);self.resize(1200,750)
        root=QWidget();self.setCentralWidget(root);main=QVBoxLayout(root)
        bar=QHBoxLayout();main.addLayout(bar)
        back=QPushButton('← Home');back.clicked.connect(self.close);bar.addWidget(back)
        self.name=QLineEdit(project['name']);self.name.editingFinished.connect(self.rename);bar.addWidget(self.name);bar.addStretch()
        self.saved=QLabel('Saved');bar.addWidget(self.saved)
        self.engine=Playback(project,self)
        self.probe=QMediaPlayer(self);self.probe.mediaStatusChanged.connect(self.probe_status);self.probe.errorOccurred.connect(self.probe_error);self.queue=[];self.current=None
        vertical=QSplitter(Qt.Vertical);main.addWidget(vertical,1);top=QSplitter(Qt.Horizontal);vertical.addWidget(top)
        media=QWidget();ml=QVBoxLayout(media);ml.addWidget(QLabel('MEDIA'))
        imp=QPushButton('＋ Import videos');imp.clicked.connect(self.import_media);ml.addWidget(imp)
        self.library=MediaList();self.library.setDragEnabled(True);ml.addWidget(self.library,1)
        add=QPushButton('Add to timeline');add.clicked.connect(self.add_clip);ml.addWidget(add);self.library.itemDoubleClicked.connect(lambda _:self.add_clip());top.addWidget(media)
        preview=QWidget();pl=QVBoxLayout(preview);pl.addWidget(QLabel('PREVIEW'));pl.addWidget(self.engine.widget,1)
        controls=QHBoxLayout();pl.addLayout(controls)
        self.time=QLabel('00:00');controls.addWidget(self.time);controls.addStretch()
        self.play=self.icon_button('play','Play / Pause',self.engine.toggle);self.play.setShortcut('Space');controls.addWidget(self.play);controls.addStretch()
        self.engine.player.playbackStateChanged.connect(self.update_play_icon)
        vol=QSlider(Qt.Horizontal);vol.setRange(0,100);vol.setValue(70);vol.setFixedWidth(80);vol.valueChanged.connect(lambda v:self.engine.audio.setVolume(v/100));controls.addWidget(vol)
        top.addWidget(preview);top.setSizes([230,850]);top.setStretchFactor(1,1)
        bottom=QWidget();bl=QVBoxLayout(bottom);vertical.addWidget(bottom);vertical.setSizes([480,220])
        tools=QHBoxLayout();bl.addLayout(tools)
        for icon,label,fn in [('split','Split',self.split_clip),('trim_left','Trim left',lambda:self.trim(True)),('trim_right','Trim right',lambda:self.trim(False)),('delete','Delete clip',self.delete_clip)]:
            button=self.icon_button(icon,label,fn);tools.addWidget(button)
            if icon=='split':button.setShortcut('Ctrl+B')
        tools.addStretch();tools.addWidget(QLabel('Zoom'));zoom=QSlider(Qt.Horizontal);zoom.setRange(10,300);zoom.setValue(60);zoom.setFixedWidth(120);tools.addWidget(zoom)
        self.timeline=Timeline(project);bl.addWidget(self.timeline,1);zoom.valueChanged.connect(self.timeline.set_zoom)
        self.timeline.seekRequested.connect(lambda t:self.engine.seek(t,False));self.timeline.editRequested.connect(self.timeline_edit);self.timeline.mediaDropped.connect(self.drop_media)
        self.engine.changed.connect(self.on_time);self.engine.error.connect(lambda s:self.saved.setText('Playback: '+s))
        self.refresh_library();self.engine.seek(int(project.get('playhead',0)*1000),False)
        self.timer=QTimer(self);self.timer.setInterval(AUTOSAVE_INTERVAL);self.timer.timeout.connect(self.save);self.timer.start()
    def icon_button(self,name,tooltip,callback):
        b=QPushButton();b.setObjectName('iconButton');b.setIcon(get_icon(name));b.setIconSize(QSize(18,18));b.setFixedSize(32,32);b.setToolTip(tooltip);b.clicked.connect(callback);return b
    def update_play_icon(self,state):
        self.play.setIcon(get_icon('pause' if state==QMediaPlayer.PlaybackState.PlayingState else 'play',ACCENT))
    def insertion_index(self,t):
        start=0
        for i,c in enumerate(self.project['clips']):
            length=c['out']-c['in']
            if t<start+length/2:return i
            start+=length
        return len(self.project['clips'])
    def drop_media(self,i,t):
        if not 0<=i<len(self.project['media']):return
        self.engine.pause();index=self.insertion_index(t);append_clip(self.project,self.project['media'][i]);c=self.project['clips'].pop();self.project['clips'].insert(index,c);self.timeline.canvas.selection=c['id'];self.edited(sum(x['out']-x['in'] for x in self.project['clips'][:index]))
    def timeline_edit(self,change):
        mode,i,delta,t=change;clips=self.project['clips']
        if not 0<=i<len(clips):return
        self.engine.pause();c=clips[i];start=sum(x['out']-x['in'] for x in clips[:i])
        if mode=='move':
            target=self.insertion_index(t);clips.pop(i);target-=int(target>i);clips.insert(target,c);start=sum(x['out']-x['in'] for x in clips[:target])
        elif mode=='left':c['in']=max(0,min(c['out']-100,c['in']+delta))
        elif mode=='right':
            limit=next((m['duration'] for m in self.project['media'] if m['path']==c['path']),c['out']);c['out']=max(c['in']+100,min(limit,c['out']+delta))
        self.edited(start)
    def import_media(self):
        paths,_=QFileDialog.getOpenFileNames(self,'Import videos','','Video (*.mp4 *.mov *.mkv *.avi *.webm *.m4v)')
        existing={m['path'] for m in self.project['media']}
        self.queue.extend(p for p in paths if p not in existing and p not in self.queue and p!=self.current)
        if self.current is None:self.next_probe()
    def next_probe(self):
        if not self.queue:self.current=None;return
        self.current=self.queue.pop(0);self.probe.setSource(QUrl.fromLocalFile(self.current))
    def probe_status(self,status):
        if self.current and status==QMediaPlayer.MediaStatus.LoadedMedia:
            d=self.probe.duration();path=self.current;self.current=None
            if d>0:self.project['media'].append(dict(path=path,name=Path(path).name,duration=d));self.refresh_library();self.save()
            else:self.saved.setText('Could not read duration')
            QTimer.singleShot(0,self.next_probe)
    def probe_error(self,error,message):
        if self.current:self.current=None;self.saved.setText('Import failed: '+message);QTimer.singleShot(0,self.next_probe)
    def refresh_library(self):
        self.library.clear();self.library.addItems([m['name'] for m in self.project['media']])
    def add_clip(self):
        i=self.library.currentRow()
        if i<0:return
        self.engine.pause();t=duration(self.project);append_clip(self.project,self.project['media'][i]);self.edited(t)
    def edited(self,t):
        self.engine.index=None;self.engine.seek(min(t,duration(self.project)),False);self.timeline.refresh();self.save()
    def split_clip(self):
        self.engine.pause();t=self.engine.t
        if split(self.project,t):self.edited(t)
    def trim(self,left):
        self.engine.pause();t=self.engine.t;hit=locate(self.project,t)
        if not hit:return
        i,c,start=hit;cut=c['in']+t-start
        if min(cut-c['in'],c['out']-cut)<100:return
        c['in' if left else 'out']=cut;self.edited(start if left else t)
    def delete_clip(self):
        self.engine.pause();clips=self.project['clips'];selected=self.timeline.canvas.selection
        i=next((i for i,c in enumerate(clips) if c['id']==selected),None)
        if i is None:
            hit=locate(self.project,self.engine.t)
            if not hit:return
            i=hit[0]
        start=sum(c['out']-c['in'] for c in clips[:i]);clips.pop(i);self.timeline.canvas.selection='';self.edited(start)
    def on_time(self,t):
        self.timeline.set_time(t);s=t//1000;self.time.setText(f'{s//60:02d}:{s%60:02d}');self.project['playhead']=t/1000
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
        self.engine.pause();self.project['name']=self.name.text().strip() or self.project['name']
        if not self.save():event.ignore();QMessageBox.warning(self,'Save failed','Could not save project');return
        self.timer.stop();self.current=None;self.queue.clear();self.probe.stop();self.engine.player.stop();event.accept()
        if not self._closing:self._closing=True;self.returnHome.emit()
