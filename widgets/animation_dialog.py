"""Offline Animation Studio UI for the existing PySide6 editor."""
from pathlib import Path
import json, tempfile, time
from PySide6.QtCore import Qt, QThread, Signal, QTimer, QUrl
from PySide6.QtGui import QImage, QPixmap, QDesktopServices
from PySide6.QtWidgets import (QDialog,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QPushButton,
    QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QCheckBox,QFileDialog,QProgressBar,QMessageBox,
    QFrame,QPlainTextEdit,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QSlider,QSplitter,QScrollArea,QSizePolicy,QTabWidget)
from engine.animation_studio import (ACTIONS,EMOTIONS,LOCATIONS,CAMERAS,CHARACTERS,STYLES,RATIOS,PROPS,PROP_STATES,LIGHTING,MAX_SCENES,
    SceneRenderer,create_storyboard,canvas_size,render_animation,save_video,commit_animation_project,validate_settings,CancelToken,Cancelled)

STYLE="""
QDialog { background:#151515; color:#eee; }
QLabel { color:#e6e6e6; }
QTabWidget::pane {border:1px solid #383838;}
QTabBar::tab {background:#292929;color:#ddd;padding:7px 10px;}
QTabBar::tab:selected {background:#594820;color:#fff;}
QFrame#card { background:#202020; border:1px solid #383838; border-radius:7px; }
QComboBox,QLineEdit,QPlainTextEdit,QSpinBox,QDoubleSpinBox,QTableWidget {background:#292929;color:#eee;border:1px solid #454545;border-radius:4px;padding:4px;}
QHeaderView::section {background:#242424;color:#ddd;border:0;padding:6px;}
QTableWidget::item:selected {background:#544a2d;color:#fff;}
QPushButton {background:#2e2e2e;color:#eee;border:1px solid #454545;border-radius:5px;padding:7px 10px;}
QPushButton:hover {background:#444;}
QPushButton:disabled {color:#777;}
QPushButton#primary {background:#deb13b;color:#151515;border:0;font-weight:bold;padding:9px 14px;}
QPushButton#primary:disabled {background:#444;color:#999;}
QProgressBar {background:#303030;color:#fff;text-align:center;border:0;border-radius:4px;min-height:17px;}
QProgressBar::chunk {background:#deb13b;border-radius:4px;}
"""
SAMPLE='A boy walks into a kitchen. He picks up a toy. He examines the toy. He is surprised. He drops the toy. Then he laughs.'
HINDI_SAMPLE='एक लड़का रसोई में जाता है। वह एक खिलौना उठाता है। वह खिलौने को ध्यान से देखता है। अचानक वह चौंक जाता है। वह खिलौना गिरा देता है। फिर वह हँसता है।'

class AnimationWorker(QThread):
    progress=Signal(str,int)
    def __init__(self,scenes,settings,folder,parent=None):
        super().__init__(parent);self.scenes=scenes;self.settings=settings;self.folder=folder;self.token=CancelToken();self.result=None;self.error=None;self.cancelled=False
    def run(self):
        try:self.result=render_animation(self.scenes,self.settings,self.folder,self.progress.emit,self.token)
        except Cancelled:self.cancelled=True
        except Exception as e:self.error=str(e)
    def cancel(self):self.token.stop()

class AnimationStudioDialog(QDialog):
    def __init__(self,manager=None,parent=None):
        super().__init__(parent);self.manager=manager;self.project=None;self.result=None;self.worker=None;self.workdir=None;self._loading=False;self._renderer=None;self._preview_row=-1;self._playing=False;self._play_at=0.;self._closed=False
        self.setWindowTitle('AI Animation Studio • Offline');self.resize(1080,750);self.setMinimumSize(760,550);self.setStyleSheet(STYLE)
        root=QVBoxLayout(self);root.setContentsMargins(15,13,15,13);root.setSpacing(8)
        heading=QLabel('AI Animation Studio');heading.setStyleSheet('font-size:23px;font-weight:700;color:#f2e4b4;');root.addWidget(heading)
        subtitle=QLabel('Create original story cartoons from Hindi, Hinglish or English. 1–240 editable scenes, up to 10 minutes. Offline.');subtitle.setWordWrap(True);subtitle.setStyleSheet('color:#aaa;');root.addWidget(subtitle)
        self.controls=QWidget();root.addWidget(self.controls,1);body=QVBoxLayout(self.controls);body.setContentsMargins(0,0,0,0);body.setSpacing(8)
        split=QSplitter(Qt.Horizontal);body.addWidget(split,1)
        tabs=QTabWidget();split.addWidget(tabs)
        def tab_page(name):
            page=QFrame();page.setObjectName('card');layout=QVBoxLayout(page);layout.setContentsMargins(10,10,10,10);layout.setSpacing(7)
            scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame);scroll.setWidget(page);tabs.addTab(scroll,name)
            return page,layout
        left,l=tab_page('Story')
        row=QHBoxLayout();lab=QLabel('Story / script');lab.setStyleSheet('font-weight:700');row.addWidget(lab);row.addStretch()
        for name,fn in [('English',lambda:self.story.setPlainText(SAMPLE)),('Hindi',lambda:self.story.setPlainText(HINDI_SAMPLE)),('Load TXT',self.load_story)]:
            b=QPushButton(name);b.clicked.connect(fn);row.addWidget(b)
        l.addLayout(row)
        self.story=QPlainTextEdit();self.story.setPlaceholderText('Paste a Hindi, Hinglish or English story. Use full stops or new lines between events.');self.story.setMinimumHeight(95);l.addWidget(self.story)
        draftrow=QHBoxLayout();draftrow.addStretch()
        for label,fn in [('Save storyboard',self.save_storyboard),('Load storyboard',self.load_storyboard)]:
            b=QPushButton(label);b.clicked.connect(fn);draftrow.addWidget(b)
        l.addLayout(draftrow)
        design,dl=tab_page('Characters / scene');form=QFormLayout();form.setSpacing(5)
        self.name=QLineEdit('My Animation');form.addRow('Project name',self.name)
        self.style=self.combo(STYLES);form.addRow('Animation style',self.style)
        self.location=self.combo({'auto':'Auto from story',**LOCATIONS});form.addRow('Background',self.location)
        self.hero=self.combo({'auto':'Auto main character',**CHARACTERS});self.other=self.combo({'auto':'Auto supporting character',**CHARACTERS})
        actors=QHBoxLayout();actors.addWidget(self.hero,1);actors.addWidget(self.other,1);form.addRow('Characters',actors)
        self.duration=QSpinBox();self.duration.setRange(0,600);self.duration.setSpecialValueText('Auto');self.duration.setSuffix(' sec');self.duration.setValue(0);self.duration.setToolTip('Applies when Generate storyboard is clicked. A sufficiently detailed story is required.');form.addRow('Target seconds',self.duration)
        self.length_preset=self.combo({0:'Auto / custom',120:'2 minutes',180:'3 minutes',300:'5 minutes',600:'10 minutes'});self.length_preset.currentIndexChanged.connect(lambda *_:self.duration.setValue(int(self.length_preset.currentData())));form.addRow('Length preset',self.length_preset)
        dl.addLayout(form)
        custom=QFrame();c=QFormLayout(custom);c.setContentsMargins(0,0,0,0);c.setSpacing(4)
        self.background=self.file_row(c,'Custom background','Images (*.png *.jpg *.jpeg *.webp *.bmp)',self.background_chosen)
        self.hero_image=self.file_row(c,'Main character PNG','Images (*.png *.webp *.jpg *.jpeg)')
        self.other_image=self.file_row(c,'Second character PNG','Images (*.png *.webp *.jpg *.jpeg)')
        dl.addWidget(custom);dl.addStretch()
        self.generate=QPushButton('Generate storyboard');self.generate.setObjectName('primary');self.generate.clicked.connect(self.generate_storyboard)
        right=QFrame();right.setObjectName('card');r=QVBoxLayout(right);r.setContentsMargins(10,10,10,10);r.setSpacing(7);split.addWidget(right)
        previewhead=QHBoxLayout();lab=QLabel('Scene preview');lab.setStyleSheet('font-weight:700');previewhead.addWidget(lab);previewhead.addStretch();self.full_preview=QPushButton('Large preview');self.full_preview.clicked.connect(self.open_large_preview);previewhead.addWidget(self.full_preview);r.addLayout(previewhead)
        self.preview=QLabel('Generate storyboard to preview');self.preview.setAlignment(Qt.AlignCenter);self.preview.setMinimumHeight(110);self.preview.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding);self.preview.setStyleSheet('background:#101010;border:1px solid #363636;border-radius:5px;color:#777;');r.addWidget(self.preview,1)
        playrow=QHBoxLayout();self.play=QPushButton('▶ Play');self.play.clicked.connect(self.toggle_play);playrow.addWidget(self.play)
        self.scrub=QSlider(Qt.Horizontal);self.scrub.setRange(0,1000);self.scrub.valueChanged.connect(self.draw_preview);playrow.addWidget(self.scrub,1)
        self.time_label=QLabel('0.00 s');playrow.addWidget(self.time_label);r.addLayout(playrow)
        export,el=tab_page('Voice / export');ff=QFormLayout();ff.setSpacing(5)
        self.voice=self.combo({'none':'No narration','import':'Import voice / narration','tts':'Offline system text-to-speech'});ff.addRow('Voice',self.voice)
        self.voice_path=self.file_row(ff,'Narration file','Audio or video (*.wav *.mp3 *.m4a *.aac *.flac *.ogg *.opus *.mp4 *.mkv *.webm)')
        self.voice_language=self.combo({'auto':'Auto language','hi':'Hindi system voice','en':'English system voice'});ff.addRow('TTS language',self.voice_language)
        self.match=QCheckBox('Match scene timing to narration');self.match.setChecked(True);ff.addRow(self.match);self.match.setToolTip('When selected, narration length determines the final duration. Turn off for imported audio to use storyboard timing.')
        self.ratio=self.combo({'16:9':'16:9 • landscape','9:16':'9:16 • Shorts','1:1':'1:1 • square','4:5':'4:5 • portrait'});ff.addRow('Aspect ratio',self.ratio)
        self.resolution=self.combo({720:'720p • recommended',1080:'1080p • Full HD',2160:'4K • UHD'});self.fps=self.combo({15:'15 FPS • fast',24:'24 FPS',30:'30 FPS',60:'60 FPS • slow'});self.fps.setCurrentIndex(2)
        rr=QHBoxLayout();rr.addWidget(self.resolution);rr.addWidget(self.fps);ff.addRow('Resolution / FPS',rr)
        self.native=QCheckBox('Native 4K rendering (slow)');self.native.setToolTip('Default renders at up to 1080p, then upscales to 4K to save memory.');ff.addRow(self.native)
        self.captions=QCheckBox('Animated story captions');self.captions.setChecked(False);ff.addRow(self.captions)
        self.smooth=QCheckBox('Smooth cartoon line art (slower)');self.smooth.setChecked(True);ff.addRow(self.smooth)
        self.sound_effects=QCheckBox('Automatic action sound effects');self.sound_effects.setChecked(True);ff.addRow(self.sound_effects)
        el.addLayout(ff);el.addStretch();split.setSizes([530,530])
        table_title=QHBoxLayout();lab=QLabel('Storyboard');lab.setStyleSheet('font-weight:700;');table_title.addWidget(lab);table_title.addWidget(self.generate);table_title.addStretch()
        for name,fn in [('＋ Scene',self.add_scene),('Remove',self.remove_scene),('Move up',lambda:self.move_scene(-1)),('Move down',lambda:self.move_scene(1))]:
            b=QPushButton(name);b.clicked.connect(fn);table_title.addWidget(b)
        body.addLayout(table_title)
        self.table=QTableWidget(0,12);self.table.setHorizontalHeaderLabels(['Story text','Background','Action','Expression','Camera','Actors','Lead','Second','Seconds','Prop','Prop placement','Lighting'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows);self.table.setSelectionMode(QAbstractItemView.SingleSelection);self.table.setMinimumHeight(120);self.table.setMaximumHeight(180);self.table.verticalHeader().setDefaultSectionSize(36)
        hdr=self.table.horizontalHeader();hdr.setSectionResizeMode(0,QHeaderView.Interactive);self.table.setColumnWidth(0,250)
        for col in range(1,12):hdr.setSectionResizeMode(col,QHeaderView.ResizeToContents)
        body.addWidget(self.table,0)
        self.table.currentCellChanged.connect(self.select_scene);self.table.itemChanged.connect(self.edited)
        self.status=QLabel('Paste a story and generate the storyboard.');self.status.setWordWrap(True);root.addWidget(self.status)
        self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.setValue(0);root.addWidget(self.progress)
        footer=QHBoxLayout();self.close_btn=QPushButton('Close');self.close_btn.clicked.connect(self.close_or_cancel);footer.addWidget(self.close_btn);footer.addStretch()
        self.watch_btn=QPushButton('Watch animation');self.watch_btn.clicked.connect(self.watch);footer.addWidget(self.watch_btn)
        self.save_btn=QPushButton('Save MP4');self.save_btn.clicked.connect(self.save);footer.addWidget(self.save_btn)
        self.import_btn=QPushButton('Open in Editor');self.import_btn.clicked.connect(self.import_project);footer.addWidget(self.import_btn)
        self.render_btn=QPushButton('Render animation');self.render_btn.setObjectName('primary');self.render_btn.clicked.connect(self.start_render);footer.addWidget(self.render_btn);root.addLayout(footer)
        self.timer=QTimer(self);self.timer.setInterval(80);self.timer.timeout.connect(self.tick)
        self.voice.currentIndexChanged.connect(self.update_voice)
        for w in (self.style,self.ratio,self.resolution,self.fps,self.voice,self.voice_language):
            w.currentIndexChanged.connect(self.edited)
        for w in (self.native,self.captions,self.match,self.smooth,self.sound_effects):w.toggled.connect(self.edited)
        for w in (self.background,self.hero_image,self.other_image,self.voice_path):w.textChanged.connect(self.edited)
        self.story.textChanged.connect(self.story_changed);self.update_voice();self.update_buttons()
    @staticmethod
    def combo(items):
        c=QComboBox()
        for key,label in items.items():c.addItem(label,key)
        return c
    def file_row(self,form,label,filter,callback=None):
        row=QHBoxLayout();field=QLineEdit();field.setReadOnly(True);field.setPlaceholderText('Optional')
        row.addWidget(field,1);browse=QPushButton('Browse');clear=QPushButton('×');row.addWidget(browse);row.addWidget(clear)
        def choose():
            p,_=QFileDialog.getOpenFileName(self,'Choose '+label,'',filter+';;All files (*)')
            if p:field.setText(p);callback and callback()
        browse.clicked.connect(choose);clear.clicked.connect(field.clear);form.addRow(label,row)
        return field
    def background_chosen(self):
        self.location.setCurrentIndex(self.location.findData('custom'))
        if self.table.rowCount():
            self._loading=True
            for i in range(self.table.rowCount()):self.table.cellWidget(i,1).setCurrentIndex(self.table.cellWidget(i,1).findData('custom'))
            self._loading=False;self.edited()
    def load_story(self):
        p,_=QFileDialog.getOpenFileName(self,'Load story','','Text files (*.txt);;All files (*)')
        if p:
            try:self.story.setPlainText(Path(p).read_text(encoding='utf-8-sig'))
            except Exception as exc:QMessageBox.warning(self,'Story',str(exc))
    def story_changed(self):self.update_buttons()
    def generate_storyboard(self):
        try:
            scenes=create_storyboard(self.story.toPlainText(),self.style.currentData(),self.location.currentData(),self.hero.currentData(),self.other.currentData(),self.duration.value())
            self.set_scenes(scenes);self.status.setText(f'{len(scenes)} scenes • {sum(s["duration"] for s in scenes):.1f} s. Select any scene to preview or edit action, prop, camera and timing.')
        except Exception as exc:QMessageBox.warning(self,'Storyboard',str(exc))
    def set_scenes(self,scenes):
        self.stop_preview();self._loading=True;self.table.setRowCount(0)
        for i,s in enumerate(scenes):self._insert_row(i,s)
        self._loading=False
        if scenes:self.table.selectRow(0);self.table.setCurrentCell(0,0)
        self.edited()
    def _insert_row(self,i,s):
        self.table.insertRow(i);self.table.setItem(i,0,QTableWidgetItem(str(s['text'])))
        for col,key,choices in [(1,'location',LOCATIONS),(2,'action',ACTIONS),(3,'emotion',EMOTIONS),(4,'camera',CAMERAS),(5,'actors',{1:'1',2:'2'}),(6,'hero',CHARACTERS),(7,'other',CHARACTERS),(9,'prop',PROPS),(10,'prop_state',PROP_STATES),(11,'lighting',LIGHTING)]:
            widget=self.combo(choices);widget.setCurrentIndex(max(0,widget.findData(s.get(key))));self.table.setCellWidget(i,col,widget);widget.currentIndexChanged.connect(self.edited)
        dur=QDoubleSpinBox();dur.setRange(.35,120);dur.setDecimals(2);dur.setSingleStep(.25);dur.setValue(float(s['duration']));self.table.setCellWidget(i,8,dur);dur.valueChanged.connect(self.edited)
    def scene_at(self,i):
        s={'text':self.table.item(i,0).text(),'duration':self.table.cellWidget(i,8).value()}
        for col,key in [(1,'location'),(2,'action'),(3,'emotion'),(4,'camera'),(5,'actors'),(6,'hero'),(7,'other'),(9,'prop'),(10,'prop_state'),(11,'lighting')]:
            s[key]=self.table.cellWidget(i,col).currentData()
        return s
    def scenes(self):
        return [self.scene_at(i) for i in range(self.table.rowCount())]
    def save_storyboard(self):
        if not self.table.rowCount():
            QMessageBox.information(self,'Storyboard','Generate a storyboard first.');return
        dest,_=QFileDialog.getSaveFileName(self,'Save storyboard',str(Path.home()/'storyboard.json'),'Storyboard (*.json)')
        if not dest:return
        if not dest.lower().endswith('.json'):dest+='.json'
        try:
            info={'version':1,'story':self.story.toPlainText(),'name':self.name.text(),'scenes':self.scenes(),'settings':self.settings(),'target_seconds':self.duration.value()}
            Path(dest).write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf-8');self.status.setText('Storyboard saved.')
        except Exception as exc:QMessageBox.warning(self,'Storyboard',str(exc))
    def load_storyboard(self):
        src,_=QFileDialog.getOpenFileName(self,'Load storyboard','','Storyboard (*.json)')
        if not src:return
        try:
            info=json.loads(Path(src).read_text(encoding='utf-8'));ss=info['scenes'];sett=info['settings']
            if not isinstance(ss,list) or not 1<=len(ss)<=MAX_SCENES or sett.get('style') not in STYLES:raise ValueError('Invalid storyboard.')
            for sc in ss:
                if not str(sc.get('text','')).strip() or not .35<=float(sc['duration'])<=120:raise ValueError('Invalid scene.')
                for key,choices in [('location',LOCATIONS),('action',ACTIONS),('emotion',EMOTIONS),('camera',CAMERAS),('hero',CHARACTERS),('other',CHARACTERS)]:
                    if sc.get(key) not in choices:raise ValueError('Invalid scene '+key)
            self._loading=True
            try:
                self.story.setPlainText(str(info.get('story','')));self.name.setText(str(info.get('name','My Animation')))
                for widget,key in [(self.style,'style'),(self.ratio,'ratio'),(self.resolution,'resolution'),(self.fps,'fps'),(self.voice,'voice_mode'),(self.voice_language,'voice_language')]:
                    idx=widget.findData(sett.get(key))
                    if idx>=0:widget.setCurrentIndex(idx)
                for widget,key in [(self.background,'background'),(self.hero_image,'hero_image'),(self.other_image,'other_image'),(self.voice_path,'voice_path')]:widget.setText(str(sett.get(key,'')))
                for widget,key in [(self.match,'match_voice'),(self.native,'native'),(self.captions,'captions'),(self.smooth,'smooth'),(self.sound_effects,'sound_effects')]:widget.setChecked(bool(sett.get(key,key in ('smooth','sound_effects'))))
                self.duration.setValue(int(info.get('target_seconds',0)))
            finally:self._loading=False
            self.set_scenes(ss);self.status.setText(f'Loaded {len(ss)} scenes • {sum(float(s["duration"]) for s in ss):.1f}s. Re-select missing asset paths.')
        except Exception as exc:QMessageBox.warning(self,'Storyboard',str(exc))
    def add_scene(self):
        if self.table.rowCount()>=MAX_SCENES:return
        self._loading=True;i=self.table.rowCount()
        self._insert_row(i,{'text':'New scene','location':'park','action':'idle','emotion':'neutral','camera':'auto','actors':1,'hero':'boy','other':'friend','duration':3.,'prop':'none','prop_state':'none','lighting':'day'})
        self._loading=False;self.table.selectRow(i);self.table.setCurrentCell(i,0);self.edited()
    def remove_scene(self):
        i=self.table.currentRow()
        if i>=0:self.table.removeRow(i);self.edited()
    def move_scene(self,d):
        i=self.table.currentRow();ss=self.scenes()
        if i<0 or not 0<=i+d<len(ss):return
        ss[i],ss[i+d]=ss[i+d],ss[i];self.set_scenes(ss);self.table.selectRow(i+d);self.table.setCurrentCell(i+d,0)
    def settings(self):
        return {'style':self.style.currentData(),'ratio':self.ratio.currentData(),'resolution':self.resolution.currentData(),'fps':self.fps.currentData(),
            'background':self.background.text(),'hero_image':self.hero_image.text(),'other_image':self.other_image.text(),'voice_mode':self.voice.currentData(),'voice_path':self.voice_path.text(),
            'voice_language':self.voice_language.currentData(),'match_voice':self.match.isChecked(),'native':self.native.isChecked(),'captions':self.captions.isChecked(),'smooth':self.smooth.isChecked(),'sound_effects':self.sound_effects.isChecked(),'preset':'veryfast'}
    def update_voice(self,*_):
        mode=self.voice.currentData();self.voice_path.setEnabled(mode=='import');self.match.setEnabled(mode=='import');self.voice_language.setEnabled(mode=='tts')
    def edited(self,*_):
        if self._loading or self.worker:return
        if self.result is not None:
            self.result=None;self.status.setText('Settings changed. Render again to use the updated animation.')
        self._renderer=None;self._preview_row=-1;self.draw_preview();self.update_buttons()
    def update_buttons(self):
        idle=self.worker is None;ready=idle and self.result is not None
        self.generate.setEnabled(idle and bool(self.story.toPlainText().strip()));self.render_btn.setEnabled(idle and self.table.rowCount()>0)
        self.watch_btn.setEnabled(ready);self.save_btn.setEnabled(ready);self.import_btn.setEnabled(ready and self.manager is not None);self.play.setEnabled(idle and self.table.rowCount()>0);self.full_preview.setEnabled(idle and self.table.rowCount()>0)
    def select_scene(self,*_):
        if self._loading:return
        self.stop_preview();self._renderer=None;self._preview_row=-1;self.scrub.setValue(0);self.draw_preview()
    def draw_preview(self,*_):
        if self._loading:return
        i=self.table.currentRow()
        if i<0 or not self.table.rowCount():self.preview.setText('Generate storyboard to preview');return
        try:
            sc=self.scene_at(i);s=self.settings()
            if self._renderer is None or self._preview_row!=i:
                x,y=canvas_size(s['ratio'],720);factor=min(640/x,420/y);w=max(64,round(x*factor));h=max(64,round(y*factor))
                self._renderer=SceneRenderer(sc,w,h,s['style'],s['background'],s['hero_image'],s['other_image'],s['captions'],s['smooth']);self._preview_row=i
            t=sc['duration']*self.scrub.value()/1000
            im=self._renderer.frame(t);w,h=im.size;data=im.tobytes();image=QImage(data,w,h,w*3,QImage.Format_RGB888).copy()
            pix=QPixmap.fromImage(image);pix=pix.scaled(self.preview.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation);self.preview.setPixmap(pix)
            self.time_label.setText(f'{t:.2f}s / {sc["duration"]:.2f}s')
        except Exception as exc:self.preview.setText('Preview unavailable: '+str(exc))
    def open_large_preview(self):
        i=self.table.currentRow()
        if i<0:return
        self.stop_preview()
        try:
            sc=self.scene_at(i);s=self.settings();w,h=canvas_size(s['ratio'],720);scale=min(800/w,720/h)
            renderer=SceneRenderer(sc,max(64,round(w*scale)),max(64,round(h*scale)),s['style'],s['background'],s['hero_image'],s['other_image'],s['captions'],s['smooth'])
        except Exception as exc:QMessageBox.warning(self,'Scene preview',str(exc));return
        dlg=QDialog(self);dlg.setWindowTitle('Scene preview • '+sc['action']);dlg.resize(800,640)
        layout=QVBoxLayout(dlg);img=QLabel();img.setAlignment(Qt.AlignCenter);img.setMinimumSize(240,240);img.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding);layout.addWidget(img,1)
        row=QHBoxLayout();play=QPushButton('Play');slider=QSlider(Qt.Horizontal);slider.setRange(0,1000);label=QLabel();row.addWidget(play);row.addWidget(slider,1);row.addWidget(label);layout.addLayout(row)
        timer=QTimer(dlg);timer.setInterval(67);state={'start':0.}
        def draw(*_):
            t=sc['duration']*slider.value()/1000;im=renderer.frame(t);x,y=im.size
            q=QImage(im.tobytes(),x,y,x*3,QImage.Format_RGB888).copy();img.setPixmap(QPixmap.fromImage(q).scaled(img.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation));label.setText(f'{t:.2f} / {sc["duration"]:.2f}s')
        def step():
            pct=(time.monotonic()-state['start'])/sc['duration']
            if pct>=1:timer.stop();play.setText('Play');slider.setValue(1000)
            else:slider.setValue(round(pct*1000))
        def toggle():
            if timer.isActive():timer.stop();play.setText('Play')
            else:
                if slider.value()>=1000:slider.setValue(0)
                state['start']=time.monotonic()-slider.value()/1000*sc['duration'];timer.start();play.setText('Pause')
        slider.valueChanged.connect(draw);play.clicked.connect(toggle);timer.timeout.connect(step)
        QTimer.singleShot(0,draw);dlg.exec();timer.stop()
    def toggle_play(self):
        if self._playing:self.stop_preview();return
        if self.table.currentRow()<0:return
        self._playing=True;self._play_at=time.monotonic()-self.scrub.value()/1000*self.scene_at(self.table.currentRow())['duration'];self.play.setText('❚❚ Pause');self.timer.start()
    def tick(self):
        i=self.table.currentRow()
        if i<0:self.stop_preview();return
        duration=self.scene_at(i)['duration'];value=(time.monotonic()-self._play_at)/max(.1,duration)
        if value>=1:
            self.scrub.setValue(1000);self.stop_preview();return
        self.scrub.setValue(round(value*1000))
    def stop_preview(self):
        self._playing=False
        if hasattr(self,'timer'):self.timer.stop()
        if hasattr(self,'play'):self.play.setText('▶ Play')
    def start_render(self):
        if self.worker:return
        try:
            scenes=self.scenes();settings=self.settings();validate_settings(scenes,settings)
            if settings['voice_mode']=='import' and not Path(settings['voice_path']).is_file():raise ValueError('Choose your narration file.')
            self.stop_preview()
            if self.workdir:self.workdir.cleanup()
            self.workdir=tempfile.TemporaryDirectory(prefix='videoeditor_animation_');self.result=None
            self.worker=AnimationWorker(scenes,settings,self.workdir.name,self);self.worker.progress.connect(self.on_progress);self.worker.finished.connect(self.on_finished)
            self.controls.setEnabled(False);self.close_btn.setText('Cancel');self.progress.setValue(0);self.status.setText('Preparing animation…');self._render_started=time.monotonic();self.update_buttons();self.worker.start()
        except Exception as exc:QMessageBox.warning(self,'Animation',str(exc))
    def on_progress(self,label,value):
        if self.worker and not self.worker.token.event.is_set():
            elapsed=max(0.,time.monotonic()-self._render_started);rate=max(0.,(value-7)/93)
            suffix=f' • elapsed {int(elapsed)//60}:{int(elapsed)%60:02d}'
            if rate>.04 and value<94:
                eta=max(0,int(elapsed*(1-rate)/rate));suffix+=f' • ETA ~{eta//60}:{eta%60:02d}'
            self.status.setText(label+suffix);self.progress.setValue(value)
    def on_finished(self):
        worker=self.worker;self.worker=None
        if not worker:return
        self.controls.setEnabled(True);self.close_btn.setEnabled(True);self.close_btn.setText('Close')
        if worker.cancelled or worker.token.event.is_set():
            self.status.setText('Cancelled. No partial export saved.');self.progress.setValue(0)
            if self.workdir:self.workdir.cleanup();self.workdir=None
        elif worker.error:
            self.status.setText('Render failed: '+worker.error);QMessageBox.warning(self,'Animation failed',worker.error)
            if self.workdir:self.workdir.cleanup();self.workdir=None
        else:
            self.result=worker.result;self.progress.setValue(100)
            self.status.setText(f'Animation ready • {self.result["duration"]:.2f}s • {self.result["width"]}×{self.result["height"]} • {len(self.result["clips"])} editable scenes.')
        worker.deleteLater();self.update_buttons()
    def save(self):
        if not self.result:return
        dest,_=QFileDialog.getSaveFileName(self,'Save animation',str(Path.home()/(self.name.text().strip().replace('/','_').replace('\\','_')+'.mp4')),'MP4 video (*.mp4)')
        if not dest:return
        if not dest.lower().endswith('.mp4'):dest+='.mp4'
        try:self.status.setText('Saved: '+save_video(self.result,dest))
        except Exception as exc:QMessageBox.warning(self,'Save animation',str(exc))
    def watch(self):
        if self.result:QDesktopServices.openUrl(QUrl.fromLocalFile(self.result['video']))
    def import_project(self):
        if not self.result or self.manager is None:return
        try:
            self.project=commit_animation_project(self.manager,self.result,self.name.text());self.accept()
        except Exception as exc:QMessageBox.warning(self,'Open in editor',str(exc))
    def close_or_cancel(self):
        if self.worker:self.close_btn.setEnabled(False);self.status.setText('Cancelling…');self.worker.cancel()
        else:self.reject()
    def done(self,result):
        if self.worker:
            self.close_or_cancel();return
        self.stop_preview()
        if self.workdir:self.workdir.cleanup();self.workdir=None
        super().done(result)
    def reject(self):
        if self.worker:self.close_or_cancel()
        else:super().reject()
    def closeEvent(self,event):
        if self.worker:self.close_or_cancel();event.ignore()
        else:super().closeEvent(event)
