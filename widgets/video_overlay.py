"""Native Qt video overlays, synchronized to the project's preview clock."""
from time import monotonic
from PySide6.QtCore import QObject, QUrl, QSizeF, Qt
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem

READY=(QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia,QMediaPlayer.MediaStatus.BufferingMedia)
PLAYING=QMediaPlayer.PlaybackState.PlayingState

class OverlaySlot:
    def __init__(self,owner,item,surface):
        self.owner=owner;self.uid=item["id"];self.path=item["path"]
        self.scene=surface.scene_obj
        self.graphics=QGraphicsVideoItem()
        self.graphics.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.scene.addItem(self.graphics)
        self.player=QMediaPlayer(owner)
        self.player.setVideoOutput(self.graphics) # no audio output; LayerAudio handles it separately
        self.ready=False;self.target=0;self.running=False;self.serial=None
        self.geometry=None;self.next_sync=0.;self.drift=None
        self.player.mediaStatusChanged.connect(self.status)
        self.player.errorOccurred.connect(lambda e,msg:owner.engine.error.emit("Overlay: "+msg))
        self.player.setSource(QUrl.fromLocalFile(self.path))
    def status(self,status):
        if status not in READY or self.ready: return
        self.ready=True
        self.player.setPosition(max(0,self.target))
        if self.running:self.player.play()
        else:self.player.pause()
    def update(self,item,surface,t,running,serial,z):
        if self.scene is not surface.scene_obj:
            self.scene.removeItem(self.graphics)
            self.scene=surface.scene_obj;self.scene.addItem(self.graphics)
            self.geometry=None
        w,h=surface.viewport().width(),surface.viewport().height()
        style=item.get("style",{})
        geometry=(w,h,tuple(sorted(style.items())),z)
        if self.geometry!=geometry:
            self.geometry=geometry
            self.graphics.setSize(QSizeF(w,h))
            self.graphics.setTransformOriginPoint(w/2,h/2)
            self.graphics.setScale(float(style.get("scale",50))/100)
            self.graphics.setRotation(float(style.get("rotation",0)))
            self.graphics.setOpacity(float(style.get("opacity",100))/100)
            self.graphics.setPos(float(style.get("x",0))*w/200,float(style.get("y",0))*h/200)
            self.graphics.setZValue(100+z)
        target=max(0,int(item.get("source_in",0)+t-item["start"]))
        new_seek=serial!=self.serial
        changed_run=running!=self.running
        old_target=self.target
        self.target=target;self.running=running;self.serial=serial
        if not self.ready: return
        now=monotonic()
        if new_seek or changed_run or (not running and abs(old_target-target)>20):
            if abs(self.player.position()-target)>35: self.player.setPosition(target)
            self.next_sync=now+1.5;self.drift=None
            if running:self.player.play()
            else:self.player.pause()
        elif running and now>self.next_sync:
            if abs(self.player.position()-target)>350:
                self.drift=self.drift or now
                if now-self.drift>.5:
                    self.player.setPosition(target);self.drift=None;self.next_sync=now+2
            else:self.drift=None
    def dispose(self):
        self.player.stop();self.player.setVideoOutput(None)
        self.player.setSource(QUrl())
        self.scene.removeItem(self.graphics)
        self.graphics.deleteLater();self.player.deleteLater()

class VideoOverlays(QObject):
    def __init__(self,engine):
        super().__init__(engine);self.engine=engine;self.slots={}
    def update(self,surface,active,t,order):
        items={i["id"]:i for i in active if i.get("media_type")=="video"}
        for uid in list(self.slots):
            slot=self.slots[uid]
            if uid not in items or slot.path!=items[uid]["path"]:
                self.slots.pop(uid).dispose()
        for uid,item in items.items():
            if uid not in self.slots:self.slots[uid]=OverlaySlot(self,item,surface)
            self.slots[uid].update(item,surface,t,self.engine.clock_running(),self.engine.audio_seek_serial,order.get(item.get("track"),0))
    def stop(self):
        for slot in self.slots.values():slot.dispose()
        self.slots.clear()
