"""Direct video editing dialog. Separate process isolates AI RAM usage and
keeps the main editor responsive. The previous editable Auto Edit is unchanged."""
from pathlib import Path
import os,sys,json,shutil,tempfile,subprocess,threading,time
from PySide6.QtCore import Qt,QUrl,QProcess,QProcessEnvironment,QTimer,QRect,QSize
from PySide6.QtGui import QDesktopServices,QPixmap,QPainter,QColor,QImageReader,QImage,QIcon
from PySide6.QtMultimedia import QMediaPlayer,QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QDialog,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,
    QPushButton,QLineEdit,QComboBox,QSpinBox,QCheckBox,QFileDialog,QScrollArea,QProgressBar,
    QMessageBox,QFrame,QSlider,QTextEdit,QApplication,QStyledItemDelegate,QStyleOptionViewItem)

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

def _pixmap(pil):
    im=pil.convert('RGB');w,h=im.size
    return QPixmap.fromImage(QImage(im.tobytes(),w,h,w*3,QImage.Format.Format_RGB888).copy())

class FontFileDelegate(QStyledItemDelegate):
    def __init__(self,parent=None):
        super().__init__(parent);self.cache={}
    def sizeHint(self,option,index):
        hint=super().sizeHint(option,index);hint.setHeight(max(38,hint.height()));hint.setWidth(max(300,hint.width()+112));return hint
    def paint(self,painter,option,index):
        file=index.data(Qt.ItemDataRole.UserRole)
        if not file:super().paint(painter,option,index);return
        try:
            pix=self.cache.get(file)
            if pix is None:
                from edit_clean import font_preview
                im,_=font_preview('modern',str(file),'Aa RISE',114,34);pix=_pixmap(im)
                if len(self.cache)>=64:self.cache.pop(next(iter(self.cache)))
                self.cache[file]=pix
            opt=QStyleOptionViewItem(option);opt.rect=QRect(option.rect.x(),option.rect.y(),max(20,option.rect.width()-116),option.rect.height())
            super().paint(painter,opt,index)
            painter.drawPixmap(option.rect.right()-113,option.rect.y()+max(1,(option.rect.height()-34)//2),pix)
        except Exception:super().paint(painter,option,index)

class BadassEditDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent);self.setWindowTitle('Badass Auto Edit • Exact Director V3');self.resize(790,710);self.setMinimumSize(550,450);self.setStyleSheet(STYLE)
        self.root_path=Path(__file__).resolve().parents[1];self.process=None;self.jobdir=None;self.cancel_path=None;self.cancelled=False;self.plan_only=False;self.output_path=None;self.rendered=None;self.buffer=b'';self.error='';self.diagnostics='';self.last_result=False;self.mask_warnings=[];self.stop_at=None;self.stop_phase=0;self.kill_helpers=[];self.overlays=[];self.thumbnail_jobs={};self.thumbnails={};self.story_cache=None;self._analyzed_style=None
        self.worker_timer=QTimer(self);self.worker_timer.setInterval(150);self.worker_timer.timeout.connect(self.poll_worker)
        root=QVBoxLayout(self);root.setContentsMargins(16,13,16,13);root.setSpacing(8)
        heading=QLabel('Badass Auto Edit • V3');heading.setStyleSheet('font-size:22px;font-weight:700;');root.addWidget(heading)
        desc=QLabel('Import a video and optional song. AI Director finds entry, approach, fight and ending, then exports the exact requested length with 2–3 second cinematic cuts.');desc.setWordWrap(True);desc.setStyleSheet('color:#aaa;');root.addWidget(desc)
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
        self.preview_note=QLabel('Preview and mark the source range. Mark start also selects an exact opening; switch Opening shot back to AI if you want automatic entry discovery.');self.preview_note.setStyleSheet('color:#b1b1b1;');self.preview_note.setWordWrap(True);m.addWidget(self.preview_note)
        range_row=QHBoxLayout();self.start=QLineEdit('00:00:00.000');self.end=QLineEdit();self.end.setPlaceholderText('End of video');self.start.setToolTip('First allowed source timestamp; seconds or HH:MM:SS.mmm.');self.end.setToolTip('Last allowed source timestamp. Blank = end of file.')
        for name,field,fun in [('Mark start',self.start,self.mark_start),('Mark end',self.end,self.mark_end)]:
            b=QPushButton(name);b.clicked.connect(fun);range_row.addWidget(b);range_row.addWidget(field,1)
        m.addLayout(range_row)
        self.song=QLineEdit();self.song.setReadOnly(True);self.song.setPlaceholderText('Optional local song / music');row=self.file_row(self.song,'Choose song',self.choose_song);clear=QPushButton('Clear');clear.clicked.connect(self.clear_song);row.addWidget(clear);m.addLayout(row)
        settings=QFrame();settings.setObjectName('editCard');f=QFormLayout(settings);f.setSpacing(7);body.addWidget(settings)
        self.mood=self.combo([('Badass / Fight','fight'),('Comedy / Reaction','comedy'),('Sad / Cinematic','sad')]);f.addRow('Edit type',self.mood)
        self.duration=self.spin(1,60,28,' s');f.addRow('Output duration',self.duration)
        self.hook=self.combo([('AI finds character entry / reveal (recommended)','best'),('Start exactly at marked time','start')]);f.addRow('Opening shot',self.hook)
        self.order=self.combo([('AI Director • Keep Story Order Remix (recommended)','story'),('Smart Remix • unique highlights','smart'),('Keep story order','chronological'),('Classic remix • non-overlapping shots','montage')]);f.addRow('Source order',self.order)
        self.order.setToolTip('Story Remix preserves complete action sequences in chronological order. Smart Remix rearranges selected highlights.')
        self.repeat_protection=self.combo([('Strong • skip repeated events','strong'),('Balanced • allow more footage','balanced')]);f.addRow('Repeat protection',self.repeat_protection)
        self.repeat_protection.setToolTip('Strong uses tighter visual similarity and longer source spacing. Used by Smart and Story Remix.')
        self.skip_ranges=QLineEdit();self.skip_ranges.setPlaceholderText('Optional: 17-20.5; 32-34');self.skip_ranges.setToolTip('Never use these source timestamps in Smart or Story Remix. Separate ranges with semicolons. Seconds or HH:MM:SS.')
        f.addRow('Skip source ranges',self.skip_ranges)
        self.story_engine=self.combo([('Gemini Vision • AI Director (recommended)','gemini'),('Local basic • no scene understanding','local')]);f.addRow('Editing AI',self.story_engine)
        self.story_model=QLineEdit('gemini-3.8-flash');self.story_model.setToolTip('Only change if your Gemini account reports that this model is unavailable.');f.addRow('Vision model ID',self.story_model)
        self.story_key=QLineEdit();self.story_key.setEchoMode(QLineEdit.EchoMode.Password);self.story_key.setPlaceholderText('Paste your Gemini API key once');f.addRow('Gemini API key',self.story_key)
        self.advanced_ai=QCheckBox('Advanced AI settings (optional)');f.addRow('',self.advanced_ai)
        self.auto_director=QCheckBox('Vision Director: automatic slow-motion, dramatic punch-in, impact and title timing');self.auto_director.setChecked(True);f.addRow('',self.auto_director)
        self.contact_refine=QCheckBox('Precision hit scan • extra AI pass near up to 3 contacts (8 FPS)');self.contact_refine.setChecked(True);f.addRow('',self.contact_refine)
        self.story_note=QLabel('Recommended: Gemini Vision is the editing model. It looks for entry even in quiet footage, selects the main fight and fills the exact duration with unique cuts. Internet and API key required. The separate anime mask is only for behind-character text.');self.story_note.setWordWrap(True);self.story_note.setStyleSheet('color:#aaa;');f.addRow('',self.story_note)
        def update_smart_controls(*_):
            order=self.order.currentData();active=order in ('smart','story');story=order=='story';cloud=story and self.story_engine.currentData()=='gemini'
            self.repeat_protection.setEnabled(active);self.skip_ranges.setEnabled(active)
            self.story_engine.setEnabled(story);self.story_model.setEnabled(cloud);self.story_key.setEnabled(cloud);self.story_note.setVisible(story);self.advanced_ai.setVisible(story)
            show_advanced=cloud and self.advanced_ai.isChecked()
            self.story_model.setVisible(show_advanced);f.labelForField(self.story_model).setVisible(show_advanced)
            self.auto_director.setEnabled(cloud);self.auto_director.setVisible(show_advanced);self.contact_refine.setEnabled(cloud);self.contact_refine.setVisible(show_advanced)
            if hasattr(self,'pacing') and story and self.pacing.currentData()!='fixed':
                self.pacing.setCurrentIndex(self.pacing.findData('fixed'))
            if hasattr(self,'pacing'):
                if not story and self.pacing.currentData()=='fixed':self.pacing.setCurrentIndex(self.pacing.findData('auto'))
                self.pacing.setEnabled(not story)
            if hasattr(self,'auto_titles'):self.text_changed()
        self.order.currentIndexChanged.connect(update_smart_controls);self.story_engine.currentIndexChanged.connect(update_smart_controls);self.auto_director.toggled.connect(update_smart_controls);self.advanced_ai.toggled.connect(update_smart_controls);update_smart_controls()
        self.duration.setToolTip('Exact output length in AI Director. If unique footage is insufficient, it reports a clear error instead of exporting a shorter video.')
        self.pacing=self.combo([('2s cuts • 3s for important scenes','fixed'),('Smart pacing / beat sync (other modes)','auto'),('Every detected beat (other modes)','every'),('Every second beat (other modes)','two')]);self.pacing.setToolTip('AI Director uses exact 2–3 second editorial cuts. Beat sync moves a hit inside a cut; it never splits into tiny beat clips.');f.addRow('Cut length',self.pacing);update_smart_controls()
        self.song_start=QLineEdit('auto');self.song_start.setToolTip('Enter auto to find an energetic section, or type exact music start time.');f.addRow('Song start',self.song_start)
        self.song_volume=self.spin(0,200,100,'%');f.addRow('Music volume',self.song_volume)
        self.original_volume=self.spin(0,200,100,'%');f.addRow('Original clip audio',self.original_volume)
        self.effects=self.combo([('Badass cinematic • strong grade + contact shake + slow-mo','pro'),('Clean • cuts + light grading','clean')]);f.addRow('Effects',self.effects)
        self.grade_strength=self.spin(0,150,100,'%');self.grade_strength.setToolTip('Strong cinematic contrast, saturation, cool shadows and warm highlights. 0 disables the extra grade; 100 recommended.');f.addRow('Color grade strength',self.grade_strength);self.effects.currentIndexChanged.connect(lambda *_:self.grade_strength.setEnabled(self.effects.currentData()=='pro'))
        self.auto_titles=QCheckBox('AI chooses short titles and the scene to place them on');self.auto_titles.setChecked(True);f.addRow('',self.auto_titles)
        self.words=QLineEdit('POWER | FOCUS | RISE');self.words.setToolTip('Separate phrases using |. Without |, each word is a separate title.');f.addRow('Your text',self.words)
        self.text_duration=self.spin(1,5,1,' sec');self.text_duration.setToolTip('Each title stays visible for this duration, even across shorter beat-cut clips.');f.addRow('Text duration',self.text_duration)
        self.font_scale=self.spin(25,250,100,'%');self.font_scale.setToolTip('100% = standard title size, 50% smaller, 150% larger. Long words automatically fit the screen.');f.addRow('Font size / scale',self.font_scale)
        self.font_style=self.combo([('Auto • choose from video','auto'),('Bloody / Horror • dripping','bloody'),('Bold Impact / Anime','impact'),('Cinematic serif','cinematic'),('Modern clean','modern'),('Handwritten','handwritten')]);f.addRow('Font style',self.font_style)
        self.font_file=self.combo([('Auto font for selected style','')]);self.font_file.setItemDelegate(FontFileDelegate(self.font_file))
        font_dirs=[Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts',Path(os.environ.get('LOCALAPPDATA',''))/'Microsoft'/'Windows'/'Fonts',self.root_path/'fonts',Path('/usr/share/fonts/truetype'),Path.home()/'.fonts']
        font_paths=set()
        for folder in font_dirs:
            if folder.is_dir():
                try:font_paths.update(str(x) for x in folder.rglob('*') if x.is_file() and x.suffix.lower() in ('.ttf','.otf','.ttc'))
                except OSError:pass
        for file in sorted(font_paths,key=lambda x:Path(x).name.lower()):self.font_file.addItem(Path(file).stem,file)
        font_row=QHBoxLayout();font_row.addWidget(self.font_file,1);self.font_browse=QPushButton('Browse TTF/OTF…');self.font_browse.clicked.connect(self.choose_title_font);font_row.addWidget(self.font_browse);f.addRow('Font file',font_row)
        self.font_preview_label=QLabel();self.font_preview_label.setFixedHeight(76);self.font_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter);self.font_preview_label.setStyleSheet('background:#181d27;border:1px solid #363636;border-radius:4px;');f.addRow('Font preview',self.font_preview_label)
        self.font_preview_name=QLabel();self.font_preview_name.setWordWrap(True);self.font_preview_name.setStyleSheet('color:#aaa;');f.addRow('',self.font_preview_name)
        self.font_style.setIconSize(QSize(118,39));self.setup_font_icons()
        self.font_style.currentIndexChanged.connect(self.refresh_font_preview);self.font_file.currentIndexChanged.connect(self.refresh_font_preview);self.words.textChanged.connect(self.refresh_font_preview);self.font_scale.valueChanged.connect(self.refresh_font_preview)
        self.refresh_font_preview()
        self.text_mode=self.combo([('AI • text behind moving character','behind'),('Front titles • no AI model','front'),('No text','none')]);f.addRow('Text style',self.text_mode)
        self.model=self.combo([('Anime mask • recommended','isnet-anime'),('Fast mask • low RAM','u2netp'),('Realistic people mask','isnet-general-use')]);self.model.setToolTip('This only separates the character from the background. Gemini Vision is the editing AI.');f.addRow('Behind-text mask',self.model)
        self.mask=self.combo([('Fast • update mask every 6 frames',6),('Balanced • every 3 frames',3),('Quality • every frame (slow)',1)]);self.mask.setCurrentIndex(0);f.addRow('Mask speed',self.mask)
        self.mask_note=QLabel('Behind mode scans for a reliable full-duration text window before export. If none is suitable, that title is omitted, never moved in front of the subject.');self.mask_note.setWordWrap(True);self.mask_note.setStyleSheet('color:#aaa;');f.addRow('',self.mask_note)
        setup=QPushButton('AI setup / model help');setup.clicked.connect(self.setup_help);f.addRow('',setup)
        self.text_mode.currentIndexChanged.connect(self.text_changed);self.auto_titles.toggled.connect(self.text_changed);self.text_changed()
        self.ratio=self.combo([('9:16 • Shorts','9:16'),('16:9 • Landscape','16:9'),('1:1 • Square','1:1'),('4:5 • Portrait','4:5')]);f.addRow('Aspect ratio',self.ratio)
        self.framing=self.combo([('Fill • crop center','fill'),('Fit • retain whole image','fit')]);f.addRow('Framing',self.framing)
        self.resolution=self.combo([('720p • low memory (recommended)',720),('1080p • Full HD',1080),('480p • quick test',480)]);f.addRow('Resolution',self.resolution)
        self.fps=self.combo([('24 FPS • faster',24),('30 FPS • smooth',30),('60 FPS • slowest',60)]);self.fps.setCurrentIndex(1);f.addRow('Frame rate',self.fps)
        self.preset=self.combo([('Very fast • quality / speed','veryfast'),('Ultra fast • bigger file','ultrafast'),('Fast • better compression','fast')]);f.addRow('Encoder',self.preset)
        self.output=QLineEdit(str(Path.home()/'Desktop'/'badass_edit.mp4'));f.addRow('Save to',self.file_row(self.output,'Browse',self.choose_output))
        overlay_card=QFrame();overlay_card.setObjectName('editCard');ov=QVBoxLayout(overlay_card);body.addWidget(overlay_card)
        overlay_heading=QLabel('Overlays');overlay_heading.setStyleSheet('font-size:16px;font-weight:700;');ov.addWidget(overlay_heading)
        overlay_note=QLabel('Add up to 2 images or videos. 100% fits the canvas; larger values zoom. Video overlays loop, are muted, and sit above the edited video. Overlay 2 is on top of Overlay 1.');overlay_note.setWordWrap(True);overlay_note.setStyleSheet('color:#aaa;');ov.addWidget(overlay_note)
        for i in (1,2):self.add_overlay_controls(ov,i)
        self.layout_preview=QLabel();self.layout_preview.setFixedHeight(234);self.layout_preview.setAlignment(Qt.AlignmentFlag.AlignCenter);self.layout_preview.setStyleSheet('background:#101010;border:1px solid #363636;border-radius:4px;');ov.addWidget(self.layout_preview)
        preview_row=QHBoxLayout();self.layout_note=QLabel('Layout preview • source start frame and overlay first frames');self.layout_note.setWordWrap(True);preview_row.addWidget(self.layout_note,1)
        refresh=QPushButton('Refresh layout');refresh.clicked.connect(self.refresh_thumbnails);preview_row.addWidget(refresh);ov.addLayout(preview_row)
        self.ratio.currentIndexChanged.connect(self.refresh_layout);self.resolution.currentIndexChanged.connect(self.refresh_layout);self.framing.currentIndexChanged.connect(self.refresh_layout)
        self.start.editingFinished.connect(self.refresh_source_thumbnail)
        self.refresh_layout()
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
    def add_overlay_controls(self,parent,index):
        d={};card=QFrame();card.setObjectName('editCard');form=QFormLayout(card);form.setSpacing(5);parent.addWidget(card)
        d['path']=QLineEdit();d['path'].setReadOnly(True);d['path'].setPlaceholderText('Optional image or video')
        row=self.file_row(d['path'],'Add',lambda:self.choose_overlay(index));clear=QPushButton('Clear');clear.clicked.connect(lambda:self.clear_overlay(index));row.addWidget(clear);form.addRow(f'Overlay {index}',row)
        d['scale']=self.spin(5,300,100,'%');d['scale'].setToolTip('100% = fit inside canvas; 200% = twice that size; 50% = half.')
        d['position']=self.combo([('Center','center'),('Top','top'),('Bottom','bottom'),('Left','left'),('Right','right'),('Top left','top-left'),('Top right','top-right'),('Bottom left','bottom-left'),('Bottom right','bottom-right')])
        form.addRow('Scale',d['scale']);form.addRow('Position',d['position'])
        d['x']=self.spin(-100,100,0,'%');d['y']=self.spin(-100,100,0,'%');d['opacity']=self.spin(0,100,100,'%')
        offsets=QHBoxLayout();offsets.addWidget(QLabel('X'));offsets.addWidget(d['x']);offsets.addWidget(QLabel('Y'));offsets.addWidget(d['y']);form.addRow('Fine position',offsets);form.addRow('Opacity',d['opacity'])
        d['x'].setToolTip('Horizontal offset in % of canvas width. Negative moves left.');d['y'].setToolTip('Vertical offset in % of canvas height. Negative moves up.')
        for k in ('scale','x','y','opacity'):d[k].valueChanged.connect(self.refresh_layout)
        d['position'].currentIndexChanged.connect(self.refresh_layout);self.overlays.append(d)
    def overlay_settings(self):
        return [{'path':d['path'].text(),'scale':d['scale'].value(),'position':d['position'].currentData(),'x':d['x'].value(),'y':d['y'].value(),'opacity':d['opacity'].value()} for d in self.overlays if d['path'].text()]
    def choose_overlay(self,index):
        path,_=QFileDialog.getOpenFileName(self,f'Choose Overlay {index}','','Media (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff *.mp4 *.mov *.mkv *.avi *.webm *.m4v);;All files (*)')
        if not path:return
        self.overlays[index-1]['path'].setText(path);self.request_thumbnail(index,path)
    def clear_overlay(self,index):
        self.overlays[index-1]['path'].clear();self.stop_thumbnail(index);self.thumbnails.pop(index,None);self.refresh_layout()
    def stop_thumbnail(self,index):
        p=self.thumbnail_jobs.pop(index,None)
        if p is not None:
            # The old callback is guarded by identity. Let QProcess reap
            # the media child; never block the GUI on thumbnail decoding.
            p.kill()
    def stop_thumbnails(self):
        for index in list(self.thumbnail_jobs):self.stop_thumbnail(index)
    def refresh_source_thumbnail(self,*_):
        if self.clip.text():
            try:at=time_value(self.start.text())
            except (ValueError,TypeError):at=0
            self.request_thumbnail(0,self.clip.text(),at)
    def refresh_thumbnails(self):
        self.refresh_source_thumbnail()
        for i,d in enumerate(self.overlays,1):
            if d['path'].text():self.request_thumbnail(i,d['path'].text())
    def request_thumbnail(self,index,path,start=0):
        self.stop_thumbnail(index);self.thumbnails.pop(index,None);self.refresh_layout()
        # Read still pictures without a subprocess, applying EXIF rotation.
        if index and Path(path).suffix.lower() in ('.png','.jpg','.jpeg','.bmp','.webp','.tif','.tiff','.gif'):
            reader=QImageReader(path);reader.setAutoTransform(True);size=reader.size()
            if size.isValid():reader.setScaledSize(size.scaled(QSize(320,320),Qt.AspectRatioMode.KeepAspectRatio))
            img=reader.read()
            if not img.isNull():self.thumbnails[index]=QPixmap.fromImage(img);self.refresh_layout();return
        exe=shutil.which('ffmpeg')
        if not exe:return
        p=QProcess(self);self.thumbnail_jobs[index]=p
        p.finished.connect(lambda code,_status=None,p=p,i=index:self.thumbnail_finished(i,p,code))
        p.errorOccurred.connect(lambda err,p=p,i=index:self.thumbnail_error(i,p,err))
        args=['-hide_banner','-v','error','-nostdin','-threads','1','-ss',str(max(0,start)),'-i',path,'-map','0:V:0','-an','-frames:v','1','-vf','scale=320:320:force_original_aspect_ratio=decrease','-threads','1','-f','image2pipe','-vcodec','png','pipe:1']
        p.start(exe,args)
    def thumbnail_error(self,index,p,error):
        if error==QProcess.ProcessError.FailedToStart:
            if self.thumbnail_jobs.get(index) is p:self.thumbnail_jobs.pop(index,None)
            p.deleteLater();self.refresh_layout()
    def thumbnail_finished(self,index,p,code):
        if self.thumbnail_jobs.get(index) is p:
            self.thumbnail_jobs.pop(index,None)
            if code==0:
                pm=QPixmap()
                if pm.loadFromData(bytes(p.readAllStandardOutput()),'PNG'):self.thumbnails[index]=pm
            self.refresh_layout()
        p.deleteLater()
    def refresh_layout(self,*_):
        if not hasattr(self,'layout_preview'):return
        ratios={'9:16':(9,16),'16:9':(16,9),'1:1':(1,1),'4:5':(4,5)}
        rw,rh=ratios[self.ratio.currentData()]
        # A small layout canvas uses the same fit / anchor / offset math
        # as the final render. Only still snapshots, not live playback.
        cw=max(1,round(min(320/rw,216/rh)*rw));ch=max(1,round(min(320/rw,216/rh)*rh))
        canvas=QPixmap(cw,ch);canvas.fill(QColor('#151515'));qp=QPainter(canvas)
        qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True);qp.setClipRect(0,0,cw,ch)
        base=self.thumbnails.get(0)
        if base and not base.isNull():
            f=(max if self.framing.currentData()=='fill' else min)(cw/base.width(),ch/base.height())
            bw,bh=max(1,round(base.width()*f)),max(1,round(base.height()*f))
            qp.drawPixmap(QRect(round((cw-bw)/2),round((ch-bh)/2),bw,bh),base,base.rect())
        else:
            qp.setPen(QColor('#888'));qp.drawText(QRect(0,0,cw,ch),int(Qt.AlignmentFlag.AlignCenter),'Source video')
        positions={'top-left':(0,0),'top':(.5,0),'top-right':(1,0),'left':(0,.5),'center':(.5,.5),'right':(1,.5),'bottom-left':(0,1),'bottom':(.5,1),'bottom-right':(1,1)}
        for i,d in enumerate(self.overlays,1):
            if not d['path'].text() or d['opacity'].value()==0:continue
            pm=self.thumbnails.get(i)
            if pm is None or pm.isNull():continue
            f=min(cw/pm.width(),ch/pm.height())*d['scale'].value()/100
            ow,oh=max(1,round(pm.width()*f)),max(1,round(pm.height()*f))
            ax,ay=positions[d['position'].currentData()]
            x=round((cw-ow)*ax+cw*d['x'].value()/100);y=round((ch-oh)*ay+ch*d['y'].value()/100)
            qp.setOpacity(d['opacity'].value()/100);qp.drawPixmap(QRect(x,y,ow,oh),pm,pm.rect());qp.setOpacity(1)
        qp.end();self.layout_preview.setPixmap(canvas)
        if hasattr(self,'layout_note'):
            pending=any(d['path'].text() and i not in self.thumbnails for i,d in enumerate(self.overlays,1))
            self.layout_note.setText('Preview loading / unavailable for some overlays. Export uses full media.' if pending else 'Layout preview • source start frame and overlay first frames')
    def choose_clip(self):
        path,_=QFileDialog.getOpenFileName(self,'Choose source video','','Video (*.mp4 *.mov *.mkv *.avi *.webm *.m4v);;All files (*)')
        if not path:return
        self.player.stop();self.clip.setText(path);self.start.setText('00:00:00.000');self.end.clear();self.player.setSource(QUrl.fromLocalFile(path));self.player.pause();self.seek.setValue(0)
        self.preview_note.setText('Scrub the source and mark start/end. Time fields can also be typed manually.');self.output.setText(str(Path(path).with_name(Path(path).stem+'_badass.mp4')));self.status.setText('Choose a song and edit settings, or analyze cuts.');self.refresh_source_thumbnail()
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
    def mark_start(self):
        self.start.setText(clock(self.player.position()));self.hook.setCurrentIndex(self.hook.findData('start'));self.refresh_source_thumbnail()
    def mark_end(self):self.end.setText(clock(self.player.position()))
    def setup_font_icons(self):
        try:
            from edit_clean import font_preview,choose_style_font,font_paths
            paths=font_paths();self._style_fonts={}
            for i in range(self.font_style.count()):
                style=self.font_style.itemData(i)
                chosen=choose_style_font('impact' if style=='auto' else style,paths)
                self._style_fonts[style]=chosen
                im,_=font_preview(style,chosen,'RISE',118,39)
                self.font_style.setItemIcon(i,QIcon(_pixmap(im)))
        except Exception:pass
    def refresh_font_preview(self,*_):
        if not hasattr(self,'font_preview_label'):return
        try:
            from edit_clean import font_preview
            style=self.font_style.currentData()
            actual=self._analyzed_style if style=='auto' and self._analyzed_style else style
            word=(self.words.text().split('|')[0].strip() or 'RISE')[:36]
            im,chosen=font_preview(actual,self.font_file.currentData() or getattr(self,'_style_fonts',{}).get(actual),word,330,76,self.font_scale.value())
            self.font_preview_label.setPixmap(_pixmap(im))
            sample='Auto preview (actual font chosen after AI analysis)' if style=='auto' and not self._analyzed_style else actual.title()
            self.font_preview_name.setText(sample+' • '+(Path(chosen).name if chosen else 'System fallback')+f' • size {self.font_scale.value()}%')
        except Exception as exc:self.font_preview_name.setText('Font preview unavailable: '+str(exc))
    def choose_title_font(self):
        folder=str(Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts') if os.name=='nt' else str(self.root_path)
        file,_=QFileDialog.getOpenFileName(self,'Select title font',folder,'Font files (*.ttf *.otf *.ttc);;All files (*)')
        if file:
            i=self.font_file.findData(file)
            if i<0:self.font_file.addItem(Path(file).stem,file);i=self.font_file.count()-1
            self.font_file.setCurrentIndex(i)
    def text_changed(self):
        if not hasattr(self,'text_mode'):return
        mode=self.text_mode.currentData();cloud=self.order.currentData()=='story' and self.story_engine.currentData()=='gemini' and self.auto_director.isChecked()
        self.auto_titles.setEnabled(cloud and mode!='none');self.auto_titles.setVisible(cloud)
        self.model.setEnabled(mode=='behind');self.mask.setEnabled(mode=='behind');self.mask_note.setVisible(mode=='behind')
        self.words.setEnabled(mode!='none' and not (cloud and self.auto_titles.isChecked()));self.text_duration.setEnabled(mode!='none');self.font_style.setEnabled(mode!='none');self.font_scale.setEnabled(mode!='none');self.font_file.setEnabled(mode!='none');self.font_browse.setEnabled(mode!='none')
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
            overlays=self.overlay_settings()
            if any(not Path(d['path']).is_file() for d in overlays):raise ValueError('An overlay file is missing.')
            if any(out==Path(p).resolve() for p in (self.clip.text(),self.song.text(),*[d['path'] for d in overlays]) if p):raise ValueError('Save to a different file than your original media.')
            overwrite=False
            if out.exists() and not plan_only:
                overwrite=QMessageBox.question(self,'Replace file?',f'{out.name} already exists. Replace it?')==QMessageBox.StandardButton.Yes
                if not overwrite:return
            cloud=self.order.currentData()=='story' and self.story_engine.currentData()=='gemini'
            if cloud:
                if not (self.story_key.text().strip() or os.environ.get('GEMINI_API_KEY','').strip()):raise ValueError('Enter your Gemini API key or choose Local Story.')
                import math
                length=(time_value(end)-begin) if end else max(0,self.player.duration()/1000-begin)
                count=max(1,math.ceil(max(0,length-60)/55)+1) if length>0 else None
                estimate=f'Estimated {count} video request(s) + 1 story-selection request.' if count is not None else 'The number of video requests depends on the source length.'
                if self.contact_refine.isChecked():estimate+=' Plus up to one additional entry review and one detailed contact request.'
                if QMessageBox.question(self,'Use Gemini Vision AI?',f'The full marked range will be sent as overlapping compressed SILENT video chunks (60 seconds per chunk). {estimate} Music and original full-resolution video stay on your PC. Longer ranges can be slower and cost more. A matching previously analyzed plan is reused. Continue?')!=QMessageBox.StandardButton.Yes:return
            if plan_only:self.jobdir=Path(tempfile.mkdtemp(prefix='badass_plan_'))
            else:
                out.parent.mkdir(parents=True,exist_ok=True);self.jobdir=Path(tempfile.mkdtemp(prefix='.badass_job_',dir=out.parent))
            self.cancel_path=self.jobdir/'cancel.flag';self.plan_only=plan_only;self.output_path=out;self.buffer=b'';self.error='';self.diagnostics='';self.last_result=False;self.cancelled=False;self.mask_warnings=[];self.stop_at=None;self.stop_phase=0;self.rendered=None
            self.status.setToolTip('')
            argv=[str(self.root_path/'edit_clean.py'),self.clip.text()]
            if self.song.text():argv.append(self.song.text())
            pairs={'start':self.start.text(),'duration':self.duration.value(),'hook':self.hook.currentData(),'order':self.order.currentData(),'repeat-protection':self.repeat_protection.currentData(),'skip-ranges':self.skip_ranges.text(),'story-engine':self.story_engine.currentData(),'story-model':self.story_model.text().strip(),'mood':self.mood.currentData(),'pacing':self.pacing.currentData(),'song-start':self.song_start.text().strip() or 'auto','song-volume':self.song_volume.value(),'original-volume':self.original_volume.value(),'effects':self.effects.currentData(),'grade-strength':self.grade_strength.value(),'font-scale':self.font_scale.value(),'words':self.words.text(),'text-duration':self.text_duration.value(),'font-style':self.font_style.currentData(),'text-mode':self.text_mode.currentData(),'model':self.model.currentData(),'mask-stride':self.mask.currentData(),'mask-fallback':'skip','ratio':self.ratio.currentData(),'framing':self.framing.currentData(),'resolution':self.resolution.currentData(),'fps':self.fps.currentData(),'preset':self.preset.currentData(),'out':str(out),'work-dir':str(self.jobdir),'cancel-file':str(self.cancel_path)}
            if self.font_file.currentData() and self.text_mode.currentData()!='none':pairs['font']=self.font_file.currentData()
            if cloud:
                argv.append('--allow-story-upload')
                if not self.contact_refine.isChecked():argv.append('--no-contact-refine')
                if not self.auto_director.isChecked():argv.append('--no-auto-director')
                elif self.auto_titles.isChecked():argv.append('--auto-text')
                if self.story_cache:
                    cached=self.jobdir/'story_cache.json';cached.write_text(json.dumps(self.story_cache),encoding='utf-8');pairs['story-cache']=str(cached)
            if end:pairs['end']=end
            for k,v in pairs.items():argv.extend(['--'+k,str(v)])
            for d in overlays:argv.extend(['--overlay',json.dumps(d,ensure_ascii=False)])
            if overwrite:argv.append('--overwrite')
            if plan_only:argv.append('--plan-only')
            self.player.stop();self.stop_thumbnails();self.progress.setValue(0);self.status.setText('Starting Story AI…' if cloud else 'Starting local analysis…');self.set_busy(True);self.plan.clear()
            p=QProcess(self);self.process=p;p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            if cloud:
                env=QProcessEnvironment.systemEnvironment()
                if self.story_key.text().strip():env.insert('GEMINI_API_KEY',self.story_key.text().strip())
                p.setProcessEnvironment(env)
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
        story=p.get('story_remix')
        if story:
            rows.append(f'Exact AI Director: {story["engine"].upper()} • {len(story["blocks"])} complete blocks • {story["beat_aligned_hits"]} identified hits aligned to beats')
            if story.get('exact_cuts'):rows.append(f'Exact length: {p["duration"]:.2f}s • {sum(s["frames"]==2*p["fps"] for s in p["shots"])} × 2s, {sum(s["frames"]==3*p["fps"] for s in p["shots"])} × 3s')
            if story.get('exact_cuts'):rows.append(f'{story.get("chunks",0)} vision chunks • contacts synced inside 2–3s cuts')
            else:rows.append(f'{story.get("beat_cuts",0)} music beat cuts • {story.get("chunks",0)} cloud chunks' if story.get('chunks') else f'{story.get("beat_cuts",0)} music beat cuts')
            if story.get('refined_contacts'):rows.append(f'{story["refined_contacts"]} contact timestamps refined using close-up frame scan')
            if story.get('summary'):rows.append('Story: '+story['summary'])
            for b in story['blocks']:
                rows.append(f'{b["role"].upper()}  {clock(b["start"]*1000)} → {clock(b["end"]*1000)} | {b.get("why","")}')
        if p.get('story_cache'):self.story_cache=p['story_cache']
        smart=p.get('smart_remix')
        if smart:
            rows.append(f'Smart Remix: {smart["distinct_scenes_selected"]}/{smart["scenes_analyzed"]} scenes • {smart["similar_scenes_rejected"]} similar scenes rejected • {smart["source_seconds_used"]:.2f}s source used')
        for n,s in enumerate(p['shots'],1):
            rows.append(f'{n:02d}. {clock(s["start"]*1000)} → {clock(s["end"]*1000)} | {s["frames"]/p["fps"]:.2f}s | {s["speed"]:.2f}×'+(' | '+s['story_role'] if s.get('story_role') else '')+(' | SLOW MOTION' if s.get('slow_motion') else '')+(' | IMPACT SHAKE' if s.get('director_effect')=='impact' else ' | CINEMATIC PUSH' if s.get('director_effect')=='push' else '')+(' | '+s['text'] if s.get('text') else ''))
        if p.get('font'):
            rows.append(f'Font: {p["font"]["style"]} | {p["font"]["font"]} • {p["font"].get("scale",100)}%');self._analyzed_style=p['font']['style'];self.refresh_font_preview()
        for t in p.get('titles',[]):
            fps=p['fps'];begin=t['start_frame']/fps;end=t['end_frame']/fps
            rows.append(f'Text: {t["text"]} | {begin:.2f}s → {end:.2f}s ({end-begin:.2f}s)'+(' • mask verified' if t.get('mask_verified') else ''))
        for i,d in enumerate(p.get('overlays',[]),1):rows.append(f'Overlay {i}: {d["name"]} | {d["scale"]:g}% | {d["position"]} | opacity {d["opacity"]:g}%')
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
        self.player.stop();self.stop_thumbnails();super().reject()
    def closeEvent(self,event):
        if self.process:event.ignore();self.reject()
        else:self.player.stop();self.stop_thumbnails();event.accept()
