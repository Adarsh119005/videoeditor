"""One idle-time adjustment renderer, with cooperative playback pause."""
import json,os,shutil,subprocess,sys
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QObject,QTimer,QProcess,QEvent,Qt
from PySide6.QtWidgets import (QApplication,QMenu,QDialog,QVBoxLayout,QFormLayout,
                               QComboBox,QCheckBox,QDialogButtonBox,QLabel,QMessageBox)
from engine.render_cache import (RENDER_DIR,MIN_JOB_BYTES,profile,label,specs,lookup,
                                room,adjusted_clip)


class RenderCacheController(QObject):
    def __init__(self,window,button,directory=None):
        super().__init__(window)
        self.window=window;self.project=window.project;self.button=button
        self.directory=Path(directory or RENDER_DIR)
        # Older releases enabled lossless full-clip renders by default.
        # Migrate once: existing projects should open in live adjustment
        # mode too. A later deliberate opt-in remains respected.
        if not self.project.get("render_cache_live_default_v1"):
            self.project["render_cache_auto"]=False
            self.project["render_cache_live_default_v1"]=True
        self.project.setdefault("render_cache_auto",False)
        self.project["render_cache_profile"]=profile(self.project.get("render_cache_profile"))
        self.project.setdefault("render_cache_limit_gb",4)
        self.manual=[];self.failed={};self.active=None;self.task=None
        self.process_paused=False;self.cancelled=False;self.closing=False;self.exporting=False
        self.idle_until=monotonic()+2.0
        self.progress=0.;self.err=self.buffer="";self.last_error=""
        self.states={};self.eligible=0;self.ready=0;self.ready_bytes=0
        self.proc=QProcess(self)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.readyReadStandardError.connect(self._errors)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)
        self.menu=QMenu(button)
        self.auto_action=self.menu.addAction("Auto background render (optional, slow)")
        self.auto_action.setCheckable(True)
        self.auto_action.setChecked(bool(self.project.get("render_cache_auto")))
        self.auto_action.toggled.connect(self.set_auto)
        self.menu.addAction("Render selected clips",self.render_selected)
        self.menu.addAction("Render all adjusted clips",self.render_all)
        self.menu.addAction("Render cache settings…",self.settings)
        self.menu.addSeparator()
        self.menu.addAction("Cancel background render",self.cancel_all)
        self.clear_action=self.menu.addAction("Clear adjustment cache…",self.clear_cache)
        self.button.setMenu(self.menu)
        self.timer=QTimer(self);self.timer.setInterval(650);self.timer.timeout.connect(self.poll);self.timer.start()
        app=QApplication.instance()
        if app is not None:app.installEventFilter(self)
        self._publish("Live adjustments; no pre-render required")

    @property
    def current_profile(self):return profile(self.project.get("render_cache_profile"))

    @property
    def limit_gb(self):
        try:value=int(self.project.get("render_cache_limit_gb",4))
        except (TypeError,ValueError):value=4
        return value if value in (2,4,8,12) else 4

    @property
    def rendering(self):
        return self.active is not None and not self.process_paused and not self.cancelled

    def eventFilter(self,obj,event):
        if self.closing:return False
        typ=event.type()
        if (typ in (QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonRelease,
                    QEvent.Type.KeyPress,QEvent.Type.Wheel)
                or (typ==QEvent.Type.MouseMove and hasattr(event,"buttons")
                    and event.buttons()!=Qt.MouseButton.NoButton)):
            # No polling disk or serializing projects in event/paint handlers.
            self.note_activity()
        return False

    def note_activity(self):
        self.idle_until=monotonic()+1.6
        self.sync_busy()

    def _busy(self):
        w=self.window;e=w.engine
        bg=getattr(w,"bg_controller",None)
        return (self.closing or self.exporting or e.want_play or e.waiting or e.switching
                or e.proxies.working() or bool(bg and bg.busy)
                or getattr(w,"caption_worker",None) is not None
                or monotonic()<self.idle_until)

    def _marker(self,name,present):
        if self.task is None:return
        path=self.task/name
        try:
            if present:path.touch()
            else:path.unlink(missing_ok=True)
        except OSError as exc:
            self.last_error=str(exc)

    def sync_busy(self):
        # Called on the 33ms preview timer as well as user interaction.
        # Pause immediately, but resume only on the slower idle poll after
        # verifying that the job key still matches the edited clip.
        if self.active is not None and not self.process_paused and self._busy():
            self._marker("pause",True)
            self.process_paused=True
            self._publish("Paused for preview / editing")

    def set_exporting(self,value):
        self.exporting=bool(value)
        if value:self.sync_busy()
        else:self.idle_until=monotonic()+.5

    def set_auto(self,value):
        self.project["render_cache_auto"]=bool(value)
        if not value and self.active is not None and not any(uid in self.manual for uid in self._active_ids()):
            self._cancel_current()
        self.note_activity()
        if not value and self.active is None and not self.manual:
            self._live_status()

    def _active_ids(self):
        if not self.active:return []
        # Manual request for the clip currently being rendered.
        return [self.active.clip.get("id")]

    def set_profile(self,value):
        value=profile(value)
        if value!=self.current_profile:
            self.project["render_cache_profile"]=value
            self.failed.clear();self.last_error=""
            self._cancel_current()
        self.note_activity()
        self.poll()

    def settings(self):
        dlg=QDialog(self.window);dlg.setWindowTitle("Adjustment render cache")
        dlg.setMinimumWidth(380)
        body=QVBoxLayout(dlg)
        desc=QLabel("Optional export cache. Adjustments are applied live without rendering the full clip. Cache creation is only useful for repeated exports.")
        desc.setWordWrap(True);body.addWidget(desc)
        form=QFormLayout();body.addLayout(form);p=self.current_profile
        def combo(items,selected):
            box=QComboBox(dlg)
            for display,value in items:box.addItem(display,value)
            box.setCurrentIndex(max(0,box.findData(selected)));return box
        res=combo([(f"{n}p",n) for n in (480,720,1080,1440,2160)],p["resolution"])
        fps=combo([(f"{n} fps",n) for n in (24,25,30,50,60)],p["fps"])
        hq=QCheckBox("High-quality scaling (Lanczos)");hq.setChecked(p["hq_scale"])
        optical=combo([("Off",False),("Balanced (DIS / FFmpeg)","fast"),("Fastest (low-memory motion)","fastest"),
                       ("High quality (FFmpeg, slow)","quality")],p["optical"])
        budget=combo([(f"{n} GB",n) for n in (2,4,8,12)],self.limit_gb)
        form.addRow("Resolution",res);form.addRow("Frame rate",fps)
        form.addRow(hq);form.addRow("Optical Flow (60 fps)",optical)
        form.addRow("Maximum cache storage",budget)
        fps.currentIndexChanged.connect(lambda *_:optical.setEnabled(fps.currentData()==60))
        optical.setEnabled(fps.currentData()==60)
        note=QLabel("Original media stays unchanged. Ready cache can be deleted to recover disk space. "
                    "Heavy grain can require substantial lossless storage.")
        note.setWordWrap(True);body.addWidget(note)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel,dlg)
        buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);body.addWidget(buttons)
        if dlg.exec():
            self.project["render_cache_limit_gb"]=budget.currentData()
            self.set_profile(dict(resolution=res.currentData(),fps=fps.currentData(),
                                  hq_scale=hq.isChecked(),optical=optical.currentData()))

    def _enqueue(self,items):
        ids=[c["id"] for c in items if adjusted_clip(c)]
        if not ids:
            QMessageBox.information(self.window,"Render cache","Select video clips with colour adjustments first.")
            return
        for uid in ids:
            if uid not in self.manual:self.manual.append(uid)
        for s in specs(self.project,self.current_profile):
            if s.clip.get("id") in ids:self.failed.pop(s.key,None)
        self.last_error=""
        self.note_activity()

    def render_selected(self):
        self._enqueue(self.window.selected_objects("video"))

    def render_all(self):
        self._enqueue(self.project.get("clips",[]))

    def cancel_all(self):
        self.manual.clear()
        self.auto_action.setChecked(False)
        self._cancel_current()
        if self.active is None:self._live_status()
        else:self._publish("Cancelling background cache")

    def _cancel_current(self):
        if self.active is not None and not self.cancelled:
            self.cancelled=True
            self._marker("cancel",True)
            self._marker("pause",False)
            self._publish("Cancelling old render")

    def clear_cache(self):
        if self.active is not None or self.exporting:
            QMessageBox.information(self.window,"Render cache","Cancel the active render first.")
            return
        if QMessageBox.question(self.window,"Clear adjustment cache?",
                "Delete derived adjustment caches for all projects? Original videos and projects will not be deleted.")!=QMessageBox.StandardButton.Yes:
            return
        self.auto_action.setChecked(False)
        self.manual.clear()
        for v in self.directory.glob("*.mkv"):
            if len(v.stem)==64 and all(c in "0123456789abcdef" for c in v.stem):
                try:v.unlink();v.with_suffix(".json").unlink(missing_ok=True)
                except OSError:pass
        self.failed.clear();self.last_error="";self.poll()

    def _publish(self,state=""):
        live=self.active is None and not self.project.get("render_cache_auto") and not self.manual
        status="Live adjustments" if live else f"Cache {self.ready}/{self.eligible}"
        if self.active:
            status+=f" · {int(self.progress*100)}%"
            if self.process_paused:status+=" paused"
        if self.button.text()!=status:self.button.setText(status)
        if live:
            hint="Adjustments are live. No full-clip rendering is needed before play or export. Optional export cache is available in this menu."
        else:
            hint=label(self.current_profile)
            if state:hint+="\n"+state
            hint+=f"\nCached adjusted clips: {self.ready}/{self.eligible} (limit {self.limit_gb} GB)."
        if self.last_error:hint+="\n"+self.last_error
        self.button.setToolTip(hint)
        self.clear_action.setEnabled(self.active is None and not self.exporting)
        # Cache indicator is paint-only metadata, never persisted in a project.
        canvas=getattr(getattr(self.window,"timeline",None),"canvas",None)
        if canvas is not None and getattr(canvas,"render_cache_states",None)!=self.states:
            canvas.render_cache_states=dict(self.states);canvas.update()

    def _live_status(self):
        # Avoid repeated source-file stat/hash/cache scans while editing.
        # Export independently checks existing valid caches when requested.
        self.states={}
        self.ready=self.eligible=self.ready_bytes=0
        if self.button.text()!="Live adjustments":
            self._publish("Live adjustments")
        else:
            canvas=getattr(getattr(self.window,"timeline",None),"canvas",None)
            if canvas is not None and getattr(canvas,"render_cache_states",{}):
                self._publish("Live adjustments")

    def poll(self):
        if self.closing:return
        if self.active is None and not self.manual and not self.project.get("render_cache_auto"):
            self._live_status()
            return
        if self._busy():
            self.sync_busy();return
        # Compute current content addresses only while idle. Stale jobs can
        # never become valid for changed adjustments or changed output settings.
        eligible=[c for c in self.project.get("clips",[]) if adjusted_clip(c)]
        current=specs(self.project,self.current_profile)
        by_id={s.clip.get("id"):s for s in current}
        keys={s.key for s in current}
        self.eligible=len(eligible);self.ready=0;self.ready_bytes=0;self.states={}
        waiting=[]
        for c in eligible:
            uid=c.get("id");s=by_id.get(uid)
            if s is None:
                self.states[uid]=("failed",0.);continue
            info=lookup(s,self.directory)
            if info is not None:
                self.ready+=1;self.ready_bytes+=info["bytes"]
                self.states[uid]=("ready",1.)
            elif self.active is not None and self.active.key==s.key and not self.cancelled:
                self.states[uid]=("rendering",self.progress)
            elif s.key in self.failed:self.states[uid]=("failed",0.)
            else:
                self.states[uid]=("queued",0.)
                waiting.append(s)
        if self.active is not None:
            if self.active.key not in keys:
                self._cancel_current()
            elif not self.cancelled and self.process_paused:
                self._marker("pause",False);self.process_paused=False
            self._publish("Rendering adjustments" if not self.cancelled else "Cancelling old render")
            return
        self.manual=[uid for uid in self.manual
                     if uid in by_id and self.states.get(uid,("",0))[0]=="queued"]
        # User-requested IDs ahead of auto candidates; prefer selected clip.
        manual=[s for uid in self.manual for s in waiting if s.clip.get("id")==uid]
        if manual:
            next_spec=manual[0]
        elif self.project.get("render_cache_auto") and waiting:
            selected={c.get("id") for c in self.window.selected_objects("video")}
            next_spec=min(waiting,key=lambda s:0 if s.clip.get("id") in selected else 1)
        else:
            self._publish("Ready" if self.ready==self.eligible else "No pending render")
            return
        self._start(next_spec,keys)

    def _worker_command(self,path):
        worker=Path(__file__).resolve().parents[1]/"engine"/"render_cache_worker.py"
        return sys.executable,[str(worker),str(path)]

    def _start(self,spec,protected):
        ff=shutil.which("ffmpeg");fp=shutil.which("ffprobe")
        try:
            if not ff or not fp:raise ValueError("Install FFmpeg and FFprobe on PATH.")
            budget=room(self.directory,protected,self.limit_gb*1024**3)
            if budget<MIN_JOB_BYTES:raise ValueError("Adjustment cache limit or free-space reserve reached.")
            token=uuid4().hex
            task=self.directory/".jobs"/token
            task.mkdir(parents=True)
            payload={"spec":spec.job(),"directory":str(self.directory),"control":str(task),
                     "max_bytes":budget,"ffmpeg":ff,"ffprobe":fp,"token":token}
            path=task/"job.json";path.write_text(json.dumps(payload,ensure_ascii=False),encoding="utf-8")
            self.active=spec;self.task=task;self.progress=0.;self.cancelled=False
            self.process_paused=False;self.buffer=self.err=self.last_error=""
            self.states[spec.clip["id"]]=("rendering",0.)
            exe,args=self._worker_command(path)
            self.proc.start(exe,args)
            self._publish("Rendering "+spec.clip.get("name","clip"))
        except (OSError,ValueError) as exc:
            self.failed[spec.key]=str(exc);self.last_error=str(exc)
            self.states[spec.clip["id"]]=("failed",0.)
            self._publish("Cache unavailable; normal export remains available")

    def _read(self):
        self.buffer+=bytes(self.proc.readAllStandardOutput()).decode(errors="replace")
        while "\n" in self.buffer:
            line,self.buffer=self.buffer.split("\n",1);line=line.strip()
            if line.startswith("CACHE_PROGRESS="):
                try:
                    n,d=map(int,line.split("=",1)[1].split("/"))
                    self.progress=max(0.,min(1.,n/max(1,d)))
                    if self.active and not self.cancelled:
                        self.states[self.active.clip["id"]]=("paused" if self.process_paused else "rendering",self.progress)
                    self._publish("Paused for preview" if self.process_paused else "Rendering adjustments")
                except (ValueError,KeyError):pass
            elif line.startswith("CACHE_ERROR="):self.last_error=line.split("=",1)[1]

    def _errors(self):
        self.err=(self.err+bytes(self.proc.readAllStandardError()).decode(errors="replace"))[-2000:]

    def _error(self,error):
        if self.active is not None and error==QProcess.ProcessError.FailedToStart:
            self.last_error=self.proc.errorString()
            self._finished(1,QProcess.ExitStatus.CrashExit)

    def _finished(self,code,status):
        if self.active is None:return
        self._read();self._errors()
        active=self.active;cancelled=self.cancelled
        if not cancelled and (code!=0 or lookup(active,self.directory) is None):
            reason=self.last_error or self.err or "Adjustment render did not complete."
            self.failed[active.key]=reason;self.last_error=reason
        if self.task is not None:
            token=self.task.name
            for ext in (".mkv",".json"):
                try:(self.directory/(active.key+".tmp."+token+ext)).unlink(missing_ok=True)
                except OSError:pass
            shutil.rmtree(self.task,ignore_errors=True)
        self.active=self.task=None
        self.process_paused=self.cancelled=False
        self.progress=0.
        if not self.closing:
            self._publish("Waiting for idle")
            self.poll()

    def close(self):
        self.closing=True
        self.timer.stop()
        app=QApplication.instance()
        if app is not None:app.removeEventFilter(self)
        self._cancel_current()
        if self.proc.state()!=QProcess.ProcessState.NotRunning:
            if not self.proc.waitForFinished(1600):
                pid=self.proc.processId()
                if os.name=="nt" and pid:
                    try:subprocess.run(["taskkill","/PID",str(pid),"/T","/F"],
                        capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),timeout=3)
                    except (OSError,subprocess.TimeoutExpired):pass
                else:self.proc.terminate()
                if not self.proc.waitForFinished(1000):
                    self.proc.kill();self.proc.waitForFinished(500)
