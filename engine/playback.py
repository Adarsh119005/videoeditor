from time import monotonic
from PySide6.QtCore import QObject, Signal, QUrl, QTimer
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QWidget, QStackedLayout
from core.editing import locate, duration,main_duration,clip_duration,clip_speed
from core.media import IMAGE_EXT
from pathlib import Path
from core.background import resolved_clip as _resolved_clip

def resolved_clip(clip):
    return _resolved_clip(clip,preview=True)
from widgets.video_surface import VideoSurface
from core.keyframes import evaluate_group
from core.audio_tracks import set_track
from core.tracks import main_clip_audio_muted

# Clip khatam hone se itne ms pehle next clip standby player me preload hoga
PRELOAD_MS = 1000

# Manual seek par naya frame render hone ka chhota intezaar (ms)
SWAP_DELAY_MS = 40


class Slot:
    """Ek player + uska video widget + audio output."""

    def __init__(self, parent):
        self.widget = VideoSurface()
        self.player = QMediaPlayer(parent)
        self.audio = QAudioOutput(parent)

        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.widget.video)
        self.audio.setVolume(0.7)
        # Only the active player may emit sound.
        self.audio.setMuted(True)

        self.path = None            # abhi kaunsi file loaded hai
        self.ready = False          # media loaded + position set
        self.pending = None         # load hone ke baad is position par jao
        self.swap_on_ready = False  # ready hote hi active bana do

    def load(self, path, target):
        self.widget.invalidate_frames(expect_new=True)
        self.audio.setMuted(True)
        self.path = path
        self.ready = False
        self.pending = target
        self.player.setSource(QUrl.fromLocalFile(path))

    def clear(self):
        self.widget.invalidate_frames(expect_new=True)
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
            s.audio.setVolume(v)


class Playback(QObject):

    changed = Signal(int)
    error = Signal(str)
    playbackStateChanged = Signal(object)
    activeChanged = Signal()

    def __init__(self, project, parent=None):
        super().__init__(parent)

        self.project = project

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
            slot.player.errorOccurred.connect(
                lambda e, msg, s=slot: self.media_error(s,msg)
            )

    # ---------------- HELPERS ----------------

    def update_animation(self):
        if self.static_mode and self.want_play:
            self.t=self.preview_time()
            if self.t>=self.static_end:
                if self.t>=duration(self.project):
                    self.pause()
                else:
                    self.seek(self.t,True,continuous=True)
                self.changed.emit(self.t)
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
        if slot is self.active and not self.static_mode:
            self.playbackStateChanged.emit(state)

    def clock_running(self):
        return self.want_play and not self.waiting and not self.switching and (
            self.static_mode or (self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState and
                self.player.mediaStatus() not in (QMediaPlayer.MediaStatus.StalledMedia,QMediaPlayer.MediaStatus.LoadingMedia,
                  QMediaPlayer.MediaStatus.InvalidMedia,QMediaPlayer.MediaStatus.NoMedia,QMediaPlayer.MediaStatus.EndOfMedia)))

    def enter_static(self,path,end,clip=None):
        self.static_mode=True
        self.static_t=self.t;self.static_end=end;self.static_anchor=monotonic()
        self.active.audio.setMuted(True);self.standby.audio.setMuted(True)
        self.active.clear();self.standby.clear()
        self.active.widget.set_static(path)
        if clip:
            self.active.widget.apply_settings(evaluate_group(clip,"video",max(0,self.t-self.clip_start(self.index))),{})
        else:
            self.active.widget.apply_settings({}, {})
        self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PlayingState if self.want_play else QMediaPlayer.PlaybackState.PausedState)
        self.changed.emit(self.t)

    def clip_start(self, index):
        return sum(
            clip_duration(x)
            for x in self.project["clips"][:index]
        )


    def apply_clip_settings(self):
  
      clips = self.project["clips"]
  
      if self.index is None:
          return
  
      if not 0 <= self.index < len(clips):
          return
  
      clip = clips[self.index]
  
      local_time = max(
          0,
          self.t - self.clip_start(self.index)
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
  
      slot = (
          self.standby
          if self.waiting
          else self.active
      )
  
      set_track(slot.player, clip.get("audio_track", 0))
      if abs(slot.player.playbackRate()-clip_speed(clip)) > 1e-6:
          slot.player.setPlaybackRate(clip_speed(clip))
      slot.audio.setMuted(
          self.static_mode or slot is not self.active
          or main_clip_audio_muted(self.project, clip)
      )
      self.apply_audio_volume(clip,local_time,slot)
      slot.widget.apply_settings(
          video_settings,
          adjustments
      )
    def refresh_track_mute(self):
        """Update sound immediately without pausing, seeking or reloading video."""
        clips = self.project.get("clips", [])
        muted = (self.static_mode or self.waiting or self.index is None
                 or not 0 <= self.index < len(clips))
        if not muted:
            muted = main_clip_audio_muted(self.project, clips[self.index])
        self.active.audio.setMuted(bool(muted))
        self.standby.audio.setMuted(True)

    def apply_audio_volume(self,clip,local_time,slot=None):
        slot=slot or self.active
        settings=clip.get("audio",{})
        length=max(1,clip_duration(clip))
        factor=max(0,float(settings.get("volume",100))/100)
        for key,elapsed in (("fade_in",local_time),("fade_out",length-local_time)):
            span=float(settings.get(key,0))*1000
            if span>0: factor*=max(0,min(1,elapsed/span))
        slot.audio.setVolume(min(1,self.audio.master*factor))

    def swap_slots(self):
        old = self.active
        self.active, self.standby = (
            self.standby, self.active
        )
        # Stop the old audio before allowing the new active slot to play.
        old.audio.setMuted(True)
        old.player.pause()
        old.widget.set_preview_active(False)
        self.apply_clip_settings()
        self.active.widget.set_preview_active(True)
        self.stack.setCurrentWidget(
            self.active.widget
        )
        self._preview_anchor = monotonic()
        self.activeChanged.emit()

    def media_error(self,slot,message):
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

    def finish_swap(self, slot, seek_id):
        if seek_id != self.seek_id or slot is not self.standby or not slot.swap_on_ready:
            return

        slot.swap_on_ready = False
        self.waiting = False

        self.swap_slots()

        if self.want_play:
            self.active.player.play()
        else:
            self.active.player.pause()

    def stop(self):
        self.want_play = False
        self.animation_timer.stop()
        for slot in (self.a, self.b):
            slot.player.stop()
            slot.widget.shutdown()

    # ---------------- SEEK ----------------

    def seek(self, t, play=None, continuous=False):

        previous_index = self.index
        if not continuous:
            self.audio_seek_serial += 1

        self.generation += 1
        self.seek_id += 1
        self.advance_pending = False
        self.waiting = False
        self.preload_for = None

        self.a.swap_on_ready = False
        self.b.swap_on_ready = False

        if play is not None:
            self.want_play = play

        total = duration(self.project)

        self.t = max(0, min(int(t), total))
        self._preview_anchor = monotonic()

        # At the timeline end leave the last visible frame in place. For
        # audio-only / overlay-only regions, use a monotonic transport clock.
        if self.t >= total:
            self.want_play=False;self.index=None
            self.active.player.pause();self.standby.player.pause()
            if total==0 or self.t>main_duration(self.project):
                self.enter_static(None,total)
            else:
                self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PausedState)
                self.changed.emit(self.t)
            return

        hit=locate(self.project,self.t)
        if not hit:
            self.index=None
            self.enter_static(None,total)
            return

        i,c,start=hit
        path,media_in,media_out=resolved_clip(c)
        if Path(path).suffix.lower() in IMAGE_EXT:
            self.index=i
            self.enter_static(path,start+clip_duration(c),c)
            return
        if self.static_mode:
            self.static_mode=False
            self.active.widget.clear_static()
            self.standby.widget.clear_static()
        target=int(media_in+round((self.t-start)*clip_speed(c)))

        self.switching = True
        self.index = i

        act = self.active
        sb = self.standby

        if act.path == path:
            act.player.setPlaybackRate(clip_speed(c))
            # Same file (split clips) -> setSource nahi, flash nahi

            act.audio.setMuted(
                main_clip_audio_muted(self.project, c)
            )
            if act.pending is not None:
                act.pending = target

            else:
                # A contiguous split is still the same source stream. Do not
                # rewind an already-playing stream when positionChanged arrives
                # late: that flushes the native audio buffer and repeats sound.
                pos = act.player.position()
                clips = self.project["clips"]
                seamless = (
                    continuous
                    and previous_index is not None
                    and previous_index + 1 == i
                    and resolved_clip(clips[previous_index])[0] == path
                    and resolved_clip(clips[previous_index])[2] == media_in
                    and target <= pos < media_out
                    and act.player.playbackState() ==
                        QMediaPlayer.PlaybackState.PlayingState
                )
                if seamless:
                    self.t = start + round((pos-media_in)/clip_speed(c))
                elif pos != target:
                    act.widget.invalidate_frames(expect_new=True)
                    act.player.setPosition(target)

                if self.want_play:
                    if act.player.playbackState() != (
                        QMediaPlayer.PlaybackState.PlayingState
                    ):
                        act.player.play()
                else:
                    act.player.pause()

        elif continuous and sb.path == path and sb.ready:
            # Playback ke dauran: preloaded standby -> turant swap

            if abs(sb.player.position() - target) > 80:
                sb.widget.invalidate_frames(expect_new=True)
                sb.player.setPosition(target)

            self.swap_slots()

            if self.want_play:
                self.active.player.play()
            else:
                self.active.player.pause()

        else:
            # Manual seek / preload nahi hua:
            # naya clip standby me load karo, jab tak ready na ho
            # purana frame screen par rahega (black nahi dikhega)

            act.player.pause()

            self.waiting = True
            sb.swap_on_ready = True

            if sb.path == path and sb.ready:
                sb.pending = None
                if sb.player.position() != target:
                    sb.widget.invalidate_frames(expect_new=True)
                    sb.player.setPosition(target)
                sb.player.pause()

                sid = self.seek_id
                QTimer.singleShot(
                    SWAP_DELAY_MS,
                    lambda s=sb, n=sid: self.finish_swap(s, n)
                )

            elif sb.path == path:
                # Abhi load ho raha hai
                sb.pending = target

            else:
                sb.load(path, target)
                sb.player.pause()

        self.switching = False

        self.changed.emit(self.t)
        self.apply_clip_settings()

    # ---------------- PRELOAD ----------------

    def preload_next(self):

        if self.index is None:
            return

        nxt = self.index + 1
        clips = self.project["clips"]

        if nxt >= len(clips) or self.preload_for == nxt:
            return

        self.preload_for = nxt

        c = clips[nxt]

        # Same file ho to preload ki zaroorat nahi
        path, target, _ = resolved_clip(c)
        if path == self.active.path:
            return

        sb = self.standby
        sb.audio.setMuted(True)

        if sb.path == path and sb.ready:
            sb.pending = None
            if sb.player.position() != target:
                sb.widget.invalidate_frames(expect_new=True)
                sb.player.setPosition(target)
            sb.player.pause()
        else:
            sb.load(path, target)
            sb.player.pause()

    # ---------------- MEDIA STATUS ----------------

    def status(self, slot, status):
        if self.static_mode: return

        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia
        ):

            if slot.pending is None:
                slot.ready = True
                return

            target = slot.pending
            slot.pending = None
            slot.ready = True
            self.apply_clip_settings()

            self.switching = True
            if slot.player.position() != target:
                slot.widget.invalidate_frames(expect_new=True)
                slot.player.setPosition(target)

            if slot.swap_on_ready:
                slot.player.pause()

                sid = self.seek_id
                QTimer.singleShot(
                    SWAP_DELAY_MS,
                    lambda s=slot, n=sid: self.finish_swap(s, n)
                )

            elif slot is self.active:
                if self.want_play:
                    QTimer.singleShot(0, self.resume_playback)
                else:
                    slot.player.pause()

            else:
                # Standby: pause par rakho taaki pehla frame ready rahe
                slot.player.pause()

            self.switching = False

        elif status == QMediaPlayer.MediaStatus.EndOfMedia:

            if (
                slot is self.active
                and self.want_play
                and not self.switching
                and not self.waiting
                and slot.pending is None
            ):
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

        if self.advance_pending or self.switching:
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

        if self.index is None or not self.want_play:
            return

        clips = self.project["clips"]

        next_index = self.index + 1

        if next_index >= len(clips):
            end=main_duration(self.project)
            if end<duration(self.project):
                self.seek(end,True,continuous=True)
            else:
                self.want_play=False;self.t=end
                self.active.player.pause()
                self.changed.emit(self.t)
            return

        self.seek(self.clip_start(next_index), True, continuous=True)

    # ---------------- POSITION ----------------

    def position(self, slot, pos):

        # Sirf active player ka position sunna hai
        if self.static_mode or slot is not self.active:
            return

        if (
            self.switching
            or self.waiting
            or self.advance_pending
            or slot.pending is not None
            or self.index is None
            or self.index >= len(self.project["clips"])
        ):
            return

        c = self.project["clips"][self.index]
        start = self.clip_start(self.index)
        _, media_in, media_out = resolved_clip(c)

        if self.want_play:

            # Clip khatam hone wala hai -> next preload karo
            if pos >= media_out - PRELOAD_MS*clip_speed(c):
                self.preload_next()

            if pos >= media_out:
                self.queue_advance()
                return

        self.t = start + min(clip_duration(c), max(0, round((pos-media_in)/clip_speed(c))))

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

    def pause(self):

        self.generation += 1
        self.advance_pending = False
        if self.static_mode and self.want_play: self.t=self.preview_time()
        self.want_play = False
        if self.static_mode:
            self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PausedState)
            self.changed.emit(self.t)
        self.active.player.pause()
        self.standby.player.pause()