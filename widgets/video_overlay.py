"""Native Qt video overlays, synchronized to the project's preview clock."""
from time import monotonic
import numpy as np
from PySide6.QtCore import QObject, QUrl, QSizeF, Qt, QTimer, Slot
from PySide6.QtMultimedia import QMediaPlayer, QVideoFrame
from PySide6.QtGui import QImage
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from core.editing import clip_speed
from core.overlays import overlay_style, overlay_adjustments, timing_clip
from core.background import resolved_clip
from core import manual_fx as mfx
from engine.proxy import PreviewMedia
from widgets.media_blur import strength
from widgets.preview_filter import PreviewFilter, MappedFrame, ImageFrame, QUALITY
from widgets.video_surface import FilteredFrame

READY=(QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia,QMediaPlayer.MediaStatus.BufferingMedia)
PLAYING=QMediaPlayer.PlaybackState.PlayingState

def unpack_alpha_preview(image):
    """Decode an opaque side-by-side RGB/matte proxy into straight RGBA."""
    rgba=image.convertToFormat(QImage.Format.Format_RGBA8888)
    w,h=rgba.width(),rgba.height()
    if not h or w<2 or w%2:
        raise ValueError("Invalid transparent overlay preview frame")
    ptr=rgba.constBits()
    if hasattr(ptr,"setsize"):ptr.setsize(rgba.sizeInBytes())
    pixels=np.frombuffer(ptr,np.uint8,count=rgba.sizeInBytes()).reshape(h,rgba.bytesPerLine())[:,:w*4].reshape(h,w,4)
    half=w//2
    result=np.ascontiguousarray(pixels[:,:half,:])
    result[:,:,3]=pixels[:,half:,0]
    return QImage(result.data,half,h,half*4,QImage.Format.Format_RGBA8888).copy()


class OverlaySlot(QObject):
    def __init__(self,owner,item,surface,media,t,running):
        super().__init__(owner)
        self.owner=owner;self.uid=item["id"];self.path=media.path;self.media_in=media.media_in;self.media_key=media.key;self.is_proxy=media.state=="proxy";self.retimed=media.retimed
        bg=item.get("bg_removal",{})
        self.alpha_mode=("packed" if bg.get("preview_layout")=="rgb_alpha_sbs" and self.path==bg.get("preview_path")
                         else "native" if bg.get("alpha_video") and self.path==bg.get("path") else None)
        self._last_cutout=QImage()
        self.scene=surface.scene_obj
        self.graphics=QGraphicsVideoItem()
        self.graphics.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.scene.addItem(self.graphics)
        if self.alpha_mode:self.graphics.hide()
        self.filtered=FilteredFrame()
        self.filtered.hide()
        self.scene.addItem(self.filtered)
        self.blur_worker=None
        self.blur_amount=0.
        self.filter_settings={}
        self.blur_generation=0
        self.blur_dims=None
        self.blur_quality=None
        self._map_on_gui=True
        self._last_map=0.
        self._closed=False
        self._disposed=False
        self.graphics.videoSink().videoFrameChanged.connect(self._blur_frame)
        self.player=QMediaPlayer(self)
        self.player.setVideoOutput(self.graphics) # no audio output; LayerAudio handles it separately
        self.ready=False;self.target=max(0,int(self.media_in+(t-item["start"])*(1.0 if self.retimed else clip_speed(item))));self.running=running;self.serial=None
        self.geometry=None;self.next_sync=0.;self.drift=None
        self.player.mediaStatusChanged.connect(self.status)
        self.player.errorOccurred.connect(self.error)
        self.player.setSource(QUrl.fromLocalFile(self.path))
    def _reset_blur(self):
        self.blur_generation+=1
        if self.blur_worker is not None:
            self.blur_worker.discard_pending()
        if self.alpha_mode:
            self.graphics.hide()
            self.filtered.set_image(self._last_cutout)
            self.filtered.setVisible(not self._last_cutout.isNull())
        else:
            self.filtered.hide()
            self.filtered.set_image(QImage())
            self.graphics.show()

    @Slot(QVideoFrame)
    def _blur_frame(self,frame):
        if self._closed or not frame.isValid():
            return
        if self.alpha_mode:
            try:
                image=frame.toImage()
                if image.isNull():return
                if self.alpha_mode=="packed":image=unpack_alpha_preview(image)
                else:image=image.convertToFormat(QImage.Format.Format_RGBA8888).copy()
                self._last_cutout=image
                self.graphics.hide()
                if not self.blur_amount or self.blur_worker is None or not self.blur_dims:
                    self.filtered.set_image(image)
                    self.filtered.show()
                    return
                source=ImageFrame(image)
            except (RuntimeError,ValueError):
                return
        elif not self.blur_amount or self.blur_worker is None or not self.blur_dims:
            return
        else:
            if self._map_on_gui:
                now=monotonic()
                if now-self._last_map<1./QUALITY[self.blur_quality][2]:return
                self._last_map=now
            try:source=MappedFrame(frame) if self._map_on_gui else QVideoFrame(frame)
            except Exception:return
        try:
            # The image handed to the filter retains the unpacked alpha.
            self.blur_worker.submit(source,self.filter_settings,self.blur_quality,
                                    self.blur_generation,self.blur_dims)
        except (RuntimeError,TypeError):return
        return

    @Slot()
    def _blur_result(self):
        if self._closed:return
        result=self.blur_worker.take_result()
        if result is None:return
        generation,image,error=result
        if generation!=self.blur_generation or not self.blur_amount:return
        if error:
            self._reset_blur()
            if error.startswith("Frame read: ") and not self._map_on_gui:
                self._map_on_gui=True
                self._blur_frame(self.graphics.videoSink().videoFrame())
            else:
                self.owner.engine.error.emit("Overlay blur: "+error)
            return
        self.filtered.set_image(image)
        self.graphics.hide()
        self.filtered.show()

    def _set_blur(self,settings,dims,quality,seek_changed):
        changed=(settings,dims,quality)!=(self.filter_settings,self.blur_dims,self.blur_quality)
        amount=bool(settings)
        if not amount:
            if self.blur_amount:
                self.blur_amount=0.
                self.filter_settings={}
                self._reset_blur()
            return
        if self.blur_worker is None:
            self.blur_worker=PreviewFilter(self)
            self.blur_worker.available.connect(self._blur_result,Qt.ConnectionType.QueuedConnection)
        if not self.blur_amount or seek_changed or quality!=self.blur_quality:
            self._reset_blur()
        self.blur_amount,self.blur_dims,self.blur_quality=amount,dims,quality
        self.filter_settings=dict(settings)
        if changed or seek_changed:
            self._last_map=0.
            self._blur_frame(self.graphics.videoSink().videoFrame())

    @Slot(QMediaPlayer.Error,str)
    def error(self,code,message):
        if self._closed:return
        if self.media_key and self.is_proxy:
            self.owner.engine.proxies.reject(self.media_key)
        else:
            self.owner.engine.error.emit("Overlay: "+message)
    @Slot(QMediaPlayer.MediaStatus)
    def status(self,status):
        if self._closed or status not in READY or self.ready: return
        self.ready=True
        self.player.setPosition(max(0,self.target))
        if self.running:self.player.play()
        else:self.player.pause()
    def update(self,item,surface,t,running,serial,z):
        if self.scene is not surface.scene_obj:
            self.scene.removeItem(self.graphics);self.scene.removeItem(self.filtered)
            self.scene=surface.scene_obj;self.scene.addItem(self.graphics);self.scene.addItem(self.filtered)
            self.geometry=None
        w,h=surface.viewport().width(),surface.viewport().height()
        style=overlay_style(item,t)
        geometry=(w,h,tuple(sorted(style.items())),z)
        if self.geometry!=geometry:
            self.geometry=geometry
            self.graphics.setSize(QSizeF(w,h))
            self.filtered.set_size(w,h)
            for graphics in (self.graphics,self.filtered):
                graphics.setTransformOriginPoint(w/2,h/2)
                graphics.setScale(float(style.get("scale",50))/100)
                graphics.setRotation(float(style.get("rotation",0)))
                graphics.setOpacity(float(style.get("opacity",100))/100)
                graphics.setPos(float(style.get("x",0))*w/200,float(style.get("y",0))*h/200)
                graphics.setZValue(100+z)
        zoom=max(.01,float(style.get("scale",50))/100)
        dpr=surface.viewport().devicePixelRatioF()
        dims=(max(1,round(w*zoom*dpr)),max(1,round(h*zoom*dpr)))
        self._set_blur(overlay_adjustments(item,t),dims,self.owner.engine.preview_quality,serial!=self.serial)
        speed=1.0 if self.retimed else clip_speed(item)
        if abs(self.player.playbackRate()-speed)>1e-6:
            self.player.setPlaybackRate(speed)
        target=max(0,int(self.media_in+(t-item["start"])*speed))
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
    def retire(self):
        # Hide now; detach the native decoder only after the current Qt
        # frame/position notification and scene update have returned.
        self._closed=True
        self.graphics.hide();self.filtered.hide()
        if self.blur_worker is not None:self.blur_worker.discard_pending()

    def dispose(self):
        if self._disposed:return
        self._closed=True;self._disposed=True
        # Disconnect callbacks before tearing down Qt's native video sink.
        # Otherwise a decoder can deliver a last frame during deleteLater.
        try:self.graphics.videoSink().videoFrameChanged.disconnect(self._blur_frame)
        except (RuntimeError,TypeError):pass
        try:self.player.mediaStatusChanged.disconnect(self.status)
        except (RuntimeError,TypeError):pass
        try:self.player.errorOccurred.disconnect(self.error)
        except (RuntimeError,TypeError):pass
        if self.blur_worker is not None:
            try:self.blur_worker.available.disconnect(self._blur_result)
            except (RuntimeError,TypeError):pass
            self.blur_worker.close()
            self.blur_worker.deleteLater()
        self.player.setVideoOutput(None)
        self.player.stop()
        self.player.setSource(QUrl())
        self.scene.removeItem(self.filtered)
        self.scene.removeItem(self.graphics)
        self.graphics.deleteLater()
        self.player.deleteLater()
        # Real QObject receiver: Qt removes all queued callbacks when it is
        # destroyed. A plain Python slot could be freed with a queued signal.
        self.deleteLater()

class VideoOverlays(QObject):
    def __init__(self,engine):
        super().__init__(engine);self.engine=engine;self.slots={};self.choices={}
        self._retired=[]
        self._retire_timer=QTimer(self);self._retire_timer.setSingleShot(True)
        self._retire_timer.timeout.connect(self._dispose_retired)

    def _dispose_retired(self):
        retired,self._retired=self._retired,[]
        for slot in retired:slot.dispose()

    def _retire(self,slot):
        slot.retire();self._retired.append(slot)
        if not self._retire_timer.isActive():self._retire_timer.start(0)

    def _media(self,item):
        e=self.engine
        clip=timing_clip(item)
        bg=item.get("bg_removal",{})
        # Alpha video always uses its packed preview; even Full preview must
        # not display an opaque codec conversion or the side-by-side picture.
        path,start,end=resolved_clip(clip,preview=bool(bg.get("alpha_video")) or e.preview_quality!="Full")
        fingerprint=(path,start,end,e.preview_quality,clip_speed(item),mfx.signature(clip),e.proxies.revision)
        cached=self.choices.get(item["id"])
        if cached and cached[0]==fingerprint:
            return cached[1]
        if (cached and cached[0][:-1]==fingerprint[:-1] and e.want_play
                and cached[1].state=="preparing"):
            return cached[1]
        if path!=item["path"]:
            # Do not flatten a pre-existing transparent background-removal
            # result into an ordinary H.264 preview.
            media=PreviewMedia(path,start,end)
        elif mfx.preview_motion(clip) or mfx.has_visual(clip):
            media=e.proxies.resolve_manual(path,start,end,e.preview_quality,clip,priority=False)
        else:
            media=e.proxies.resolve(path,start,end,e.preview_quality,priority=False)
        self.choices[item["id"]]=(fingerprint,media)
        return media

    def update(self,surface,active,t,order):
        items={i["id"]:i for i in active if i.get("media_type")=="video"}
        resolved={uid:self._media(item) for uid,item in items.items()}
        for uid in list(self.slots):
            slot=self.slots[uid]
            media=resolved.get(uid)
            if media is None or slot.path!=media.path or slot.media_in!=media.media_in:
                self._retire(self.slots.pop(uid))
        for uid in list(self.choices):
            if uid not in items:self.choices.pop(uid,None)
        running=self.engine.clock_running()
        for uid,item in items.items():
            if uid not in self.slots:
                self.slots[uid]=OverlaySlot(self,item,surface,resolved[uid],t,running)
            self.slots[uid].update(item,surface,t,running,self.engine.audio_seek_serial,order.get(item.get("track"),0))
    def stop(self):
        self._retire_timer.stop()
        self._dispose_retired()
        for slot in self.slots.values():slot.dispose()
        self.slots.clear();self.choices.clear()
