from time import monotonic

from PySide6.QtCore import Qt, QSizeF, QRectF, Signal, QTimer
from PySide6.QtGui import QImage, QPixmap, QPainter
from PySide6.QtMultimedia import QVideoFrame
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene, QFrame, QGraphicsItem, QGraphicsPixmapItem
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem

from widgets.preview_filter import PreviewFilter, QUALITY, MappedFrame, ImageFrame


class FilteredFrame(QGraphicsItem):
    """GUI paint is only a scaled image; colour maths runs off-thread."""
    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.rect = QRectF()

    def set_size(self, width, height):
        rect = QRectF(0, 0, width, height)
        if rect != self.rect:
            self.prepareGeometryChange()
            self.rect = rect
            self.update()

    def boundingRect(self):
        return self.rect

    def set_image(self, image):
        self.image = image
        self.update()

    def paint(self, painter, option, widget=None):
        image = self.image
        if image.isNull() or self.rect.isEmpty():
            return
        width, height = self.rect.width(), self.rect.height()
        factor = min(width/image.width(), height/image.height())
        w, h = image.width()*factor, image.height()*factor
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(QRectF((width-w)/2, (height-h)/2, w, h), image)
        painter.restore()


class VideoSurface(QGraphicsView):
    filterError = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene_obj = QGraphicsScene(self)
        self.setScene(self.scene_obj)
        self.video = QGraphicsVideoItem()
        self.scene_obj.addItem(self.video)
        self.filtered = FilteredFrame()
        self.filtered.hide()
        self.scene_obj.addItem(self.filtered)
        self.filtered.setZValue(1)
        self.video.setZValue(0)
        self.still=QGraphicsPixmapItem()
        self.still.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene_obj.addItem(self.still)
        self.still.setZValue(0)
        self.still.hide()
        self.static_mode=False
        self._static_source=QPixmap()
        self._static_image=None
        self._static_request=None
        self.setBackgroundBrush(Qt.black)
        self.setCacheMode(QGraphicsView.CacheModeFlag.CacheNone)
        # Video invalidates nearly the entire frame; one bounding rect avoids
        # expensive dirty-region bookkeeping for each overlay on top of it.
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.settings = {}
        self.adjustments = {}
        self.quality = "Medium"
        self.preview_active = True
        self.preroll_active = False
        self.generation = 0
        self._filter_enabled = False
        self._reported_error = False
        self._map_on_gui = False
        self._last_map = 0.
        self._waiting_for_frame = False
        self._last_preview_request = None
        self._frame_size = (0,0)
        self._metric_frames = 0
        self._metric_rendered = 0
        self._metric_time = monotonic()
        self._frame_serial = 0
        self._mapped_key = None
        self._mapped_frame = None
        self._interactive_adjustment = False
        self._adjustment_settle = QTimer(self)
        self._adjustment_settle.setSingleShot(True)
        self._adjustment_settle.setInterval(160)
        self._adjustment_settle.timeout.connect(self._finish_interactive_adjustment)
        self.worker = PreviewFilter(self)
        self.worker.available.connect(self._filter_result, Qt.ConnectionType.QueuedConnection)
        self.video.videoSink().videoFrameChanged.connect(self._new_frame)
        self.update_geometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "settings"):
            self.update_geometry()

    def update_geometry(self):
        w, h = self.viewport().width(), self.viewport().height()
        self.scene_obj.setSceneRect(0, 0, w, h)
        self.video.setSize(QSizeF(w, h))
        self.filtered.set_size(w, h)
        for item in (self.video, self.filtered):
            item.setTransformOriginPoint(w/2, h/2)
        self._transform()
        self._position_still()
        # A paused frame must be reprocessed when the panel grows.
        self._refresh_resolution()

    def _preview_dimensions(self):
        viewport = self.viewport()
        dpr = viewport.devicePixelRatioF()
        zoom = max(0.01, abs(float(self.settings.get("scale", 100))) / 100.)
        return (max(1, int(viewport.width() * dpr * zoom + .999)),
                max(1, int(viewport.height() * dpr * zoom + .999)))

    def _refresh_resolution(self):
        if self.static_mode:
            self._submit_still()
            return
        if (self.preview_active and self._filter_enabled and
                self._last_preview_request != self._preview_dimensions()):
            self._submit_current()

    def _position_still(self):
        pm=self.still.pixmap()
        if pm.isNull(): return
        w,h=self.viewport().width(),self.viewport().height()
        scale=min(w/pm.width(),h/pm.height())*self.settings.get("scale",100)/100
        self.still.setTransformOriginPoint(pm.width()/2,pm.height()/2)
        self.still.setScale(scale)
        self.still.setRotation(self.settings.get("rotation",0))
        self.still.setOpacity(self.settings.get("opacity",100)/100)
        self.still.setPos((w-pm.width())/2+self.settings.get("x",0)*w/100,
                          (h-pm.height())/2+self.settings.get("y",0)*h/100)

    def set_static(self,path=None):
        self.static_mode=True
        self.invalidate_frames()
        self.video.hide();self.filtered.hide()
        self._static_source=QPixmap(path) if path else QPixmap()
        self._static_image=None
        self._static_request=None
        self.still.setPixmap(self._static_source)
        self._position_still()
        self.still.setVisible(bool(path) and not self.still.pixmap().isNull())

    def clear_static(self):
        self.static_mode=False
        self.still.hide()
        self.still.setPixmap(QPixmap())
        self._static_source=QPixmap()
        self._static_image=None
        self._static_request=None
        self._show_native()

    def _transform(self):
        w, h = self.viewport().width(), self.viewport().height()
        for item in (self.video, self.filtered):
            item.setScale(self.settings.get("scale", 100)/100)
            item.setRotation(self.settings.get("rotation", 0))
            item.setOpacity(self.settings.get("opacity", 100)/100)
            item.setPos(self.settings.get("x", 0)*w/100,
                        self.settings.get("y", 0)*h/100)

    def begin_interactive_adjustment(self):
        """Only inspector edits request transient low-latency preview."""
        self._interactive_adjustment=True
        self._adjustment_settle.start()

    def _finish_interactive_adjustment(self):
        self._interactive_adjustment=False
        self._static_request=None
        self._submit_current()

    def apply_settings(self, settings, adjustments=None):
        if settings != self.settings:
            self.settings = settings.copy()
            self._transform()
            self._position_still()
        if self.static_mode:
            if adjustments is not None:
                previous=self._filter_enabled
                self.adjustments=adjustments.copy()
                self._filter_enabled=any(self.adjustments.values())
                if previous!=self._filter_enabled:
                    self.invalidate_frames()
                    self._static_request=None
                if not self._filter_enabled and not self._static_source.isNull() and self.still.pixmap().cacheKey()!=self._static_source.cacheKey():
                    self.still.setPixmap(self._static_source)
                    self._position_still()
            self._submit_still()
            return
        if adjustments is None or adjustments == self.adjustments:
            self._refresh_resolution()
            return
        self.adjustments = adjustments.copy()
        enabled = any(value != 0 for value in adjustments.values())
        if enabled != self._filter_enabled:
            self._filter_enabled = enabled
            self.invalidate_frames()
            if not enabled:
                self._show_native()
        if enabled:
            if self.preroll_active:
                # An edit may change the next clip's settings while its
                # decoder is parked. Discard old standby filter results.
                self.invalidate_frames(self._waiting_for_frame)
            self._submit_current()

    def _show_native(self):
        self.filtered.hide()
        self.filtered.set_image(QImage())
        self.video.setVisible(not self.static_mode)

    def invalidate_frames(self, expect_new=False):
        """Discard results from old source/seeks, not from animated sliders."""
        self.generation += 1
        if expect_new:
            self._frame_size=(0,0)
        self._last_preview_request = None
        self._static_request = None
        self._mapped_key = self._mapped_frame = None
        self._waiting_for_frame = expect_new
        self.worker.discard_pending()
        self._reported_error = False
        if expect_new:
            self._show_native()

    def set_preroll(self, enabled):
        # Process only the first prepared frame while this view is hidden.
        # Unlike normal playback this never enables standby repainting.
        self.preroll_active=bool(enabled) and not self.preview_active

    def set_preview_active(self, active):
        if active == self.preview_active:
            return
        keep_preroll=active and self.preroll_active and not self._waiting_for_frame
        self.preview_active = active
        self.preroll_active = False
        self._metric_frames=self._metric_rendered=0
        self._metric_time=monotonic()
        if not keep_preroll:
            self.invalidate_frames(self._waiting_for_frame)
        self.setUpdatesEnabled(active)
        if active:
            if not keep_preroll:
                self._submit_current()
            self.viewport().update()

    def set_preview_quality(self, quality):
        if quality not in QUALITY or quality == self.quality:
            return
        self.quality = quality
        self.invalidate_frames(self._waiting_for_frame)
        self._submit_current()

    def _new_frame(self, frame):
        if self.static_mode or not frame.isValid():
            return
        self._waiting_for_frame = False
        self._frame_serial += 1
        if self.preroll_active and self._filter_enabled:
            self._enqueue(frame)
        if self.preview_active:
            self._metric_frames += 1
            if hasattr(frame,"size"):
                size=frame.size()
                self._frame_size=(size.width(),size.height())
            elif hasattr(frame,"image"):
                self._frame_size=(frame.image.width(),frame.image.height())
            if self._filter_enabled:
                self._enqueue(frame)
            else:
                self._metric_rendered += 1

    def _submit_still(self):
        if not self.static_mode or not self._filter_enabled or not self.preview_active or self._static_source.isNull():
            return
        dims=self._preview_dimensions()
        key=(dims,self.quality,tuple(sorted(self.adjustments.items())),self._static_source.cacheKey(),self._interactive_adjustment)
        if key==self._static_request:
            return
        self._static_request=key
        if self._static_image is None:
            self._static_image=self._static_source.toImage()
        self.worker.submit(ImageFrame(self._static_image),self.adjustments,self.quality,self.generation,dims,token=("still", self._static_source.cacheKey()),draft=self._interactive_adjustment)

    def _submit_current(self):
        if self.static_mode:
            self._submit_still()
            return
        if self._waiting_for_frame or not (self.preview_active or self.preroll_active) or not self._filter_enabled:
            return
        frame = self.video.videoSink().videoFrame()
        if frame.isValid():
            self._enqueue(frame, force=True)

    def _enqueue(self, frame, force=False):
        # Some Windows hardware decoders require their frame readback on
        # the Qt thread. Only use that fallback after a read error; filter
        # computation still runs in the background.
        if self._map_on_gui:
            now = monotonic()
            if not force and now - self._last_map < 1./QUALITY[self.quality][2]:
                return
            self._last_map = now
            try:
                key=(self.generation,self._frame_serial)
                if self._mapped_key!=key or self._mapped_frame is None:
                    self._mapped_frame=MappedFrame(frame)
                    self._mapped_key=key
                frame=self._mapped_frame
            except Exception as error:
                self._filter_failed(self.generation, str(error))
                return
        else:
            frame = QVideoFrame(frame)
        dimensions = self._preview_dimensions()
        self._last_preview_request = dimensions
        self.worker.submit(frame, self.adjustments, self.quality, self.generation, dimensions, token=("video", self._frame_serial),draft=self._interactive_adjustment)

    def _filter_result(self):
        result = self.worker.take_result()
        if result is None:
            return
        generation, image, error = result
        if error:
            self._filter_failed(generation, error)
        else:
            self._filtered_ready(generation, image)

    def _filtered_ready(self, generation, image):
        if generation != self.generation or not (self.preview_active or self.preroll_active) or not self._filter_enabled:
            return
        if self.static_mode:
            if self.preview_active and not self._static_source.isNull():
                self.still.setPixmap(QPixmap.fromImage(image))
                self._position_still()
                self.still.show()
            return
        if self.preview_active:
            self._metric_rendered += 1
        self.filtered.set_image(image)
        self.video.hide()
        self.filtered.show()

    def _filter_failed(self, generation, error):
        if generation != self.generation or not (self.preview_active or self.preroll_active):
            return
        if self.static_mode:
            self.still.setPixmap(self._static_source)
            self._position_still()
            if not self._reported_error:
                self._reported_error=True
                self.filterError.emit("Still image filter unavailable: "+error)
            return
        if error.startswith("Frame read: ") and not self._map_on_gui:
            self._map_on_gui = True
            self.invalidate_frames()
            self._submit_current()
            return
        self._show_native()
        if self.preview_active and not self._reported_error:
            self._reported_error = True
            self.filterError.emit("Preview filter unavailable for this frame: " + error)

    def preview_metrics(self):
        now=monotonic()
        span=max(.001,now-self._metric_time)
        incoming=self._metric_frames/span
        rendered=self._metric_rendered/span
        self._metric_frames=self._metric_rendered=0
        self._metric_time=now
        # A standby slot may already have a decoded frame before the swap.
        # Reading its size requires no frame-to-image pixel copy.
        if not all(self._frame_size) and not self.static_mode:
            frame=self.video.videoSink().videoFrame()
            if frame.isValid() and hasattr(frame,"size"):
                size=frame.size()
                self._frame_size=(size.width(),size.height())
        return self._frame_size,incoming,rendered

    def shutdown(self):
        self._adjustment_settle.stop()
        self._interactive_adjustment=False
        self.preview_active = False
        self.preroll_active = False
        self.invalidate_frames()
        self.worker.close()
