"""Plays the timeline: a clock moves the playhead, two media players follow it."""
from PySide6.QtCore import QObject, QTimer, QElapsedTimer, QUrl, Signal
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput, QVideoSink
import time


class PlaybackEngine(QObject):
    timeChanged = Signal(float)
    playingChanged = Signal(bool)

    def __init__(self, project):
        super().__init__()
        self.project = project
        self.t = 0.0
        self.playing = False
        self.speed = 1.0
        self.mute_all = False          # the "Mute" checkbox in the Audio tab
        self.video_volume = 1.0
        self.music_volume = 1.0
        self._last_seek = {"V1": 0.0, "A2": 0.0}
        self._sync_interval = 2.0

        # V1 video + A1 sound come from this player
        self.video = QMediaPlayer()
        self.video_out = QAudioOutput()
        self.sink = QVideoSink()
        self.video.setAudioOutput(self.video_out)
        self.video.setVideoSink(self.sink)

        # A2 (music) comes from this one
        self.music = QMediaPlayer()
        self.music_out = QAudioOutput()
        self.music.setAudioOutput(self.music_out)

        self._players = {"V1": self.video, "A2": self.music}
        self._loaded = {"V1": "", "A2": ""}
        self._settle = {"V1": 0, "A2": 0}   # ticks to wait after loading a new file

        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self.fps = 30
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)

    def set_fps(self, fps):
        self.fps = fps
        self._timer.setInterval(40)
        
    # ----- public -----
    def play(self):
        total = self.project.total_duration()
        if total <= 0:
            return
        if self.t >= total - 0.02:
            self.t = 0.0
        self.playing = True
        self._clock.restart()
        self._timer.start()
        self._sync(force=True)
        self.playingChanged.emit(True)
        self.timeChanged.emit(self.t)

    def pause(self):
        self.playing = False
        self._timer.stop()
        self._sync(force=True)
        self.playingChanged.emit(False)

    def toggle(self):
        self.pause() if self.playing else self.play()

    def seek(self, t):
        self.t = max(0.0, min(t, self.project.total_duration()))
        self._sync(force=True)
        self.timeChanged.emit(self.t)

    def refresh(self):
        """Call after the clips changed."""
        self.t = min(self.t, self.project.total_duration())
        self._sync(force=True)
        self.timeChanged.emit(self.t)

    def set_speed(self, rate):
        self.speed = rate
        self.video.setPlaybackRate(rate)
        self.music.setPlaybackRate(rate)

    def apply_audio(self):
        pj = self.project
        vclip = pj.clip_at("V1", self.t)
        v_muted = self.mute_all or pj.track_muted["A1"] or (vclip is not None and vclip.muted)
        mclip = pj.clip_at("A2", self.t)
        m_muted = pj.track_muted["A2"] or (mclip is not None and mclip.muted)
        if self.video_out.isMuted() != v_muted:
            self.video_out.setMuted(v_muted)
        if abs(self.video_out.volume() - self.video_volume) > 0.001:
            self.video_out.setVolume(self.video_volume)
        if self.music_out.isMuted() != m_muted:
            self.music_out.setMuted(m_muted)
        if abs(self.music_out.volume() - self.music_volume) > 0.001:
            self.music_out.setVolume(self.music_volume)

    # ----- internals -----
    def _tick(self):
        dt = self._clock.restart() / 1000.0
        self.t += dt * self.speed
        total = self.project.total_duration()
        if self.t >= total:
            self.t = total
            self.pause()
            self.timeChanged.emit(self.t)
            return
        self._sync(force=False)
        self.timeChanged.emit(self.t)

    def _sync(self, force):
        for track, player in self._players.items():
            self._sync_one(track, player, force)
        self.apply_audio()

    def _sync_one(self, track, player, force):
        clip = self.project.clip_at(track, self.t)

        if clip is None:
            if player.playbackState() == QMediaPlayer.PlayingState:
                player.pause()
            return

        target = max(
            0,
            int((clip.src_in + self.t - clip.start) * 1000)
        )

        now = time.monotonic()

        if self._loaded[track] != clip.path:

            player.setSource(QUrl.fromLocalFile(clip.path))

            self._loaded[track] = clip.path
            player.setPosition(target)

            self._settle[track] = 15
            self._last_seek[track] = now

        elif force:

            player.setPosition(target)
            self._last_seek[track] = now

        elif self._settle[track] > 0:

            self._settle[track] -= 1

        elif self.playing:

            drift = abs(player.position() - target)

            if (
                drift > 1000
                and now - self._last_seek[track] >= self._sync_interval
                and player.isSeekable()
                and player.mediaStatus() in (
                    QMediaPlayer.LoadedMedia,
                    QMediaPlayer.BufferedMedia
                )
            ):
                player.setPosition(target)
                self._last_seek[track] = now

        state = player.playbackState()

        if self.playing:
            if state != QMediaPlayer.PlayingState:
                player.play()
        else:
            if state == QMediaPlayer.PlayingState:
                player.pause()
