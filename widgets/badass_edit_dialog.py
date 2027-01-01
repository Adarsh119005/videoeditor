"""Direct video editing dialog. Separate process isolates AI RAM usage and
keeps the main editor responsive. The previous editable Auto Edit is unchanged."""
from pathlib import Path
import os,sys,json,shutil,tempfile,subprocess,threading,time,queue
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
        super().__init__(parent);self.setWindowTitle('Badass Auto Edit • Cinematic Director');self.resize(790,710);self.setMinimumSize(550,450);self.setStyleSheet(STYLE)
        self.root_path=Path(__file__).resolve().parents[1];self.process=None;self.jobdir=None;self.cancel_path=None;self.cancelled=False;self.plan_only=False;self.output_path=None;self.rendered=None;self.buffer=b'';self.error='';self.diagnostics='';self.last_result=False;self.mask_warnings=[];self.stop_at=None;self.stop_phase=0;self.kill_helpers=[];self.overlays=[];self.thumbnail_jobs={};self.thumbnails={};self.story_cache=None;self.story_resume=tempfile.TemporaryDirectory(prefix='badass_resume_');self._analyzed_style=None;self.title_summary={};self._preparing=None
        self.worker_timer=QTimer(self);self.worker_timer.setInterval(150);self.worker_timer.timeout.connect(self.poll_worker)
        root=QVBoxLayout(self);root.setContentsMargins(16,13,16,13);root.setSpacing(8)
        heading=QLabel('Badass Auto Edit • Cinematic Director');heading.setStyleSheet('font-size:22px;font-weight:700;');root.addWidget(heading)
        desc=QLabel('Choose a video and song. Badass Fight prioritizes real combat and the episode climax. After the opening, cuts follow detected music beats; final blow is kept last. Manual source ranges are optional.');desc.setWordWrap(True);desc.setStyleSheet('color:#aaa;');root.addWidget(desc)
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
        self.preview_note=QLabel('Preview or mark the allowed source range. Leave both marks at default to scan the whole episode.');self.preview_note.setStyleSheet('color:#b1b1b1;');self.preview_note.setWordWrap(True);m.addWidget(self.preview_note)
        range_row=QHBoxLayout();self.start=QLineEdit('00:00:00.000');self.end=QLineEdit();self.end.setPlaceholderText('End of video');self.start.setToolTip('First allowed source timestamp; seconds or HH:MM:SS.mmm.');self.end.setToolTip('Last allowed source timestamp. Blank = end of file.')
        for name,field,fun in [('Mark start',self.start,self.mark_start),('Mark end',self.end,self.mark_end)]:
            b=QPushButton(name);b.clicked.connect(fun);range_row.addWidget(b);range_row.addWidget(field,1)
        m.addLayout(range_row)
        self.song=QLineEdit();self.song.setReadOnly(True);self.song.setPlaceholderText('Optional local song / music');row=self.file_row(self.song,'Choose song',self.choose_song);clear=QPushButton('Clear');clear.clicked.connect(self.clear_song);row.addWidget(clear);m.addLayout(row)
        settings=QFrame();settings.setObjectName('editCard');f=QFormLayout(settings);f.setSpacing(7);body.addWidget(settings)
        self.mood=self.combo([('Badass / Fight','fight'),('Comedy / Reaction (legacy)','comedy'),('Sad / Cinematic (legacy)','sad')]);f.addRow('Edit type',self.mood)
        self.duration=self.spin(1,60,28,' s');f.addRow('Output duration',self.duration)
        self.hook=self.combo([('AI finds best combat (recommended)','best'),('Start exactly at marked time','start')]);f.addRow('Opening shot',self.hook)
        self.order=self.combo([('AI Director • Keep Story Order Remix (recommended)','story'),('Smart Remix • unique highlights','smart'),('Keep story order','chronological'),('Classic remix • non-overlapping shots','montage')]);f.addRow('Source order',self.order)
        self.order.setToolTip('Story Remix preserves complete action sequences in chronological order. Smart Remix rearranges selected highlights.')
        self.repeat_protection=self.combo([('Strong • skip repeated events','strong'),('Balanced • allow more footage','balanced')]);f.addRow('Repeat protection',self.repeat_protection)
        self.repeat_protection.setToolTip('Strong uses tighter visual similarity and longer source spacing. Used by Smart and Story Remix.')
        self.skip_ranges=QLineEdit();self.skip_ranges.setPlaceholderText('Optional: 17-20.5; 32-34');self.skip_ranges.setToolTip('Never use these source timestamps in Smart or Story Remix. Separate ranges with semicolons. Seconds or HH:MM:SS.')
        f.addRow('Skip source ranges',self.skip_ranges)
        self.entry_range=QLineEdit();self.entry_range.setPlaceholderText('Auto (optional: 00:06:09-00:06:14.500)');self.entry_range.setToolTip('Optional exact SOURCE entrance. Leave empty for automatic optional entrance. Entry duration 0 skips this field.');f.addRow('Entry source range (optional)',self.entry_range)
        self.fight_range=QLineEdit();self.fight_range.setPlaceholderText('Auto (optional: 00:07:00-00:09:00)');self.fight_range.setToolTip('Optional source fight interval, not output time. Leave empty for automatic encounter selection. Keeps entry and payoff outside it.');f.addRow('Fight source range (optional)',self.fight_range)
        self.fight_range_2=QLineEdit();self.fight_range_2.setPlaceholderText('Auto / optional second fight START-END');f.addRow('Fight 2 source range',self.fight_range_2)
        self.end_range=QLineEdit();self.end_range.setPlaceholderText('Auto / optional ending START-END');f.addRow('Ending source range',self.end_range)
        self.entry_seconds=self.spin(0,45,0,' sec');self.entry_seconds.setSpecialValueText('Off • start with fight');f.addRow('Optional entry duration',self.entry_seconds)
        self.fight_seconds=self.spin(0,58,0,' sec');self.fight_seconds.setSpecialValueText('Auto remainder');f.addRow('Fight output duration',self.fight_seconds)
        self.ending_seconds=self.spin(1,45,4,' sec');f.addRow('Ending budget (auto: last beat cut)',self.ending_seconds);self.ending_seconds.setToolTip('Automatic combat mode keeps the final blow in the last music-cut slot; remaining ending time becomes combat. A marked ending source range retains its own budget.')
        self.fight_seconds.setToolTip('0 = output duration minus optional entry and final blow / ending. Entry 0 starts directly with combat.')
        self.story_engine=self.combo([('Local Badass Fight • beat + climax','tinyclip'),('Fast Local Director • no API / full scan','fast_local'),('OpenRouter Vision • free cloud','openrouter'),('Gemini Vision • Cloud AI Director','gemini'),('Offline Qwen Vision • no API key','ollama'),('Local basic • no scene understanding','local')]);f.addRow('Editing AI',self.story_engine)
        self.story_model=QLineEdit('gemini-3.8-flash');self.story_model.setToolTip('Only change if your Gemini account reports that this model is unavailable.');f.addRow('Vision model ID',self.story_model)
        self.router_model=self.combo([('Auto • available free vision','openrouter/free'),('Gemma 4 26B A4B • free','google/gemma-4-26b-a4b-it:free'),('Gemma 4 31B • free','google/gemma-4-31b-it:free')]);f.addRow('OpenRouter model',self.router_model)
        self.router_model.setToolTip('Auto chooses an available free vision model. Bounded retries/fallbacks use only free models.')
        self.fast_fallback=QCheckBox('If cloud fails, switch to local AI');self.fast_fallback.setChecked(True);self.fast_fallback.setToolTip('One cloud attempt per window, about 25s wait. Fight mode falls back to existing local TinyCLIP, other modes to fast visual scan.');f.addRow('',self.fast_fallback)
        self.router_key=QLineEdit();self.router_key.setEchoMode(QLineEdit.EchoMode.Password);self.router_key.setPlaceholderText('Paste your existing OpenRouter API key');f.addRow('OpenRouter API key',self.router_key)
        self.local_sample=self.combo([('Low RAM • one frame every 2 seconds',.5),('Balanced • one frame per second',1.)]);f.addRow('Offline scan quality',self.local_sample)
        self.tiny_sample=self.combo([('Fast • 1 frame per 2 seconds',.5),('Balanced • 1 frame per second',1.),('Detailed • 2 frames per second',2.)]);f.addRow('TinyCLIP scan quality',self.tiny_sample)
        self.tiny_setup=QPushButton('TinyCLIP runtime setup');f.addRow('',self.tiny_setup);self.tiny_setup.clicked.connect(self.tiny_setup_help)
        self.local_setup=QPushButton('Offline AI setup / download instructions');f.addRow('',self.local_setup)
        self.local_setup.clicked.connect(lambda:QMessageBox.information(self,'Offline Qwen Vision','Install Ollama for Windows from https://ollama.com/download/windows then open CMD and run:\n\nollama pull qwen3-vl:2b-instruct\n\nKeep Ollama running. 1.9 GB model download; runtime RAM is higher. Close other apps on 4 GB RAM. First test a 30–60s marked range. No API key is required.'))

        self.story_key=QLineEdit();self.story_key.setEchoMode(QLineEdit.EchoMode.Password);self.story_key.setPlaceholderText('Paste your Gemini API key once');f.addRow('Gemini API key',self.story_key)
        self.advanced_ai=QCheckBox('Advanced AI settings (optional)');f.addRow('',self.advanced_ai)
        self.auto_director=QCheckBox('Vision Director: automatic slow-motion and title timing');self.auto_director.setChecked(True);f.addRow('',self.auto_director)
        self.contact_refine=QCheckBox('Precision hit scan • extra AI pass near up to 3 contacts (8 FPS)');self.contact_refine.setChecked(False);f.addRow('',self.contact_refine)
        self.scene_detect=QCheckBox('Source scene boundaries • prefer clean shot cuts');self.scene_detect.setChecked(True);self.scene_detect.setToolTip('Uses PySceneDetect when installed, otherwise a fast built-in cut heuristic. Does not change output FPS.');f.addRow('',self.scene_detect)
        self.action_verify=QCheckBox('X3D action verification • up to 12 shortlisted moments');self.action_verify.setChecked(False);self.action_verify.setToolTip('Optional official MMAction2 X3D-S ONNX model; positive evidence only. If missing, TinyCLIP continues without it.');f.addRow('',self.action_verify)
        self.anime_setup=QPushButton('Scene detection / X3D setup');f.addRow('',self.anime_setup)
        self.anime_setup.clicked.connect(lambda:QMessageBox.information(self,'Optional local action analysis','Run in your editor environment:\npython setup_anime_analysis.py --install-scenes\npython setup_anime_analysis.py --check\n\nX3D-S is optional and reads the existing model from ~/.videomate/x3d. The project does not need a second copy. The check above reports whether it is installed. X3D is not a reliable anime-specific fight classifier.'))
        self.story_note=QLabel('Recommended: Gemini Vision is the editing model. It looks for entry even in quiet footage, selects the main fight and fills the exact duration with unique cuts. Internet and API key required. The separate anime mask is only for behind-character text.');self.story_note.setWordWrap(True);self.story_note.setStyleSheet('color:#aaa;');f.addRow('',self.story_note)
        def update_smart_controls(*_):
            order=self.order.currentData();active=order in ('smart','story');story=order=='story';cloud=story and self.story_engine.currentData()=='gemini';offline=story and self.story_engine.currentData()=='ollama';router=story and self.story_engine.currentData()=='openrouter';fast=story and self.story_engine.currentData()=='fast_local';tiny=story and self.story_engine.currentData()=='tinyclip';vision=cloud or offline or router or fast or tiny
            self.repeat_protection.setEnabled(active);self.skip_ranges.setEnabled(active);self.fight_range.setEnabled(tiny);self.entry_range.setEnabled(tiny and self.entry_seconds.value()>0);self.entry_seconds.setEnabled(tiny);self.fight_range_2.setEnabled(tiny);self.end_range.setEnabled(tiny);self.fight_seconds.setEnabled(tiny);self.ending_seconds.setEnabled(tiny)
            self.story_engine.setEnabled(story);self.story_model.setEnabled(cloud);self.story_key.setEnabled(cloud);self.story_note.setVisible(story);self.advanced_ai.setVisible(story)
            self.local_sample.setVisible(offline);f.labelForField(self.local_sample).setVisible(offline);self.local_setup.setVisible(offline);self.tiny_sample.setVisible(tiny);f.labelForField(self.tiny_sample).setVisible(tiny);self.tiny_setup.setVisible(tiny)
            self.story_key.setVisible(cloud);f.labelForField(self.story_key).setVisible(cloud)
            self.router_model.setVisible(router);f.labelForField(self.router_model).setVisible(router);self.router_key.setVisible(router);f.labelForField(self.router_key).setVisible(router);self.fast_fallback.setVisible(router)
            self.story_note.setText('Combat-first: real attack candidates → intense combat → final hit. Entry is OFF by default; no dialogue/pose fallback. Leave source ranges empty for automatic selection. Short 2 FPS rechecks improve timing. AI evidence is approximate; no API key or additional model. Comedy and Sad retain legacy ranking.' if tiny else 'Offline Qwen analyzes sampled frames on your PC. No API key, no cloud. Low RAM uses smaller frame sheets. A window can take up to 20 minutes on CPU; progress reports elapsed time. Start with a short marked range.' if offline else 'Fast Local scans the entire selected range at low resolution using motion and clarity. No API or model download. Quiet pre-action context is estimated, not a confirmed character entry.' if fast else 'OpenRouter sends 0.5 FPS image sheets for ranges over 5 minutes (1 FPS for short ranges) to an available free vision model. No local vision inference. Free model availability and request limits apply; mask and export stay local.' if router else 'Gemini Vision uses cloud video understanding. Local basic is a motion heuristic. The separate anime mask is for behind-character text.')
            show_advanced=vision and self.advanced_ai.isChecked()
            for field in (self.entry_range,self.fight_range,self.fight_range_2,self.end_range):
                field.setVisible(tiny and show_advanced)
                f.labelForField(field).setVisible(tiny and show_advanced)
            self.story_model.setVisible(show_advanced and cloud);f.labelForField(self.story_model).setVisible(show_advanced and cloud)
            self.auto_director.setEnabled(vision);self.auto_director.setVisible(show_advanced);self.contact_refine.setEnabled(cloud or tiny);self.contact_refine.setVisible(show_advanced and (cloud or tiny));self.contact_refine.setText(("Extra detail recheck • up to 4 additional short windows (2 FPS)" if self.mood.currentData()=='fight' else "Refine local visual accents • up to 8 short windows (8 FPS)") if tiny else "Precision hit scan • extra AI pass near up to 3 contacts (8 FPS)")
            action_mode=tiny and self.mood.currentData()=='fight'
            # The marked source range is still honored; a forced opening
            # could put dialogue back into the combat-first edit.
            self.hook.setEnabled(not action_mode)
            if action_mode:self.hook.setCurrentIndex(self.hook.findData('best'))
            self.scene_detect.setVisible(action_mode and show_advanced);self.action_verify.setVisible(action_mode and show_advanced);self.anime_setup.setVisible(action_mode and show_advanced)
            if hasattr(self,'pacing') and story and self.pacing.currentData()!='fixed':
                self.pacing.setCurrentIndex(self.pacing.findData('fixed'))
            if hasattr(self,'pacing'):
                self.pacing.setItemText(self.pacing.findData('fixed'),'Adaptive AMV • beat + action intensity' if action_mode else 'Beat-first ~2s cuts • exact duration')
                if not story and self.pacing.currentData()=='fixed':self.pacing.setCurrentIndex(self.pacing.findData('auto'))
                self.pacing.setEnabled(not story)
            if hasattr(self,'auto_titles'):self.text_changed()
        self.order.currentIndexChanged.connect(update_smart_controls);self.story_engine.currentIndexChanged.connect(update_smart_controls);self.mood.currentIndexChanged.connect(update_smart_controls);self.auto_director.toggled.connect(update_smart_controls);self.advanced_ai.toggled.connect(update_smart_controls);self.entry_seconds.valueChanged.connect(update_smart_controls);update_smart_controls()
        self.duration.setToolTip('Exact output length in AI Director. If unique footage is insufficient, it reports a clear error instead of exporting a shorter video.')
        self.pacing=self.combo([('Adaptive AMV • beat + action intensity','fixed'),('Smart pacing / beat sync (other modes)','auto'),('Every detected beat (other modes)','every'),('Every second beat (other modes)','two')]);self.pacing.setToolTip('Local Badass Fight: entry 2–3s, normal action 1.5–2s, intense attacks 0.5–1.5s, final blow 2–3s where feasible. Actual music onsets take priority after the first 3s. Short cuts require distinct combat evidence. Other exact-director engines retain their existing pacing.');f.addRow('Cut length',self.pacing);update_smart_controls()
        self.song_start=QLineEdit('auto');self.song_start.setToolTip('Enter auto to find an energetic section, or type exact music start time.');f.addRow('Song start',self.song_start)
        self.song_volume=self.spin(0,200,100,'%');f.addRow('Music volume',self.song_volume)
        self.original_volume=self.spin(0,200,100,'%');self.original_volume.setToolTip('100% without a song. Choosing a song sets 30% for audible fight impacts; you can override it.');f.addRow('Original clip audio',self.original_volume)
        self.song.textChanged.connect(lambda value:self.original_volume.setValue(30 if value else 100) if self.original_volume.value()==(100 if value else 30) else None)
        self.effects=self.combo([('Full cinematic • auto grade, impact + speed ramps','pro'),('Clean • cuts + light grading','clean')]);f.addRow('Effects',self.effects)
        self.grade_strength=self.spin(0,150,100,'%');self.grade_strength.setToolTip('Adaptive cinematic contrast, saturation and color balance based on the actual scene. 0 disables the extra grade; 100 recommended.');f.addRow('Color grade strength',self.grade_strength);self.effects.currentIndexChanged.connect(lambda *_:self.grade_strength.setEnabled(self.effects.currentData()=='pro'))
        self.shadow_recovery=self.spin(0,100,80,'%');self.shadow_recovery.setToolTip('Lift dark detail without turning night into daylight. Contrast and vignette are automatically reduced in dark clips. 0 disables the additional shadow lift.');f.addRow('Night shadow recovery',self.shadow_recovery)
        self.sharpness=self.spin(0,100,75,'%');self.sharpness.setToolTip('Luma-only edge sharpening on every selected clip, before titles. No frame blending or additional export pass.');f.addRow('Clip sharpness',self.sharpness)
        self.slow_interpolation=self.combo([('Optical flow • fast CPU (recommended)','motion'),('Optical flow • optimized HQ','motion_hq'),('Optical flow • full quality (very slow)','motion_max'),('Off • repeat original frames','repeat')]);self.slow_interpolation.setToolTip('Optical flow adds missing frames only during actual slow motion. Original source frames are never decimated. Fast uses up to 720px long edge; optimized HQ up to 960px; full quality up to 1920px (slower). Output resolution and native-speed frames are unchanged.');f.addRow('Slow-motion quality',self.slow_interpolation)
        self.flow_scope=self.combo([('Actual slow-motion portions only','slow')]);self.flow_scope.setToolTip('Normal-speed shots, including the ending, always keep native frames. Frame blending is separate and only at clip transitions.');f.addRow('Optical flow scope',self.flow_scope)
        self.slow_interpolation.currentIndexChanged.connect(lambda *_:self.flow_scope.setEnabled(self.slow_interpolation.currentData()!='repeat'))
        self.clip_transition=self.combo([('Auto • hard beat cuts + selective blends','auto'),('Frame blend • every eligible cut','blend'),('None • hard cuts','cut')]);self.clip_transition.setToolTip('Auto protects EVERY detected beat cut in Fight mode. Only non-beat boundaries may blend; manual frame blend can soften beat impacts. Neither changes duration or frame rate.');f.addRow('Clip transition',self.clip_transition)
        self.transition_ms=self.spin(60,500,120,' ms');self.transition_ms.setSingleStep(20);self.transition_ms.setToolTip('Auto uses short blends only at chosen boundaries; the final hit and ramp cuts remain sharp.');f.addRow('Transition duration',self.transition_ms)
        self.protect_transition_titles=QCheckBox('Keep text sharp • skip transitions overlapping titles');self.protect_transition_titles.setChecked(True);f.addRow('',self.protect_transition_titles)
        self.clip_transition.currentIndexChanged.connect(lambda *_:(self.transition_ms.setEnabled(self.clip_transition.currentData() in ('auto','blend')),self.protect_transition_titles.setEnabled(self.clip_transition.currentData() in ('auto','blend'))))

        self.cinematic_accents=QCheckBox('Automatic impact highlights • no shake or strobe');self.cinematic_accents.setChecked(True);f.addRow('',self.cinematic_accents)
        self.effects.currentIndexChanged.connect(lambda *_:self.cinematic_accents.setEnabled(self.effects.currentData()=='pro'))
        self.auto_titles=QCheckBox('AI chooses short titles and the scene to place them on');self.auto_titles.setChecked(True);f.addRow('',self.auto_titles)
        self.auto_title_count=self.spin(1,6,3,' titles');self.auto_title_count.setToolTip('Auto places short distinct editorial titles in suitable windows, avoiding the final hit. Behind-only mode can use fewer if masks fail.');f.addRow('Auto title count',self.auto_title_count)
        self.timed_text=QTextEdit();self.timed_text.setPlaceholderText('OUTPUT seconds, one line per title:\n0-2 | RISE\n9-11 | POWER\n22-25 | THE END');self.timed_text.setMaximumHeight(95);f.addRow('Custom timed text',self.timed_text)
        self.words=QLineEdit();self.words.setPlaceholderText('Your own text • e.g. POWER | FOCUS');self.words.setToolTip('Separate phrases using |. Without |, each word is a separate title.');f.addRow('Your text',self.words)
        self.text_duration=self.spin(1,5,1,' sec');self.text_duration.setToolTip('Each title stays visible for this duration, even across shorter beat-cut clips.');f.addRow('Text duration',self.text_duration)
        self.font_scale=self.spin(25,250,70,'%');self.font_scale.setToolTip('100% = standard title size, 50% smaller, 150% larger. Long words automatically fit the screen.');f.addRow('Font size / scale',self.font_scale)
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
        self.text_mode=self.combo([('Behind only • scan for reliable background','behind'),('Front titles • always visible, no masking','front'),('Auto • behind first; front only for failed titles','auto'),('No text','none')]);self.text_mode.setCurrentIndex(self.text_mode.findData('front'));f.addRow('Text style',self.text_mode)
        self.title_effect=self.combo([('Video inside giant text • fast / no mask','video_text'),('Video text + foreground character • AI','cutout_text'),('Red text behind character • AI','red_text'),('Dark-red background + white text • AI','red'),('Original background + text behind • AI','original')]);self.title_effect.setCurrentIndex(self.title_effect.findData('original'));f.addRow('Title effect',self.title_effect)
        self.model=self.combo([('Anime mask • recommended','isnet-anime'),('Fast mask • low RAM','u2netp'),('Realistic people mask','isnet-general-use')]);self.model.setToolTip('This model separates foreground from background. It is independent of the selected editing AI.');f.addRow('Behind-text mask',self.model)
        self.mask=self.combo([('Fast • update mask every 6 frames',6),('Balanced • every 3 frames',3),('Quality • every frame (slow)',1)]);self.mask.setCurrentIndex(1);f.addRow('Mask speed',self.mask)
        self.require_title=QCheckBox('Require verified behind text (all custom timed titles; otherwise stop)');f.addRow('',self.require_title)
        self.mask_note=QLabel('Behind-only searches the selected timeline, adapts text position/size and never places text over an unverified subject. Auto mode explicitly permits lower-screen front fallback for individual titles that cannot be safely masked.');self.mask_note.setWordWrap(True);self.mask_note.setStyleSheet('color:#aaa;');f.addRow('',self.mask_note)
        setup=QPushButton('AI setup / model help');setup.clicked.connect(self.setup_help);f.addRow('',setup)
        self.title_effect.currentIndexChanged.connect(self.text_changed);self.text_mode.currentIndexChanged.connect(self.text_changed);self.auto_titles.toggled.connect(self.text_changed);self.text_changed()
        self.ratio=self.combo([('9:16 • Shorts','9:16'),('16:9 • Landscape','16:9'),('1:1 • Square','1:1'),('4:5 • Portrait','4:5')]);f.addRow('Aspect ratio',self.ratio)
        self.framing=self.combo([('Fill • crop center','fill'),('Fit • retain whole image','fit')]);f.addRow('Framing',self.framing)
        self.resolution=self.combo([('720p • low memory (recommended)',720),('1080p • Full HD',1080),('480p • quick test',480)]);f.addRow('Resolution',self.resolution)
        self.fps=self.combo([('60 FPS • preserve 60 FPS source',60),('30 FPS • reduced frame rate',30),('24 FPS • reduced frame rate',24)]);self.fps.setCurrentIndex(0);self.fps.setToolTip('60 FPS is the default. Select 30 or 24 only if you explicitly want to reduce the output frame rate.');f.addRow('Frame rate',self.fps)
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
        d['contrast']=self.spin(-100,100,0,'%');d['sharpness']=self.spin(0,100,0,'%')
        d['contrast'].setToolTip('Overlay contrast only; 0 = unchanged.')
        d['sharpness'].setToolTip('Overlay edge sharpness only; 0 = unchanged.')
        form.addRow('Contrast',d['contrast']);form.addRow('Sharpness',d['sharpness'])
        for k in ('scale','x','y','opacity','contrast','sharpness'):d[k].valueChanged.connect(self.refresh_layout)
        d['position'].currentIndexChanged.connect(self.refresh_layout);self.overlays.append(d)
    def overlay_settings(self):
        return [{'path':d['path'].text(),'scale':d['scale'].value(),'position':d['position'].currentData(),'x':d['x'].value(),'y':d['y'].value(),'opacity':d['opacity'].value(),'contrast':d['contrast'].value(),'sharpness':d['sharpness'].value()} for d in self.overlays if d['path'].text()]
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
            # Work on the small preview snapshot, not the original media.
            if d['contrast'].value() or d['sharpness'].value():
                from PIL import Image
                from engine.badass_runtime import adjust_overlay_rgba
                image=pm.scaled(ow,oh,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation).toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                rgba=Image.frombytes('RGBA',(image.width(),image.height()),bytes(image.constBits()),'raw','RGBA',image.bytesPerLine())
                rgba=adjust_overlay_rgba(rgba,d['contrast'].value(),d['sharpness'].value())
                pm=QPixmap.fromImage(QImage(rgba.tobytes(),rgba.width,rgba.height,rgba.width*4,QImage.Format.Format_RGBA8888).copy())
            qp.setOpacity(d['opacity'].value()/100);qp.drawPixmap(QRect(x,y,ow,oh),pm,pm.rect());qp.setOpacity(1)
        qp.end();self.layout_preview.setPixmap(canvas)
        if hasattr(self,'layout_note'):
            pending=any(d['path'].text() and i not in self.thumbnails for i,d in enumerate(self.overlays,1))
            self.layout_note.setText('Preview loading / unavailable for some overlays. Export uses full media.' if pending else 'Layout preview • source start frame and overlay first frames')
    def choose_clip(self):
        path,_=QFileDialog.getOpenFileName(self,'Choose source video','','Video (*.mp4 *.mov *.mkv *.avi *.webm *.m4v);;All files (*)')
        if not path:return
        self.player.stop();self.clip.setText(path);self.start.setText('00:00:00.000');self.end.clear();self.player.setSource(QUrl.fromLocalFile(path));self.player.pause();self.seek.setValue(0)
        self.preview_note.setText('Scrub the source and mark start/end. Time fields can also be typed manually.');self.output.setText(str(Path(path).with_name(Path(path).stem+'_badass.mp4')));self.status.setText('Video ready. Choose optional music, then Auto Edit / Export.');self.refresh_source_thumbnail()
    def choose_song(self):
        path,_=QFileDialog.getOpenFileName(self,'Choose your music','','Audio or video (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.mp4 *.mkv);;All files (*)')
        if path:self.song.setText(path)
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
        self.start.setText(clock(self.player.position()));self.refresh_source_thumbnail()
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
        mode=self.text_mode.currentData();cloud=self.order.currentData()=='story' and self.story_engine.currentData() in ('gemini','ollama','openrouter','fast_local','tinyclip') and self.auto_director.isChecked()
        self.auto_titles.setEnabled(cloud and mode!='none');self.auto_titles.setVisible(cloud)
        self.timed_text.setEnabled(mode!='none');self.require_title.setEnabled(mode in ('behind','auto') and self.title_effect.currentData()!='video_text');self.model.setEnabled(mode in ('behind','auto') and self.title_effect.currentData()!='video_text');self.mask.setEnabled(mode in ('behind','auto') and self.title_effect.currentData()!='video_text');self.mask_note.setVisible(mode in ('behind','auto') and self.title_effect.currentData()!='video_text');self.auto_title_count.setEnabled(cloud and self.auto_titles.isChecked() and mode!='none')
        self.words.setEnabled(mode!='none' and not (cloud and self.auto_titles.isChecked()));self.text_duration.setEnabled(mode!='none');self.font_style.setEnabled(mode!='none');self.font_scale.setEnabled(mode!='none');self.font_file.setEnabled(mode!='none');self.font_browse.setEnabled(mode!='none')
    def python_path(self,need_ai):
        if need_ai:
            p=self.root_path/'.bg-venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
            if p.is_file():return str(p)
        return sys.executable
    def tiny_setup_help(self):
        exe=self.python_path(True);cmd=f'"{exe}" -m pip install onnxruntime tokenizers numpy pillow'
        box=QMessageBox(self);box.setWindowTitle('TinyCLIP local vision');box.setText('Install into the same Python that runs TinyCLIP. The model already downloaded by the standalone scanner is reused from your user profile. No API key or Ollama required.');box.setInformativeText(cmd);copy=box.addButton('Copy install command',QMessageBox.ButtonRole.ActionRole);box.addButton('Close',QMessageBox.ButtonRole.RejectRole);box.exec()
        if box.clickedButton()==copy:QApplication.clipboard().setText(cmd)
    def setup_help(self):
        exe=self.python_path(True);cmd=f'"{exe}" -m pip install "rembg[cpu]" pillow numpy opencv-python-headless'
        box=QMessageBox(self);box.setWindowTitle('Local AI setup');box.setText('AI behind-text uses rembg. If the editor already has a working background remover, its .bg-venv is reused. Otherwise install the runtime once. Models download on first use; Front text requires no AI model.');box.setInformativeText(cmd+'\n\nFast: U2NetP. Anime: ISNet Anime (slower). On 4 GB RAM, choose 720p or 480p and fast masks.');copy=box.addButton('Copy install command',QMessageBox.ButtonRole.ActionRole);box.addButton('Close',QMessageBox.ButtonRole.RejectRole);box.exec()
        if box.clickedButton()==copy:QApplication.clipboard().setText(cmd)
    def set_busy(self,busy):
        self.controls.setEnabled(not busy);self.analyze_btn.setEnabled(not busy);self.render_btn.setEnabled(not busy);self.close_btn.setEnabled(not busy);self.cancel_btn.setEnabled(busy)
        self.open_btn.setEnabled(not busy and self.rendered is not None and Path(self.rendered).is_file())
        if not busy:self.cancel_btn.setText('Cancel');self.text_changed()
    def start_job(self,plan_only):
        if self.process is not None or self._preparing is not None:return
        try:
            source=self.clip.text();song=self.song.text()
            if not source.strip():raise ValueError('Choose a source video first.')
            begin=time_value(self.start.text());end=self.end.text().strip()
            if end and time_value(end)-begin<.5:raise ValueError('Mark at least 0.5 seconds between start and end.')
            if str(self.song_start.text()).strip().lower()!='auto':time_value(self.song_start.text())
            if not self.output.text().strip():raise ValueError('Choose a save path.')
            output=self.output.text().strip()
            if Path(output).suffix.lower()!='.mp4':raise ValueError('Save as an MP4 file.')
            overlays=self.overlay_settings()
            cloud=self.order.currentData()=='story' and self.story_engine.currentData()=='gemini'
            offline=self.order.currentData()=='story' and self.story_engine.currentData()=='ollama'
            router=self.order.currentData()=='story' and self.story_engine.currentData()=='openrouter'
            fast=self.order.currentData()=='story' and self.story_engine.currentData()=='fast_local'
            tiny=self.order.currentData()=='story' and self.story_engine.currentData()=='tinyclip'
            if tiny and self.mood.currentData()=='fight':
                e,z,ft=self.entry_seconds.value(),self.ending_seconds.value(),self.fight_seconds.value()
                if e+z>=self.duration.value() or (ft and e+z+ft!=self.duration.value()):raise ValueError('Entry + Fight + Ending must equal output duration. Fight 0 = Auto remainder.')
            if cloud:
                if not (self.story_key.text().strip() or os.environ.get('GEMINI_API_KEY','').strip()):raise ValueError('Enter your Gemini API key or choose Local Story.')
                import math
                length=(time_value(end)-begin) if end else max(0,self.player.duration()/1000-begin)
                count=max(1,math.ceil(max(0,length-60)/55)+1) if length>0 else None
                estimate=f'Estimated {count} video request(s) + 1 story-selection request.' if count is not None else 'The number of video requests depends on the source length.'
                if self.contact_refine.isChecked():estimate+=' Plus optional dedicated entry reviews and one detailed contact request.'
                if QMessageBox.question(self,'Use Gemini Vision AI?',f'The full marked range will be sent as overlapping compressed SILENT video chunks (60 seconds per chunk). {estimate} Music and original full-resolution video stay on your PC. Longer ranges can be slower and cost more. Temporary errors are retried; matching completed chunk analyses are reused while this dialog is open. Continue?')!=QMessageBox.StandardButton.Yes:return
            if router:
                if not (self.router_key.text().strip() or os.environ.get('OPENROUTER_API_KEY','').strip()):raise ValueError('Enter your OpenRouter API key.')
                import math
                length=(time_value(end)-begin) if end else max(0,self.player.duration()/1000-begin)
                chunk,overlap=(120,8) if length>300 else (60,5)
                count=max(1,math.ceil(max(0,length-chunk)/(chunk-overlap))+1) if length>0 else None
                estimate=f'Estimated {count} image request(s)' + (' + 1 story-selection request' if count>1 else '') if count is not None else 'Request count depends on source length.'
                if QMessageBox.question(self,'Use OpenRouter Vision AI?',f'Ordered timestamped images (0.5 FPS for long ranges, 1 FPS for short ranges) across the selected range will be sent to OpenRouter and its model provider(s). Original full-resolution video and audio remain local. {estimate}. Failed requests and free model retries may consume extra quota. No paid model is selected. Continue?')!=QMessageBox.StandardButton.Yes:return
            self.plan_only=plan_only;self.output_path=None;self.buffer=b'';self.error='';self.diagnostics='';self.last_result=False;self.cancelled=False;self.mask_warnings=[];self.stop_at=None;self.stop_phase=0;self.rendered=None
            self.status.setToolTip('');self.title_summary={}
            argv=[str(self.root_path/'edit_clean.py'),self.clip.text()]
            if self.song.text():argv.append(self.song.text())
            pairs={'start':self.start.text(),'duration':self.duration.value(),'hook':self.hook.currentData(),'order':self.order.currentData(),'repeat-protection':self.repeat_protection.currentData(),'skip-ranges':self.skip_ranges.text(),'entry-range':self.entry_range.text(),'fight-range':self.fight_range.text(),'entry-seconds':self.entry_seconds.value(),'fight-range-2':self.fight_range_2.text(),'end-range':self.end_range.text(),'fight-seconds':self.fight_seconds.value(),'ending-seconds':self.ending_seconds.value(),'timed-text':self.timed_text.toPlainText(),'title-background':self.title_effect.currentData(),'story-engine':self.story_engine.currentData(),'story-model':self.story_model.text().strip(),'mood':self.mood.currentData(),'pacing':self.pacing.currentData(),'song-start':self.song_start.text().strip() or 'auto','song-volume':self.song_volume.value(),'original-volume':self.original_volume.value(),'effects':self.effects.currentData(),'grade-strength':self.grade_strength.value(),'font-scale':self.font_scale.value(),'auto-title-count':self.auto_title_count.value(),'words':self.words.text(),'text-duration':self.text_duration.value(),'font-style':self.font_style.currentData(),'text-mode':self.text_mode.currentData(),'model':self.model.currentData(),'mask-stride':self.mask.currentData(),'mask-fallback':'skip','ratio':self.ratio.currentData(),'framing':self.framing.currentData(),'resolution':self.resolution.currentData(),'fps':self.fps.currentData(),'preset':self.preset.currentData()}
            pairs['shadow-recovery']=self.shadow_recovery.value()
            pairs['sharpness']=self.sharpness.value()
            if not self.scene_detect.isChecked():argv.append('--no-scene-detect')
            argv.append('--action-verify' if self.action_verify.isChecked() else '--no-action-verify')
            pairs['slow-interpolation']=self.slow_interpolation.currentData()
            pairs['flow-scope']=self.flow_scope.currentData()
            pairs['clip-transition']=self.clip_transition.currentData()
            pairs['transition-ms']=self.transition_ms.value()
            if not self.protect_transition_titles.isChecked():argv.append('--blend-over-titles')

            if not self.cinematic_accents.isChecked():argv.append('--no-cinematic-accents')
            if self.require_title.isEnabled() and self.require_title.isChecked():argv.append('--require-behind-title')
            if self.font_file.currentData() and self.text_mode.currentData()!='none':pairs['font']=self.font_file.currentData()
            if cloud:
                argv.append('--allow-story-upload');pairs['story-resume-dir']=self.story_resume.name
                argv.append('--contact-refine' if self.contact_refine.isChecked() else '--no-contact-refine')
                if not self.auto_director.isChecked():argv.append('--no-auto-director')
                elif self.auto_titles.isChecked():argv.append('--auto-text')
            if router:
                argv.append('--allow-story-upload');pairs['openrouter-model']=self.router_model.currentData();pairs['story-resume-dir']=self.story_resume.name
                if self.fast_fallback.isChecked():
                    argv.append('--fast-cloud-fallback');pairs['tinyclip-fps']=self.tiny_sample.currentData()
                    argv.append('--contact-refine' if self.contact_refine.isChecked() else '--no-contact-refine')
                if not self.auto_director.isChecked():argv.append('--no-auto-director')
                elif self.auto_titles.isChecked():argv.append('--auto-text')
            if tiny:
                pairs['tinyclip-fps']=self.tiny_sample.currentData()
                argv.append('--contact-refine' if self.contact_refine.isChecked() else '--no-contact-refine')
                if not self.auto_director.isChecked():argv.append('--no-auto-director')
                elif self.auto_titles.isChecked():argv.append('--auto-text')
            if fast:
                if not self.auto_director.isChecked():argv.append('--no-auto-director')
                elif self.auto_titles.isChecked():argv.append('--auto-text')
            if offline:
                pairs['ollama-sample-fps']=self.local_sample.currentData()
                pairs['ollama-model']='qwen3-vl:2b-instruct'
                pairs['story-resume-dir']=self.story_resume.name
                if not self.auto_director.isChecked():argv.append('--no-auto-director')
                elif self.auto_titles.isChecked():argv.append('--auto-text')
            if end:pairs['end']=end
            for k,v in pairs.items():argv.extend(['--'+k,str(v)])
            for d in overlays:argv.extend(['--overlay',json.dumps(d,ensure_ascii=False)])
            if plan_only:argv.append('--plan-only')
            env=QProcessEnvironment.systemEnvironment()
            if cloud and self.story_key.text().strip():env.insert('GEMINI_API_KEY',self.story_key.text().strip())
            if router and self.router_key.text().strip():env.insert('OPENROUTER_API_KEY',self.router_key.text().strip())
            # Set before NumPy/ORT is imported in the isolated worker. Keep
            # a core available for the editor even on a dual-core laptop.
            for key,value in {'OMP_NUM_THREADS':'2','OPENBLAS_NUM_THREADS':'2','MKL_NUM_THREADS':'2','NUMEXPR_NUM_THREADS':'2','OMP_WAIT_POLICY':'PASSIVE','VIDEOMATE_BACKGROUND_EXPORT':'1'}.items():
                env.insert(key,value)
            need_ai=tiny or (not plan_only and self.text_mode.currentData() in ('behind','auto'))
            label='Starting OpenRouter free vision…' if router else 'Starting Story AI…' if cloud else 'Starting offline Qwen…' if offline else 'Starting TinyCLIP local vision…' if tiny else 'Starting local analysis…'
            cache=self.story_cache if (cloud or router or tiny or offline) else None
            self.progress.setValue(0);self.status.setText('Preparing export • checking files…');self.set_busy(True);self.plan.clear()
            # QMediaPlayer.stop() can synchronously flush the hardware
            # decoder and stall the Windows GUI. Hold the preview paused
            # instead; do not unload/seek an already paused decoder.
            if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:self.player.pause()
            self.stop_thumbnails()
            pending={'queue':queue.Queue(maxsize=1),'cancel':threading.Event(),'lock':threading.Lock(),
                     'argv':argv,'env':env,'need_ai':need_ai,'label':label}
            self._preparing=pending
            root=self.root_path;editor_python=sys.executable
            def prepare():
                # No QWidget or QMediaPlayer access here; all filesystem
                # operations (including slow USB/network paths) run off-GUI.
                folder=None
                try:
                    if not Path(source).is_file():raise ValueError('Choose a valid source video first.')
                    if song and not Path(song).is_file():raise ValueError('Choose a valid music file.')
                    if any(not Path(d['path']).is_file() for d in overlays):raise ValueError('An overlay file is missing.')
                    out=Path(output).expanduser().resolve()
                    if any(out==Path(p).resolve() for p in (source,song,*[d['path'] for d in overlays]) if p):raise ValueError('Save to a different file than your original media.')
                    exists=not plan_only and out.exists()
                    if pending['cancel'].is_set():return
                    if plan_only:folder=Path(tempfile.mkdtemp(prefix='badass_plan_'))
                    else:
                        out.parent.mkdir(parents=True,exist_ok=True)
                        folder=Path(tempfile.mkdtemp(prefix='.badass_job_',dir=out.parent))
                    extra=['--out',str(out),'--work-dir',str(folder),'--cancel-file',str(folder/'cancel.flag')]
                    if cache:
                        cached=folder/'story_cache.json'
                        cached.write_text(json.dumps(cache),encoding='utf-8');extra+=['--story-cache',str(cached)]
                    python=editor_python
                    if need_ai:
                        candidate=root/'.bg-venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
                        if candidate.is_file():python=str(candidate)
                    result=(folder,out,exists,extra,python,'')
                except Exception as exc:
                    result=(folder,None,False,[],None,str(exc))
                with pending['lock']:
                    cancelled=pending['cancel'].is_set()
                    if not cancelled:pending['queue'].put_nowait(result)
                if cancelled and folder:shutil.rmtree(folder,ignore_errors=True)
            threading.Thread(target=prepare,daemon=True,name='auto-edit-prepare').start()
            self.worker_timer.start()
        except Exception as e:
            self._preparing=None;self.cleanup();self.set_busy(False);QMessageBox.warning(self,'Auto Edit',str(e))

    def poll_preparation(self):
        pending=self._preparing
        if pending is None:return
        try:folder,out,exists,extra,python,error=pending['queue'].get_nowait()
        except queue.Empty:return
        self._preparing=None
        self.jobdir=folder
        if error:
            self.worker_timer.stop();self.cleanup();self.set_busy(False)
            self.status.setText('Could not prepare export: '+error)
            QMessageBox.warning(self,'Auto Edit',error);return
        # Overwrite consent stays on the GUI thread; no file is modified
        # until the worker has completed and atomically commits its result.
        if exists:
            self.worker_timer.stop()
            if QMessageBox.question(self,'Replace file?',f'{out.name} already exists. Replace it?')!=QMessageBox.StandardButton.Yes:
                self.cleanup();self.set_busy(False);self.status.setText('Export cancelled. Existing file unchanged.');return
            extra.append('--overwrite')
        self.cancel_path=folder/'cancel.flag';self.output_path=out
        self.status.setText(pending['label'])
        p=QProcess(self);self.process=p;p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        p.setProcessEnvironment(pending['env'])
        # Poll log output at a bounded rate rather than repolishing the
        # window for every line emitted by FFmpeg or the AI model.
        p.finished.connect(lambda code,state:self.finished(code,state) if self.process is p else None)
        p.errorOccurred.connect(lambda error:self.process_error(error) if self.process is p else None)
        p.setWorkingDirectory(str(self.root_path));p.start(python,pending['argv']+extra)
        if self.process is p:self.worker_timer.start()

    def read_output(self):
        if self.process is None:return
        self.buffer+=bytes(self.process.readAllStandardOutput())
        lines=self.buffer.split(b'\n')
        self.buffer=lines.pop()
        for line in lines:self.read_line(line)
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
        ts=p.get('transition_summary') or {}
        if ts:
            rows.append(f'Cinematic direction: {sum(bool(s.get("ramp")) for s in p["shots"])} speed ramps • {sum(s.get("cinematic_accent_at") is not None for s in p["shots"])} impact accents • {ts.get("hard_cuts",max(0,len(p["shots"])-1-ts.get("count",0)))} hard cuts + {ts.get("count",0)} blends • {len(p.get("titles",[]))} titles')
        if any(s.get('edit_phase') for s in p['shots']):
            intro=sum(s['frames'] for s in p['shots'] if s.get('edit_phase')=='entry')/p['fps'];fight=sum(s['frames'] for s in p['shots'] if s.get('edit_phase')=='fight')/p['fps']
            action=sum(s['frames'] for s in p['shots'] if s.get('story_role')=='attack' and s.get('combat_evidence',True))/p['fps']
            ending=sum(s['frames'] for s in p['shots'] if s.get('edit_phase')=='end')/p['fps']
            rows.append(f'COMBAT FIRST: {intro:.2f}s optional entry + {fight:.2f}s fight + {ending:.2f}s final blow/ending ({action:.2f}s estimated attack candidates)' if any(s.get('final_blow') for s in p['shots']) else f'LOCKED STORY: {intro:.2f}s entry/setup + {fight:.2f}s fight + {ending:.2f}s ending ({action:.2f}s predicted/guided action)')
        if any('adaptive_pacing' in s for s in p['shots']):
            rows.append(f'ADAPTIVE AMV: {sum(s.get("adaptive_pacing")=="intense" for s in p["shots"])} rapid action shots • protected final blow')
        if story:
            rows.append(f'Exact Director: {story["engine"].upper()} • {len(story["blocks"])} complete blocks • {story["beat_aligned_hits"]} action anchors aligned to beats')
            if story.get('exact_cuts'):rows.append(f'Exact length: {p["duration"]:.2f}s • {min(s["frames"] for s in p["shots"])/p["fps"]:.2f}–{max(s["frames"] for s in p["shots"])/p["fps"]:.2f}s per clip')
            if story.get('exact_cuts'):rows.append(f'{story.get("chunks",0)} vision windows • {story.get("beat_cuts",0)} actual beat-synced cuts')
            if 'cuts_after_opening' in story:
                rows.append(f'After 3s: {story["beat_cuts_after_opening"]}/{story["cuts_after_opening"]} music-synced boundaries • '+('all detected-beat cuts' if story['cuts_after_opening'] and story['beat_cuts_after_opening']==story['cuts_after_opening'] else 'review beat coverage'))
            elif not story.get('exact_cuts'):rows.append(f'{story.get("beat_cuts",0)} music beat cuts • {story.get("chunks",0)} cloud chunks' if story.get('chunks') else f'{story.get("beat_cuts",0)} music beat cuts')
            for m in (story.get('arc') or {}).get('minute_combat',[]):
                rows.append(f'Combat scan {clock(m["start"]*1000)} → {clock(m["end"]*1000)} | {m["fight_samples"]} combat-like samples ({m.get("dynamic_samples",0)} motion) • evidence {m["evidence"]:.1f}')
            if story.get('semantic_samples'):rows.append(f'TinyCLIP: {story["semantic_samples"]} local samples • shared motion/scene scan')
            if story.get('arc'):
                arc=story['arc'];rows.append(f'Selected encounter: {clock(arc["start"]*1000)} → {clock(arc["end"]*1000)} | action evidence {clock(arc["action_start"]*1000)} → {clock(arc["action_end"]*1000)}')
                if arc.get('final_hit_candidate') is not None:
                    rows.append(f'Final blow candidate: {clock(arc["final_hit_candidate"]*1000)} (estimated)')
                rows.append(f'{story.get("refined_visual_accents",0)} locally refined visual accents; not verified contacts')
            if story.get('local_scan'):rows.append(f'Full local scan: {story["local_scan"]["samples"]} sampled frames • no confirmed semantic entry/contact')
            if story.get('fallback_reason'):rows.append('Cloud fallback: '+story['fallback_reason'])
            if story.get('coverage') and not story.get('local_scan'):
                rows.append(f'Entry candidates across range: {story.get("entry_candidates",0)}')
                arc=story.get('arc') or {};opening=arc.get('opening_window')
                if opening:rows.append(f'Opening source: {clock(opening[0]*1000)} → {clock(opening[1]*1000)}'+(' (manual guide)' if arc.get('entry_guided') else ' (estimated)'))
                elif arc and arc.get('final_hit_candidate') is not None:rows.append('Opening: direct combat, no forced setup.')
                elif arc:rows.append('Opening: no reliable nomination; setup fallback possible.')
                for c in story['coverage']:
                    rows.append(f'{"Entry review" if "entry_review" in c else "Vision scan"} {clock(c["start"]*1000)} → {clock(c["end"]*1000)} | {c.get("candidates",0)} candidates, {c.get("entries",0)} retained entries, {c.get("independent_entries",0)} independent reveals, {c.get("attacks",0)} selected-encounter attack candidates'+(' | '+c["status"] if c.get("status") else ''))
            if story.get('refined_visual_accents') and not story.get('arc'):rows.append(f'{story["refined_visual_accents"]} selected motion accents refined (not confirmed contacts)')
            if story.get('refined_contacts'):rows.append(f'{story["refined_contacts"]} contact timestamps refined using close-up frame scan')
            if story.get('summary'):rows.append('Story: '+story['summary'])
            for b in story['blocks']:
                rows.append(f'{b["role"].upper()}  {clock(b["start"]*1000)} → {clock(b["end"]*1000)} | {b.get("why","")}')
        if p.get('story_cache'):self.story_cache=p['story_cache']
        smart=p.get('smart_remix')
        if smart:
            rows.append(f'Smart Remix: {smart["distinct_scenes_selected"]}/{smart["scenes_analyzed"]} scenes • {smart["similar_scenes_rejected"]} similar scenes rejected • {smart["source_seconds_used"]:.2f}s source used')
        for n,s in enumerate(p['shots'],1):
            rows.append(f'{n:02d}. {clock(s["start"]*1000)} → {clock(s["end"]*1000)} | {s["frames"]/p["fps"]:.2f}s | {s["speed"]:.2f}×'+(' | '+s['fight_stage'] if s.get('fight_stage') else '')+(' | '+s['story_role'] if s.get('story_role') else '')+(' | SPEED RAMP' if s.get('ramp') else ' | SLOW MOTION' if s.get('slow_motion') else '')+(' | MUSIC PUNCH' if s.get('director_effect')=='beat_punch' else '')+(' | grade '+s['grade_profile'] if s.get('grade_profile') else '')+(' | BEAT CUT' if s.get('beat_cut') else '')+(' | IMPACT SHAKE' if s.get('director_effect')=='impact' else ' | CINEMATIC PUSH' if s.get('director_effect')=='push' else '')+(' | '+s['text'] if s.get('text') else ''))
        transition_summary=p.get('transition_summary',{})
        if transition_summary.get('mode')=='blend':
            rows.append(f'FRAME BLEND: {transition_summary.get("count",0)} transitions • target {transition_summary.get("duration_ms",200)} ms • original duration retained')
            if transition_summary.get('protected_title_cuts'):rows.append(f'{transition_summary["protected_title_cuts"]} cuts protected for sharp text')
            for t in p.get('transitions',[]):
                rows.append(f'Blend {t["left"]+1:02d} → {t["right"]+1:02d}: {t["cut_frame"]/p["fps"]:.2f}s • {t["duration"]:.2f}s dissolve')
        for n,shot in enumerate(p['shots'],1):
            if shot.get('interpolation') in ('motion','motion_hq','motion_max'):
                rows.append(f'Flow {n:02d}: OPTICAL FLOW • {shot.get("flow_frames",shot["frames"])/p["fps"]:.2f}s of slowdown only • '+({'motion_hq':'optimized HQ','motion_max':'full quality','motion':'fast CPU'}[shot['interpolation']]))
            elif shot.get('interpolation')=='blend':
                rows.append(f'Flow {n:02d}: frame blend (not optical flow)')
            if shot.get('semantic_cue'):
                rows.append(f"Cue {n:02d}: {shot['semantic_cue']} at {clock(shot['semantic_anchor']*1000)} (AI estimate, not verified contact)")
        if p.get('font'):
            rows.append(f'Font: {p["font"]["style"]} | {p["font"]["font"]} • {p["font"].get("scale",100)}%');self._analyzed_style=p['font']['style'];self.refresh_font_preview()
        if p.get('title_scan') is not None:
            self.title_summary=p['title_scan']
            summary=self.title_summary
            if 'placed' in summary:
                rows.append(f'TEXT RESULT: {summary["placed"]}/{summary.get("requested",0)} titles placed • '+('video inside text, no mask required' if summary.get('effect')=='video_text' else f'{summary.get("verified",0)} behind-mask verified'))
                if 'screened_frames' in summary:rows.append(f'Mask scan: {summary["usable_masks"]}/{summary["screened_frames"]} sampled frames usable')
            else:rows.append(f'TITLES PLANNED: {summary.get("requested",0)} • checked at export')
        for t in p.get('titles',[]):
            fps=p['fps'];begin=t['start_frame']/fps;end=t['end_frame']/fps
            rows.append(f'Text: {t["text"]} | {begin:.2f}s → {end:.2f}s ({end-begin:.2f}s)'+(' • background-space mask verified' if t.get('placement')=='background_space' else ' • behind mask verified' if t.get('mask_verified') else ' • explicit front fallback' if t.get('placement')=='front_fallback' else ''))
        for i,d in enumerate(p.get('overlays',[]),1):rows.append(f'Overlay {i}: {d["name"]} | {d["scale"]:g}% | {d["position"]} | opacity {d["opacity"]:g}% | contrast {d.get("contrast",0):g}% | sharpness {d.get("sharpness",0):g}%')
        rows.extend('Note: '+x for x in p['notices']);self.plan.setPlainText('\n'.join(rows))
    def cancel_job(self):
        pending=self._preparing
        if pending is not None:
            # Cancel immediately even if the disk is temporarily stalled.
            # The preparation thread owns any late-created temporary files.
            self._preparing=None;self.cancelled=True
            with pending['lock']:
                pending['cancel'].set()
                try:result=pending['queue'].get_nowait()
                except queue.Empty:result=None
            if result:self.jobdir=result[0];self.cleanup()
            self.worker_timer.stop();self.set_busy(False)
            self.progress.setValue(0);self.status.setText('Cancelled. Original media unchanged.');return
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
        if self._preparing is not None:self.poll_preparation();return
        self.kill_helpers=[k for k in self.kill_helpers if k.poll() is None]
        p=self.process
        if p is None:self.worker_timer.stop();return
        # QProcess's NotRunning transition is also observed directly; do
        # not rely exclusively on its finished signal.
        if p.state()==QProcess.ProcessState.NotRunning:
            self.finished(p.exitCode(),p.exitStatus());return
        self.read_output()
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
            elif 'placed' in self.title_summary:
                ts=self.title_summary;placed=ts['placed'];wanted=ts.get('requested',0)
                self.status.setText(f'Export complete • {placed}/{wanted} titles placed.'+(' See text result in cut plan.' if placed<wanted else ' Open video to watch your edit.'))
                if self.mask_warnings:self.status.setToolTip('\n'.join(self.mask_warnings))
            elif self.mask_warnings:self.status.setText('Export complete • AI mask warning. See cut plan for details.');self.status.setToolTip('\n'.join(self.mask_warnings))
            else:self.status.setText('Export complete. Open video to watch your edit.')
            return
        if self.cancelled or code==130:
            self.status.setText('Cancelled. Original media unchanged.');self.progress.setValue(0);return
        msg=self.error or self.diagnostics.strip()[-1800:] or 'Worker exited unexpectedly.'
        if any('HTTP '+str(n) in msg for n in (500,502,503,504)):
            msg+='\n\nAutomatic retries were exhausted. Try Analyze/Export again in this same dialog to reuse completed chunks, or select another video-capable model. No partial edit was published.'
        self.status.setText('Auto Edit failed: '+msg);QMessageBox.critical(self,'Auto Edit failed',msg)
    def open_video(self):
        if self.rendered and Path(self.rendered).is_file():QDesktopServices.openUrl(QUrl.fromLocalFile(self.rendered))
    def reject(self):
        if self.process or self._preparing is not None:
            if QMessageBox.question(self,'Cancel Auto Edit?','The edit is still running. Cancel it?')==QMessageBox.StandardButton.Yes:self.cancel_job()
            return
        self.player.stop();self.stop_thumbnails();super().reject()
    def closeEvent(self,event):
        if self.process or self._preparing is not None:event.ignore();self.reject()
        else:self.player.stop();self.stop_thumbnails();event.accept()
