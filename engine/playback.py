from time import monotonic
from PySide6.QtCore import QObject, Signal, QUrl, QTimer, Qt
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QWidget, QStackedLayout
from core.editing import locate, duration,main_duration,clip_duration,clip_speed
from core.media import IMAGE_EXT,media_kind
from core import manual_fx as mfx
from pathlib import Path
from core.background import resolved_clip as _resolved_clip

def resolved_clip(clip):
    return _resolved_clip(clip,preview=True)
from widgets.video_surface import VideoSurface
from core.keyframes import evaluate_group
from core.audio_tracks import set_track
from core.tracks import main_clip_audio_muted
from core.audio_mix import preview_gain,main_audio_track
from engine.proxy import ProxyManager, PreviewMedia, PROFILES, MAX_MERGE_MS
from engine.audio_device import AudioDeviceRouter

# Open and seek the next *discontinuous* clip immediately. Native Qt may
# report LoadedMedia before it delivers any image; preroll a muted frame
# if the paused decoder hasn't produced one yet.
PREROLL_MS = 100
FRAME_WAIT_MS = 650
FRAME_TOLERANCE_MS = 100
PROXY_LOOKAHEAD = 5


class Slot:
    """Ek player + uska video widget + audio output."""

    def __init__(self, parent):
        self.widget = VideoSurface()
        self.player = QMediaPlayer(parent)
        self.audio = QAudioOutput(parent)

        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.widget.video)
        self.audio.setVolume(0.7)
        self.mix_gain=1.0
        # Only the active player may emit sound.
        self.audio.setMuted(True)
        parent.audio_router.register(self.audio)

        self.path = None            # abhi kaunsi file loaded hai
        self.ready = False          # media loaded + position set
        self.pending = None         # load hone ke baad is position par jao
        self.swap_on_ready = False
        self.target = None
        self.frame_ready = False
        self.prepare_id = 0
        self.priming = False
        self.prepared_index = None
        self.prepared_media = None
        self.prepared_signature = None

    def reset_target(self, target):
        self.prepare_id += 1
        self.target = target
        self.frame_ready = False
        self.priming = False
        self.widget.invalidate_frames(expect_new=True)

    def load(self, path, target):
        self.reset_target(target)
        self.audio.setMuted(True)
        self.path = path
        self.ready = False
        self.pending = target
        self.player.setSource(QUrl.fromLocalFile(path))

    def clear(self):
        self.reset_target(None)
        self.prepared_index = self.prepared_media = self.prepared_signature = None
        self.widget.set_preroll(False)
        self.audio.setMuted(True)
        self.path = None
        self.ready = False
        self.pending = None
        self.swap_on_ready = False
        self.player.stop()
        self.player.setSource(QUrl())


class Volume:
    """editor_window ke `engine.audio.setVolume()` ke liye:
    dono players ki volume ek saath badalta hai."""

    def __init__(self, slots):
        self.slots = slots
        self.master=0.7

    def setVolume(self, v):
        self.master=float(v)
        for s in self.slots:
            s.audio.setVolume(min(1.,max(0.,v*s.mix_gain)))


class Playback(QObject):

    changed = Signal(int)
    error = Signal(str)
    playbackStateChanged = Signal(object)
    activeChanged = Signal()
    previewChanged = Signal()

    def __init__(self, project, parent=None):
        super().__init__(parent)

        self.project = project
        self.preview_quality = project.get("preview_quality", "Medium")
        self.proxies = ProxyManager(self)
        self.proxies.ready.connect(self._proxy_ready, Qt.ConnectionType.QueuedConnection)
        self._clip_media = None
        self._proxy_pending_switch = False
        self._deferred_proxy = False
        self._stopping = False
        self._at_end = False

        self.audio_router = AudioDeviceRouter(self)

        # Do players: active (dikh raha) aur standby (next clip ready)
        self.a = Slot(self)
        self.b = Slot(self)
        self.active = self.a
        self.standby = self.b
        self.standby.widget.set_preview_active(False)

        self.audio = Volume((self.a, self.b))

        # UI isko use karega (pehle QVideoWidget tha).
        # StackAll: dono widgets visible rehte hain (frames milte rehte hain),
        # current widget upar raise hota hai.
        self.widget = QWidget()
        self.stack = QStackedLayout(self.widget)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        self.stack.addWidget(self.a.widget)
        self.stack.addWidget(self.b.widget)
        self.stack.setCurrentWidget(self.a.widget)

        self.t = 0
        self._preview_anchor = monotonic()
        self.index = None
        self._clip_binding = None
        self.want_play = False
        self.static_mode=False
        self.static_t=0
        self.static_end=0
        self.static_anchor=monotonic()

        self.switching = False
        self.advance_pending = False
        self.waiting = False        # naya clip ready hone ka intezaar
        self.generation = 0
        self.seek_id = 0
        # Separate user seeks from automatic, continuous clip transitions.
        self.audio_seek_serial = 0
        self.preload_for = None
        self.animation_timer = QTimer(self)

        self.animation_timer.setInterval(33)

        self.animation_timer.timeout.connect(
            self.update_animation
        )

        self.animation_timer.start()

        for slot in (self.a, self.b):
            slot.player.positionChanged.connect(
                lambda pos, s=slot: self.position(s, pos)
            )
            slot.player.mediaStatusChanged.connect(
                lambda st, s=slot: self.status(s, st)
            )
            slot.player.playbackStateChanged.connect(
                lambda st, s=slot: self.state_changed(s, st)
            )
            slot.widget.filterError.connect(self.error.emit)
            slot.widget.video.videoSink().videoFrameChanged.connect(
                lambda frame, s=slot: self._slot_frame(s,frame)
            )
            slot.player.errorOccurred.connect(
                lambda e, msg, s=slot: self.media_error(s,msg)
            )

    # ---------------- HELPERS ----------------

    def _base_media(self, clip):
        return _resolved_clip(clip, preview=self.preview_quality != "Full")

    def _preview_media(self, index, priority=False, request=True):
        clips = self.project["clips"]
        path, media_in, media_out = self._base_media(clips[index])
        original = PreviewMedia(path, media_in, media_out)
        clip=clips[index]
        if media_kind(clip)=='video' and (mfx.preview_motion(clip) or mfx.has_visual(clip)):
            prior=self._base_media(clips[index-1]) if index and mfx.transition(clip)!='none' else None
            return self.proxies.resolve_manual(path,media_in,media_out,self.preview_quality,
                                               clip,prior,priority=priority,request=request)
        if self.preview_quality not in PROFILES or Path(path).suffix.lower() in IMAGE_EXT:
            return original
        # Adjacent, contiguous splits share a single proxy. This preserves
        # the existing seamless same-file transition rather than decoding
        # a new file at every cut. Noncontiguous trims are independent.
        a,b = media_in,media_out
        for n in range(index-1,-1,-1):
            pp,aa,bb = self._base_media(clips[n])
            if pp != path or bb != a:
                break
            a = aa
            if b-a > MAX_MERGE_MS: break
        if b-a <= MAX_MERGE_MS:
            for n in range(index+1,len(clips)):
                pp,aa,bb = self._base_media(clips[n])
                if pp != path or aa != b:
                    break
                b = bb
                if b-a > MAX_MERGE_MS: break
        span = (a,b) if b-a <= MAX_MERGE_MS else (media_in,media_out)
        return self.proxies.resolve(path, media_in, media_out, self.preview_quality,
                                    span=span, priority=priority, request=request)

    def set_preview_quality(self, quality):
        if quality not in (*PROFILES, "Full"):
            return
        changed = quality != self.preview_quality
        self.preview_quality = quality
        for slot in (self.a,self.b):
            slot.widget.set_preview_quality(quality)
        if changed:
            self.proxies.change_quality(quality)
            if self.index is not None and not self.static_mode:
                self.seek(self.t, self.want_play)
        self.previewChanged.emit()

    def _signature(self,index):
        clip=self.project["clips"][index]
        prior=(self._base_media(self.project['clips'][index-1]),self.project['clips'][index-1].get('id')) if index and mfx.transition(clip)!='none' else None
        return (*self._base_media(clip), self.preview_quality,
                clip.get("id"), clip_speed(clip),clip.get("audio_track",0),mfx.signature(clip),prior)

    @staticmethod
    def _media_rate(clip,media):
        # Retimed preview files already contain slowed video and corrected
        # audio. Playing them at clip_speed again would double-slow both.
        return 1.0 if media is not None and media.retimed else clip_speed(clip)

    def request_manual_previews(self,targets):
        wanted={c.get('id') for c in targets}
        for i,c in enumerate(self.project.get('clips',[])):
            if c.get('id') in wanted and (mfx.preview_motion(c) or mfx.has_visual(c)):
                self._preview_media(i,priority=True)

    def _valid_index(self, index):
        return index is not None and 0 <= index < len(self.project.get("clips", []))

    def _bound_clip_valid(self):
        # Index alone is insufficient: deleting/reordering an earlier clip
        # can leave a different clip at the same numeric index.
        return self._valid_index(self.index) and self._clip_binding == self._signature(self.index)

    def invalidate_timeline(self):
        """Detach old transport state before inspecting a structurally edited timeline."""
        self._at_end=False
        self.generation += 1
        self.seek_id += 1
        self.index = None
        self._clip_binding = None
        self._clip_media = None
        self._proxy_pending_switch = self._deferred_proxy = False
        self.preload_for = None
        self.advance_pending = self.waiting = self.switching = False
        # Keep a fully loaded decoder reusable, but cancel an unfinished
        # load and invalidate all pending swap/preroll callbacks.
        for slot in (self.a, self.b):
            slot.swap_on_ready = False
            slot.prepare_id += 1
            slot.priming = False
            slot.prepared_index = slot.prepared_media = slot.prepared_signature = None
            if slot.pending is not None:
                slot.clear()
        self.pause(refresh_proxy=False)

    def _prepared_for(self,slot,index):
        return (self._valid_index(index) and slot.prepared_index==index and slot.prepared_media is not None
                and slot.path==slot.prepared_media.path
                and slot.prepared_signature==self._signature(index)
                and not (slot.prepared_media.state=="proxy" and self.proxies.is_rejected(slot.prepared_media.key)))

    def _continuous_choice(self,old_index,old_media,index,chosen):
        """Reuse just a genuinely contiguous source range, not any same file."""
        if not self._valid_index(old_index) or not self._valid_index(index) or old_media is None or old_index+1!=index:
            return None
        if old_media.manual or chosen.manual:return None
        a,b=self.project["clips"][old_index:index+1]
        pa,_,ae=self._base_media(a)
        pb,bs,be=self._base_media(b)
        if (pa!=pb or ae!=bs or a.get("audio_track",0)!=b.get("audio_track",0)
                or abs(clip_speed(a)-clip_speed(b))>1e-6):
            return None
        if old_media.path==chosen.path and old_media.media_out==chosen.media_in:
            return chosen
        # A freshly generated proxy must not interrupt an already-open,
        # contiguous original stream during playback.
        if old_media.path==pa and old_media.state!="proxy":
            return PreviewMedia(pb,bs,be,
                                "preparing" if chosen.state=="proxy" else chosen.state,
                                chosen.key)
        return None

    def _proxy_ready(self, key):
        if self._stopping or self._at_end:
            return
        if self.index is not None and not self._bound_clip_valid():
            self.invalidate_timeline()
            return
        chosen = self._clip_media
        if chosen and chosen.key==key and self.index is not None and not self.static_mode:
            new=self._preview_media(self.index,request=False)
            if new.path!=chosen.path:
                if self.want_play:
                    # Keep the playing decoder and timestamp mapping fixed.
                    self._deferred_proxy=True
                elif self.waiting or self.switching:
                    self._proxy_pending_switch=True
                else:
                    self.seek(self.t,False)
                    return
            elif new.state!=chosen.state:
                self._clip_media=new
        # Never discard a ready first frame at a cut just because the cache
        # finished in the background. While paused we can safely upgrade it.
        if not self.want_play and not self.waiting and not self.switching:
            self.preload_next()
        self.previewChanged.emit()

    def _schedule_next_proxy(self,index):
        # Several very short cuts may need separate cached files. Prepare
        # them in timeline order with the existing single bounded worker.
        if not self._valid_index(index):
            return
        count=2 if self.want_play else PROXY_LOOKAHEAD
        for n in range(index+1,min(len(self.project["clips"]),index+1+count)):
            self._preview_media(n)

    def update_animation(self):
        if self.static_mode and self.want_play:
            self.t=self.preview_time()
            if self.t>=self.static_end:
                if self.t>=duration(self.project):
                    self._finish_preview(duration(self.project))
                else:
                    self.seek(self.t,True,continuous=True)
                return
            self.changed.emit(self.t)
        if not self.want_play:
            return

        if self.waiting or self.switching:
            return

        if self.index is None:
            return

        clips = self.project["clips"]

        if not 0 <= self.index < len(clips):
            return

        clip = clips[self.index]

        # positionChanged can arrive relatively infrequently on some Qt
        # backends. Poll the actual media clock near the cut as well.
        if self._clip_media and self.clock_running() and not self.advance_pending:
            if self.active.player.position()>=self._clip_media.media_out:
                self.queue_advance()
                return

        if not any(frames for group in clip.get("keyframes", {}).values()
                   for frames in group.values()):
            return

        local_time = max(
            0,
            min(
                self.preview_time() - self.clip_start(self.index),
                clip_duration(clip)
            )
        )

        video_settings = evaluate_group(
            clip,
            "video",
            local_time
        )

        adjustments = evaluate_group(
            clip,
            "adjustments",
            local_time
        )

        self.active.widget.apply_settings(
            video_settings,
            adjustments
        )
    def preview_time(self):
        """Smooth overlay/keyframe clock between coarse QMediaPlayer signals.

        Audio transport continues using actual player positions, not this
        visual-only interpolation. Stop estimating on seek, pause or stall.
        """
        if self.static_mode:
            if not self.want_play: return int(self.t)
            return min(self.static_end,int(self.static_t+(monotonic()-self.static_anchor)*1000))
        if (not self.want_play or self.waiting or self.switching
                or self.advance_pending or self.index is None
                or self.active.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
                or self.active.player.mediaStatus() in (
                    QMediaPlayer.MediaStatus.StalledMedia,
                    QMediaPlayer.MediaStatus.LoadingMedia,
                    QMediaPlayer.MediaStatus.EndOfMedia,
                    QMediaPlayer.MediaStatus.InvalidMedia)):
            return int(self.t)
        clips = self.project.get("clips", [])
        if not 0 <= self.index < len(clips):
            return int(self.t)
        clip = clips[self.index]
        end = self.clip_start(self.index) + clip_duration(clip)
        delta = max(0, min(220, int((monotonic()-self._preview_anchor)*1000)))
        return min(end, int(self.t) + delta)

    @property
    def player(self):
        """Purane code ke liye: hamesha active player."""
        return self.active.player

    def state_changed(self, slot, state):
        # Sirf active player ka state UI ko bhejo
        if slot is self.active and not self.static_mode and not self._at_end and not self._stopping:
            self.playbackStateChanged.emit(state)

    def clock_running(self):
        return self.want_play and not self.waiting and not self.switching and (
            self.static_mode or (self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState and
                self.player.mediaStatus() not in (QMediaPlayer.MediaStatus.StalledMedia,QMediaPlayer.MediaStatus.LoadingMedia,
                  QMediaPlayer.MediaStatus.InvalidMedia,QMediaPlayer.MediaStatus.NoMedia,QMediaPlayer.MediaStatus.EndOfMedia)))

    def enter_static(self,path,end,clip=None):
        self.static_mode=True
        self._clip_media=None
        self.static_t=self.t;self.static_end=end;self.static_anchor=monotonic()
        self.active.audio.setMuted(True);self.standby.audio.setMuted(True)
        self.active.clear();self.standby.clear()
        self.active.widget.set_static(path)
        if clip:
            local=max(0,self.t-self.clip_start(self.index))
            self.active.widget.apply_settings(evaluate_group(clip,"video",local),
                                              evaluate_group(clip,"adjustments",local))
        else:
            self.active.widget.apply_settings({}, {})
        self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PlayingState if self.want_play else QMediaPlayer.PlaybackState.PausedState)
        self.changed.emit(self.t)
        self.previewChanged.emit()
        if self.index is not None:
            self._schedule_next_proxy(self.index)
            self.preload_next()

    def clip_start(self, index):
        return sum(
            clip_duration(x)
            for x in self.project["clips"][:index]
        )


    def _configure_slot(self,slot,index,local_time):
        clip=self.project["clips"][index]
        set_track(slot.player,clip.get("audio_track",0))
        media=self._clip_media if slot is self.active and index==self.index else slot.prepared_media
        speed=self._media_rate(clip,media)
        if abs(slot.player.playbackRate()-speed)>1e-6:
            slot.player.setPlaybackRate(speed)
        slot.audio.setMuted(self.static_mode or slot is not self.active
                           or main_clip_audio_muted(self.project,clip))
        self.apply_audio_volume(clip,local_time,slot)
        slot.widget.apply_settings(evaluate_group(clip,"video",local_time),
                                   evaluate_group(clip,"adjustments",local_time))

    def apply_clip_settings(self):
        if self.index is not None and 0<=self.index<len(self.project["clips"]):
            self._configure_slot(self.standby if self.waiting else self.active,
                                 self.index,max(0,self.t-self.clip_start(self.index)))

    def refresh_track_mute(self):
        """Update sound immediately without pausing, seeking or reloading video."""
        clips = self.project.get("clips", [])
        muted = (self._at_end or self.static_mode or self.waiting or self.index is None
                 or not 0 <= self.index < len(clips))
        if not muted:
            muted = main_clip_audio_muted(self.project, clips[self.index])
        self.active.audio.setMuted(bool(muted))
        self.standby.audio.setMuted(True)

    def apply_audio_volume(self,clip,local_time,slot=None):
        slot=slot or self.active
        length=max(1,clip_duration(clip))
        slot.mix_gain=preview_gain(clip,main_audio_track(self.project),local_time,length)
        slot.audio.setVolume(min(1,self.audio.master*slot.mix_gain))

    def swap_slots(self):
        old=self.active
        self.active,self.standby=self.standby,self.active
        old.audio.setMuted(True)
        old.player.pause()
        old.widget.set_preview_active(False)
        self.active.priming=False
        self.apply_clip_settings()
        self.active.widget.set_preview_active(True)
        self.stack.setCurrentWidget(self.active.widget)
        self._preview_anchor=monotonic()
        # Resume the already-decoded player before emitting UI callbacks.
        if self.want_play:
            self.active.player.play()
        else:
            self.active.player.pause()

    def media_error(self,slot,message):
        if self._stopping or self._at_end:
            return
        failed=slot.prepared_media
        if slot is self.standby and not slot.swap_on_ready:
            if failed and failed.state=="proxy":
                self.proxies.reject(failed.key)
            slot.clear()
            self.preload_for=None
            return
        chosen=self._clip_media
        if (self._bound_clip_valid() and chosen and chosen.state=="proxy" and
                slot.path==chosen.path and (slot is self.active or slot.swap_on_ready)):
            self.proxies.reject(chosen.key)
            playing=self.want_play
            slot.ready=False;slot.pending=None;slot.path=None;slot.swap_on_ready=False
            self.waiting=False
            generation=self.generation
            QTimer.singleShot(0,lambda:self.seek(self.t,playing)
                              if not self._stopping and self.generation==generation else None)
            return
        if slot is self.active or slot.swap_on_ready:
            self.waiting=False
            self.want_play=False
            self.advance_pending=False
            self.active.player.pause()
            self.error.emit(message)
        slot.ready=False
        slot.pending=None
        slot.path=None
        slot.swap_on_ready=False

    def finish_swap(self,slot,seek_id,force=False):
        if (self._stopping or seek_id!=self.seek_id or slot is not self.standby
                or not slot.swap_on_ready or not slot.ready
                or (not force and not slot.frame_ready)):
            return
        if not self._bound_clip_valid() or not self._prepared_for(slot,self.index):
            self.invalidate_timeline()
            return
        slot.swap_on_ready=False
        self.waiting=False
        old_switching=self.switching
        self.switching=True
        self.swap_slots()
        self.switching=old_switching
        self.activeChanged.emit()
        self.previewChanged.emit()
        if self._proxy_pending_switch:
            self._proxy_pending_switch=False
            if self._clip_media:
                key=self._clip_media.key
                QTimer.singleShot(0,lambda k=key:self._proxy_ready(k))
        self._queue_preload()

    def _queue_preload(self):
        generation=self.generation
        QTimer.singleShot(0,lambda:self.preload_next()
                          if not self._stopping and generation==self.generation
                          and not self.waiting and not self.switching else None)

    def _slot_frame(self,slot,frame):
        if (self._stopping or self._at_end or slot is not self.standby or not slot.ready or slot.pending is not None
                or slot.frame_ready or slot.target is None or not frame.isValid()):
            return
        # Ignore a delayed frame belonging to the old seek where the decoder
        # exposes frame timestamps. Some backends report -1 (unknown).
        stamp=frame.startTime() if hasattr(frame,"startTime") else -1
        if stamp>=0:
            end=frame.endTime() if hasattr(frame,"endTime") else -1
            if (stamp>1000*(slot.target+FRAME_TOLERANCE_MS)
                    or max(stamp,end)<1000*(slot.target-FRAME_TOLERANCE_MS)):
                return
        elif abs(slot.player.position()-slot.target)>FRAME_TOLERANCE_MS:
            return
        slot.frame_ready=True
        if slot.priming:
            slot.priming=False
            slot.player.pause()
        if slot.swap_on_ready:
            sid=self.seek_id
            QTimer.singleShot(0,lambda:self.finish_swap(slot,sid))

    def _prime_slot(self,slot,token):
        if (self._stopping or self._at_end or slot is not self.standby or token!=slot.prepare_id
                or not slot.ready or slot.frame_ready or slot.priming):
            return
        slot.audio.setMuted(True)
        slot.priming=True
        slot.player.play()

    def _frame_timeout(self,slot,token,sid=None):
        if self._stopping or self._at_end or slot is not self.standby or token!=slot.prepare_id:
            return
        if sid is not None and sid!=self.seek_id:
            return
        if slot.priming:
            slot.priming=False
            slot.player.pause()
        if slot.swap_on_ready and slot.ready:
            # Backend-specific fallback: some decoders won't deliver a
            # paused frame. Never deadlock transport waiting for a signal.
            self.finish_swap(slot,self.seek_id,force=True)

    def _wait_for_frame(self,slot):
        if slot.frame_ready:
            sid=self.seek_id
            QTimer.singleShot(0,lambda:self.finish_swap(slot,sid))
        elif slot.ready:
            token,sid=slot.prepare_id,self.seek_id
            self._prime_slot(slot,token)
            QTimer.singleShot(FRAME_WAIT_MS,lambda:self._frame_timeout(slot,token,sid))

    def _prepare_position(self,slot,target):
        # Pause before seeking so Qt can render a frame even though standby
        # has never been played. No seek happens at a prepared cut.
        slot.reset_target(target)
        slot.audio.setMuted(True)
        slot.player.pause()
        if slot.player.position()!=target:
            slot.player.setPosition(target)
        # A new source at offset zero still needs an actual frame callback.
        token=slot.prepare_id
        QTimer.singleShot(PREROLL_MS,lambda:self._prime_slot(slot,token))
        QTimer.singleShot(FRAME_WAIT_MS,lambda:self._frame_timeout(slot,token))
        if slot.swap_on_ready and slot.frame_ready:
            self._wait_for_frame(slot)

    def _prepare_slot(self,slot,index,media,target):
        clip=self.project["clips"][index]
        slot.prepared_index=index
        slot.prepared_media=media
        slot.prepared_signature=self._signature(index)
        if slot.widget.static_mode:
            slot.widget.clear_static()
        slot.widget.set_preroll(True)
        # Store the target before setSource: LoadedMedia may be synchronous.
        if slot.path==media.path and slot.ready:
            offset=max(0,round((target-media.media_in)/self._media_rate(clip,media)))
            self._configure_slot(slot,index,offset)
            if slot.frame_ready and slot.target==target and abs(slot.player.position()-target)<=FRAME_TOLERANCE_MS:
                if slot.swap_on_ready:
                    self._wait_for_frame(slot)
            else:
                self._prepare_position(slot,target)
        elif slot.path==media.path and slot.pending is not None:
            slot.pending=target
            slot.target=target
        else:
            slot.load(media.path,target)

    def stop(self):
        self._stopping = True
        self.want_play = False
        self.animation_timer.stop()
        self.audio_router.close()
        self.proxies.close()
        for slot in (self.a, self.b):
            slot.prepare_id+=1
            slot.player.stop()
            slot.player.setSource(QUrl())
            slot.widget.shutdown()

    # ---------------- SEEK ----------------

    def seek(self,t,play=None,continuous=False):
        if self._stopping:return
        self._at_end=False
        previous_index,previous_media=(self.index,self._clip_media) if continuous and self._bound_clip_valid() else (None,None)
        self._proxy_pending_switch=False
        self._deferred_proxy=False
        if not continuous:
            self.audio_seek_serial+=1
            self.preload_for=None
        self.generation+=1
        self.seek_id+=1
        self.advance_pending=False
        self.waiting=False
        self.a.swap_on_ready=self.b.swap_on_ready=False
        if play is not None:
            self.want_play=play
        total=duration(self.project)
        self.t=max(0,min(int(t),total))
        self._preview_anchor=monotonic()
        if self.t>=total:
            self._finish_preview(total)
            return
        hit=locate(self.project,self.t)
        if not hit:
            self.index=None
            self._clip_binding=None
            self.enter_static(None,total)
            return
        i,c,start=hit
        self._clip_binding=self._signature(i)
        chosen=self._preview_media(i,priority=True)
        fresh=chosen
        act,sb=self.active,self.standby
        same_stream=self._continuous_choice(previous_index,previous_media,i,chosen) if continuous else None
        if same_stream is not None:
            chosen=same_stream
        elif continuous and self._prepared_for(sb,i):
            # Freeze path + source offset at preparation time. A new proxy
            # completing at the boundary cannot invalidate this decoder.
            chosen=sb.prepared_media
        self._clip_media=chosen
        self._deferred_proxy=(chosen.path!=fresh.path and fresh.state=="proxy")
        path,media_in,media_out=chosen.path,chosen.media_in,chosen.media_out
        if Path(path).suffix.lower() in IMAGE_EXT:
            self.index=i
            self.enter_static(path,start+clip_duration(c),c)
            return
        if self.static_mode:
            self.static_mode=False
            if sb.widget.static_mode:
                sb.widget.clear_static()
        target=int(media_in+round((self.t-start)*self._media_rate(c,chosen)))
        self.switching=True
        self.index=i
        swapped=False
        # A same-file jump over trimmed-out footage is a hard cut: use the
        # independently pre-seeked standby decoder, not the playing decoder.
        if act.path==path and (not continuous or same_stream is not None):
            self._configure_slot(act,i,self.t-start)
            pos=act.player.position()
            seamless=(continuous and same_stream is not None and target<=pos<media_out
                      and act.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState)
            if seamless:
                self.t=start+round((pos-media_in)/self._media_rate(c,chosen))
            elif pos!=target:
                act.widget.invalidate_frames(expect_new=True)
                act.player.setPosition(target)
            if self.want_play:
                if act.player.playbackState()!=QMediaPlayer.PlaybackState.PlayingState:
                    act.player.play()
            else:
                act.player.pause()
        else:
            prepared=(self._prepared_for(sb,i) and sb.path==path
                      and sb.target==target and sb.ready and sb.frame_ready
                      and abs(sb.player.position()-target)<=FRAME_TOLERANCE_MS)
            if prepared:
                self.swap_slots()
                swapped=True
            else:
                act.player.pause()
                self.waiting=True
                sb.swap_on_ready=True
                self._prepare_slot(sb,i,chosen,target)
                if sb.ready:
                    self._wait_for_frame(sb)
        self.switching=False
        if swapped:
            self.activeChanged.emit()
        self.changed.emit(self.t)
        self.apply_clip_settings()
        self._schedule_next_proxy(i)
        self.previewChanged.emit()
        if not self.waiting:
            self.preload_next()

    # ---------------- PRELOAD ----------------

    def preload_next(self):
        if self._stopping or self._at_end or self.waiting or self.switching or self.index is None:
            return
        clips=self.project["clips"]
        if not self._bound_clip_valid():
            return
        if (self.want_play and self.preload_for is not None
                and self.index<self.preload_for<len(clips)
                and self._prepared_for(self.standby,self.preload_for)):
            return
        prev_index=self.index
        prev_media=self._clip_media
        for nxt in range(self.index+1,len(clips)):
            chosen=self._preview_media(nxt)
            if Path(chosen.path).suffix.lower() in IMAGE_EXT:
                # No decoder is needed for this still. Its next video will
                # be warmed as soon as the still becomes active.
                return
            same=self._continuous_choice(prev_index,prev_media,nxt,chosen)
            if same is not None:
                prev_index,prev_media=nxt,same
                continue
            sb=self.standby
            if self._prepared_for(sb,nxt):
                if self.want_play or sb.prepared_media.path==chosen.path:
                    self.preload_for=nxt
                    return
            self.preload_for=nxt
            self._prepare_slot(sb,nxt,chosen,chosen.media_in)
            return

    # ---------------- MEDIA STATUS ----------------
    def status(self,slot,status):
        if self._stopping:
            return
        if self._at_end:
            # A standby decoder can finish loading after the timeline ended.
            # Keep it reusable, but do not seek, preroll or swap it now.
            if status in (QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia) and slot.pending is not None:
                slot.pending=None;slot.ready=True;slot.frame_ready=False
            return
        if status in (QMediaPlayer.MediaStatus.LoadedMedia,
                      QMediaPlayer.MediaStatus.BufferedMedia):
            if slot.pending is None:
                return
            target=slot.pending
            slot.pending=None
            slot.ready=True
            index=slot.prepared_index
            if not self._prepared_for(slot,index):
                if slot.swap_on_ready:
                    self.invalidate_timeline()
                slot.clear()
                return
            if self._valid_index(index):
                media=slot.prepared_media
                local=max(0,round((target-media.media_in)/self._media_rate(self.project["clips"][index],media)))
                self._configure_slot(slot,index,local)
            self._prepare_position(slot,target)
        elif status==QMediaPlayer.MediaStatus.EndOfMedia:
            if (slot is self.active and self.want_play and not self.static_mode
                    and not self.switching and not self.waiting and slot.pending is None):
                self.queue_advance()

    def resume_playback(self):

        if (
            self.want_play
            and not self.waiting
            and self.active.pending is None
        ):
            self.active.player.play()

    # ---------------- QUEUE NEXT CLIP ----------------

    def queue_advance(self):

        if self._stopping or self._at_end or not self.want_play or self.advance_pending or self.switching:
            return

        self.advance_pending = True
        generation = self.generation

        QTimer.singleShot(
            0,
            lambda: self.advance(generation)
        )

    # ---------------- NEXT CLIP ----------------

    def advance(self, generation=None):

        if (
            generation is not None
            and generation != self.generation
        ):
            return

        self.advance_pending = False

        if not self.want_play or not self._bound_clip_valid():
            return

        clips = self.project["clips"]

        next_index = self.index + 1

        if next_index >= len(clips):
            end=main_duration(self.project)
            if end<duration(self.project):
                self.seek(end,True,continuous=True)
            else:
                self._finish_preview(end)
            return

        self.seek(self.clip_start(next_index), True, continuous=True)

    def _finish_preview(self,total):
        """One terminal transport state; no decoder teardown from EOF callbacks."""
        if self._stopping:return
        self._at_end=True
        self.want_play=False
        self.generation+=1
        self.seek_id+=1
        self.advance_pending=self.waiting=self.switching=False
        self._proxy_pending_switch=self._deferred_proxy=False
        self.preload_for=None
        self.index=None;self._clip_binding=None;self._clip_media=None
        self.t=int(total);self._preview_anchor=monotonic()
        for slot in (self.a,self.b):
            slot.prepare_id+=1
            slot.swap_on_ready=False;slot.priming=False
            slot.target=None
            slot.audio.setMuted(True)
            if slot.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:
                slot.player.pause()
        if total==0 or (total>main_duration(self.project) and not self.static_mode):
            # Hold a blank frame for an audio/overlay-only tail. Do not
            # unload native media while its EOF notifications are queued.
            self.static_mode=True
            self.static_t=self.t;self.static_end=total
            self.active.widget.set_static(None)
            self.active.widget.apply_settings({}, {})
        self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PausedState)
        self.changed.emit(self.t)

    # ---------------- POSITION ----------------

    def position(self, slot, pos):

        # Sirf active player ka position sunna hai
        if self._stopping or self._at_end or self.static_mode or slot is not self.active:
            return

        if (
            self.switching
            or self.waiting
            or self.advance_pending
            or slot.pending is not None
            or not self._valid_index(self.index)
        ):
            return

        c = self.project["clips"][self.index]
        start = self.clip_start(self.index)
        # Frozen mapping of the media currently opened by the active slot.
        # A worker may finish a proxy during playback; do not suddenly change
        # source-relative timestamps until the controlled switch actually occurs.
        if self._clip_media is None:
            return
        media_in, media_out = self._clip_media.media_in,self._clip_media.media_out

        if self.want_play:

            if pos >= media_out:
                self.queue_advance()
                return

        self.t = start + min(clip_duration(c), max(0, round((pos-media_in)/self._media_rate(c,self._clip_media))))

        self.apply_audio_volume(c,self.t-start)
        self._preview_anchor = monotonic()
        self.changed.emit(int(self.t))

    # ---------------- PLAY / PAUSE ----------------

    def toggle(self):

        if self.want_play:

            self.pause()

        elif self.waiting:
            self.want_play=True

        elif duration(self.project)>0:

            total = duration(self.project)

            self.seek(
                0 if self.t >= total else self.t,
                True
            )

    def pause(self, refresh_proxy=True):
        # A bulk edit used to mutate project["clips"] before pause() called
        # _proxy_ready with the deleted index. Guard even callers that do not
        # explicitly invalidate the timeline.
        if self._at_end:
            return
        if self.index is not None and not self._bound_clip_valid():
            self.invalidate_timeline()
            return

        self.generation += 1
        self.advance_pending = False
        if self.static_mode and self.want_play: self.t=self.preview_time()
        self.want_play = False
        if self.static_mode:
            self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PausedState)
            self.changed.emit(self.t)
        self.active.player.pause()
        self.standby.player.pause()
        self.standby.priming=False
        if not refresh_proxy:
            return
        if self._clip_media and self._clip_media.key:
            self._proxy_ready(self._clip_media.key)
        if self.index is not None:
            self._schedule_next_proxy(self.index)
            self.preload_next()