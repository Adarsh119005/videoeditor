from time import monotonic

from PySide6.QtCore import Qt, QSizeF, QRectF, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtMultimedia import QVideoFrame
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene, QFrame, QGraphicsItem
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem

from widgets.preview_filter import PreviewFilter, QUALITY, MappedFrame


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
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(QRectF((width-w)/2, (height-h)/2, w, h), image)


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
        self.setBackgroundBrush(Qt.black)
        self.setCacheMode(QGraphicsView.CacheModeFlag.CacheNone)
        # Smooth text edges in the preview (no jagged / fake-stroke look).
        self.setRenderHints(QPainter.RenderHint.Antialiasing
                            | QPainter.RenderHint.TextAntialiasing)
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
        self.generation = 0
        self._filter_enabled = False
        self._reported_error = False
        self._map_on_gui = False
        self._last_map = 0.
        self._waiting_for_frame = False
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

    def _transform(self):
        w, h = self.viewport().width(), self.viewport().height()
        for item in (self.video, self.filtered):
            item.setScale(self.settings.get("scale", 100)/100)
            item.setRotation(self.settings.get("rotation", 0))
            item.setOpacity(self.settings.get("opacity", 100)/100)
            item.setPos(self.settings.get("x", 0)*w/100,
                        self.settings.get("y", 0)*h/100)

    def apply_settings(self, settings, adjustments=None):
        if settings != self.settings:
            self.settings = settings.copy()
            self._transform()
        if adjustments is None or adjustments == self.adjustments:
            return
        self.adjustments = adjustments.copy()
        enabled = any(value != 0 for value in adjustments.values())
        if enabled != self._filter_enabled:
            self._filter_enabled = enabled
            self.invalidate_frames()
            if not enabled:
                self._show_native()
        if enabled:
            self._submit_current()

    def _show_native(self):
        self.filtered.hide()
        self.filtered.set_image(QImage())
        self.video.show()

    def invalidate_frames(self, expect_new=False):
        """Discard results from old source/seeks, not from animated sliders."""
        self.generation += 1
        self._waiting_for_frame = expect_new
        self.worker.discard_pending()
        self._reported_error = False
        if expect_new:
            self._show_native()

    def set_preview_active(self, active):
        if active == self.preview_active:
            return
        self.preview_active = active
        self.invalidate_frames(self._waiting_for_frame)
        # Standby still decodes its preloaded frame; do not filter or repaint it.
        self.setUpdatesEnabled(active)
        if active:
            self._submit_current()
            self.viewport().update()

    def set_preview_quality(self, quality):
        if quality not in QUALITY or quality == self.quality:
            return
        self.quality = quality
        self.invalidate_frames(self._waiting_for_frame)
        self._submit_current()

    def _new_frame(self, frame):
        if not frame.isValid():
            return
        self._waiting_for_frame = False
        if self.preview_active and self._filter_enabled:
            self._enqueue(frame)

    def _submit_current(self):
        if self._waiting_for_frame or not self.preview_active or not self._filter_enabled:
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
                frame = MappedFrame(frame)
            except Exception as error:
                self._filter_failed(self.generation, str(error))
                return
        else:
            frame = QVideoFrame(frame)
        self.worker.submit(frame, self.adjustments, self.quality, self.generation)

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
        if generation != self.generation or not self.preview_active or not self._filter_enabled:
            return
        self.filtered.set_image(image)
        self.video.hide()
        self.filtered.show()

    def _filter_failed(self, generation, error):
        if generation != self.generation or not self.preview_active:
            return
        if error.startswith("Frame read: ") and not self._map_on_gui:
            self._map_on_gui = True
            self.invalidate_frames()
            self._submit_current()
            return
        self._show_native()
        if not self._reported_error:
            self._reported_error = True
            self.filterError.emit("Preview filter unavailable for this frame: " + error)

    def shutdown(self):
        self.preview_active = False
        self.invalidate_frames()
        self.worker.close()
