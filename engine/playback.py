from time import monotonic
from PySide6.QtCore import QObject, Signal, QUrl, QTimer
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QWidget, QStackedLayout
from core.editing import locate, duration
from widgets.video_surface import VideoSurface
from core.keyframes import evaluate_group
from engine.proxy import proxies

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
        # Preview plays a light proxy when one exists; export always uses the original.
        self.player.setSource(QUrl.fromLocalFile(proxies().lookup(path)))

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

    def setVolume(self, v):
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

        # Build smooth preview proxies for heavy clips in the background.
        proxies().ready.connect(self._proxy_ready)
        for clip in project.get("clips", []):
            proxies().lookup(clip["path"])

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
                lambda e, msg: self.error.emit(msg)
            )

    # ---------------- PROXIES ----------------

    def _proxy_ready(self, path):
        """A light preview copy finished: switch to it (only while paused)."""
        if self.want_play or self.index is None:
            return          # next clip load / reopen will pick it up
        used = False
        for slot in (self.a, self.b):
            if slot.path == path:
                slot.path = None
                slot.ready = False
                used = True
        if used:
            self.seek(self.t)
            self.error.emit("Preview optimized - playback is now smooth")

    # ---------------- HELPERS ----------------

    def update_animation(self):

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
                clip["out"] - clip["in"]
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
        end = self.clip_start(self.index) + clip["out"] - clip["in"]
        delta = max(0, min(220, int((monotonic()-self._preview_anchor)*1000)))
        return min(end, int(self.t) + delta)

    @property
    def player(self):
        """Purane code ke liye: hamesha active player."""
        return self.active.player

    def state_changed(self, slot, state):
        # Sirf active player ka state UI ko bhejo
        if slot is self.active:
            self.playbackStateChanged.emit(state)

    def clip_start(self, index):
        return sum(
            x["out"] - x["in"]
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
  
      slot.audio.setMuted(
          slot is not self.active
          or bool(clip.get("audio_extracted"))
          or bool(clip.get("muted"))
      )
      slot.widget.apply_settings(
          video_settings,
          adjustments
      )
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

    def finish_swap(self, slot, seek_id):
        if seek_id != self.seek_id or not slot.swap_on_ready:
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

        if self.t >= total:
            self.want_play = False
            self.index = None
            self.active.player.pause()
            self.changed.emit(self.t)
            return

        hit = locate(self.project, self.t)

        if not hit:
            self.want_play = False
            self.index = None

            self.a.clear()
            self.b.clear()

            self.changed.emit(self.t)
            return

        i, c, start = hit

        target = int(c["in"] + self.t - start)
        path = c["path"]

        self.switching = True
        self.index = i

        act = self.active
        sb = self.standby

        if act.path == path:
            # Same file (split clips) -> setSource nahi, flash nahi

            act.audio.setMuted(
                bool(c.get("audio_extracted")) or bool(c.get("muted"))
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
                    and clips[previous_index]["path"] == path
                    and clips[previous_index]["out"] == c["in"]
                    and target <= pos < c["out"]
                    and act.player.playbackState() ==
                        QMediaPlayer.PlaybackState.PlayingState
                )
                if seamless:
                    self.t = start + pos - c["in"]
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
        if c["path"] == self.active.path:
            return

        sb = self.standby
        sb.audio.setMuted(True)
        target = int(c["in"])

        if sb.path == c["path"] and sb.ready:
            sb.pending = None
            if sb.player.position() != target:
                sb.widget.invalidate_frames(expect_new=True)
                sb.player.setPosition(target)
            sb.player.pause()
        else:
            sb.load(c["path"], target)
            sb.player.pause()

    # ---------------- MEDIA STATUS ----------------

    def status(self, slot, status):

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

            self.want_play = False
            self.t = duration(self.project)

            self.active.player.pause()
            self.changed.emit(self.t)

            return

        self.seek(self.clip_start(next_index), True, continuous=True)

    # ---------------- POSITION ----------------

    def position(self, slot, pos):

        # Sirf active player ka position sunna hai
        if slot is not self.active:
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

        if self.want_play:

            # Clip khatam hone wala hai -> next preload karo
            if pos >= c["out"] - PRELOAD_MS:
                self.preload_next()

            if pos >= c["out"]:
                self.queue_advance()
                return

        self.t = start + max(
            0,
            min(
                pos - c["in"],
                c["out"] - c["in"]
            )
        )

        self._preview_anchor = monotonic()
        self.changed.emit(int(self.t))

    # ---------------- PLAY / PAUSE ----------------

    def toggle(self):

        if self.want_play:

            self.pause()

        elif self.project["clips"]:

            total = duration(self.project)

            self.seek(
                0 if self.t >= total else self.t,
                True
            )

    def pause(self):

        self.generation += 1
        self.advance_pending = False
        self.want_play = False

        self.active.player.pause()
        self.standby.player.pause()