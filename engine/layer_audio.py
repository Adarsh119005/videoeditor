"""Preview audio layers, synchronized to the main video transport.

QMediaPlayer positions are asynchronous and are not a sample clock. Never
seek on every timer tick: each seek flushes the decoder/audio buffer.
"""
from time import monotonic

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from core.audio_tracks import set_track
from core.editing import clip_speed


SYNC_INTERVAL_MS = 50
PRELOAD_MS = 350
DRIFT_MS = 350
DRIFT_HOLD_SECONDS = 0.75
RESYNC_COOLDOWN_SECONDS = 2.5

MediaStatus = QMediaPlayer.MediaStatus
PlaybackState = QMediaPlayer.PlaybackState
READY = (
    MediaStatus.LoadedMedia,
    MediaStatus.BufferedMedia,
    MediaStatus.BufferingMedia,
)
STABLE = (MediaStatus.LoadedMedia, MediaStatus.BufferedMedia)


class AudioSlot:
    def __init__(self, owner, path):
        self.path = path
        self.player = QMediaPlayer(owner)
        self.output = QAudioOutput(owner)
        self.output.setVolume(0.7)
        self.output.setMuted(True)
        self.player.setAudioOutput(self.output)
        self.router = owner.engine.audio_router
        self.router.register(self.output)
        self.player.errorOccurred.connect(
            lambda error, message: owner.engine.error.emit(
                "Audio: " + message
            )
        )
        self.requested_play = False
        self.audio_only = False
        self.seek_serial = None
        self.next_correction = 0.0
        self.drift_since = None
        self.drift_direction = 0
        self.player.setSource(QUrl.fromLocalFile(path))

    def pause(self):
        if self.requested_play:
            # Keep the source and decoder alive across transport pauses.
            self.output.setMuted(True)
            self.player.pause()
            self.requested_play = False
        self.drift_since = None

    def dispose(self):
        self.output.setMuted(True)
        self.player.stop()
        self.player.setSource(QUrl())
        self.router.unregister(self.output)
        self.player.deleteLater()
        self.output.deleteLater()

    def align(self, target, now):
        self.player.setPosition(max(0, target))
        self.next_correction = now + RESYNC_COOLDOWN_SECONDS
        self.drift_since = None
        self.drift_direction = 0

    def update(self, target, playing, seek_serial, master_status, now):
        player = self.player
        status = player.mediaStatus()

        if not self.audio_only and status in READY:
            # Extract Audio keeps the original video path. Don't decode its
            # video or subtitles a second time just to play the audio layer.
            if player.activeVideoTrack() != -1:
                player.setActiveVideoTrack(-1)
            if player.activeSubtitleTrack() != -1:
                player.setActiveSubtitleTrack(-1)
            self.audio_only = True
            status = player.mediaStatus()

        if not playing:
            self.pause()
            return

        explicit_seek = self.seek_serial != seek_serial

        # EndOfMedia/InvalidMedia are not a reason to repeatedly restart the
        # player. A real seek back into a finished item is allowed.
        if status not in READY:
            if not (status == MediaStatus.EndOfMedia and
                    (explicit_seek or not self.requested_play)):
                self.drift_since = None
                return

        if explicit_seek or not self.requested_play:
            # One alignment at start, resume, or a user-initiated seek.
            # On resume, keep the existing buffer if already close enough.
            if explicit_seek or abs(player.position() - target) > 70:
                if player.position() != target:
                    self.align(target, now)
            self.seek_serial = seek_serial
            self.next_correction = now + RESYNC_COOLDOWN_SECONDS
            self.drift_since = None
            self.requested_play = True
            self.output.setMuted(False)
            if player.playbackState() != PlaybackState.PlayingState:
                player.play()
            return

        # Only correct sustained, significant drift, while both players are
        # actually playing and neither is buffering. Qt reports position in
        # coarse, asynchronous updates; chasing those updates causes stutter.
        if (
            now < self.next_correction
            or status not in STABLE
            or master_status not in STABLE
            or player.playbackState() != PlaybackState.PlayingState
        ):
            self.drift_since = None
            return

        delta = player.position() - target
        if abs(delta) < DRIFT_MS:
            self.drift_since = None
            return

        direction = 1 if delta > 0 else -1
        if self.drift_since is None or direction != self.drift_direction:
            self.drift_since = now
            self.drift_direction = direction
            return

        if now - self.drift_since >= DRIFT_HOLD_SECONDS:
            self.align(target, now)


class LayerAudio(QObject):
    def __init__(self, engine):
        super().__init__(engine)
        self.engine = engine
        self.players = {}
        self.timer = QTimer(self)
        self.timer.setInterval(SYNC_INTERVAL_MS)
        self.timer.timeout.connect(self.sync)
        self.timer.start()

    def sync(self):
        e = self.engine
        t = int(e.t)
        master_status = MediaStatus.LoadedMedia if e.static_mode else e.player.mediaStatus()
        running=e.clock_running()
        # Keep currently relevant audio ready even when paused. Preload just
        # ahead of playback, not the entire project (important on low RAM).
        items = {}
        for track in e.project.get("tracks", []):
            if track.get("type") not in ("audio","overlay") or track.get("muted") or (track.get("type")=="overlay" and track.get("hidden")):
                continue
            for item in track.get("items", []):
                if (item.get("muted",track.get("type")=="overlay") or not item.get("path") or (track.get("type")=="overlay" and item.get("media_type")!="video")):
                    continue
                start = item["start"]
                if t < start + item["duration"] and (
                    start <= t or (running and start <= t + PRELOAD_MS)
                ):
                    items[item["id"]] = item

        for uid in list(self.players):
            item = items.get(uid)
            slot = self.players[uid]
            if item is None or slot.path != item["path"]:
                self.players.pop(uid).dispose()

        now = monotonic()
        for uid, item in items.items():
            if uid not in self.players:
                # Scrubbing a paused timeline must not instantiate a new
                # decoder for every clip the user drags over.
                if not e.want_play:
                    continue
                self.players[uid] = AudioSlot(self, item["path"])

            slot = self.players[uid]
            set_track(slot.player, item.get("audio_track", 0))
            active = item["start"] <= t
            speed=clip_speed(item)
            if abs(slot.player.playbackRate()-speed)>1e-6: slot.player.setPlaybackRate(speed)
            target = int(item.get("source_in", 0) + (t-item["start"])*speed)
            settings=item.get("audio",item.get("style",{}))
            local=t-item["start"]
            volume=max(0,float(settings.get("volume",100))/100)
            for key,elapsed in (("fade_in",local),("fade_out",item["duration"]-local)):
                span=float(settings.get(key,0))*1000
                if span>0: volume*=max(0,min(1,elapsed/span))
            slot.output.setVolume(min(1,e.audio.master*volume))
            slot.update(
                max(0, target),
                running and active,
                e.audio_seek_serial,
                master_status,
                now,
            )

    def stop(self):
        self.timer.stop()
        for slot in self.players.values():
            slot.dispose()
        self.players.clear()
