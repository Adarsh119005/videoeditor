from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QGraphicsPixmapItem

from core.overlays import active_overlays
from core.background import resolved_overlay
from core.tracks import ensure_tracks


class ImageOverlay:

    def __init__(self, surface, video_provider=None):

        self.surface = surface
        self.video_provider=video_provider
        self.scene = surface.scene_obj

        self.items = {}
        self.cache = {}
        self.visual = {}

    def update(self, project, time, active=None, order=None):

        overlays = [
            item for item in (active_overlays(project, time) if active is None else active)
            if item.get("media_type") == "image" or (self.video_provider is not None and item.get("media_type")=="video")
        ]

        active_ids = {
            item["id"] for item in overlays
        }

        # Remove inactive overlays
        for item_id in list(self.items):

            if item_id not in active_ids:

                self.scene.removeItem(
                    self.items.pop(item_id)
                )
                self.visual.pop(item_id, None)

        width = self.surface.viewport().width()
        height = self.surface.viewport().height()

        if order is None:
            tracks = ensure_tracks(project)
            order = {track["id"]: len(tracks)-index for index, track in enumerate(tracks)}

        for item in overlays:

            item_id = item["id"]
            path = resolved_overlay(item)
            style = item.get("style", {})

            if item.get("media_type")=="video":
                pixmap=self.video_provider(item,time)
                if pixmap is None or pixmap.isNull(): continue
            else:
                # Load image only once.
                if path not in self.cache:
                    pixmap=QPixmap(path)
                    if pixmap.isNull(): continue
                    self.cache[path]=pixmap
                    if len(self.cache)>16:
                        active_paths={resolved_overlay(x) for x in overlays}
                        for old in list(self.cache):
                            if len(self.cache)<=16:break
                            if old not in active_paths:self.cache.pop(old,None)
                pixmap=self.cache[path]

            if item_id not in self.items:

                graphics = QGraphicsPixmapItem(pixmap)

                graphics.setTransformationMode(
                    Qt.TransformationMode.SmoothTransformation
                )

                self.scene.addItem(graphics)

                self.items[item_id] = graphics

            graphics = self.items[item_id]
            state = (width, height, path, pixmap.cacheKey(), tuple(sorted(style.items())), order.get(item.get("track"),0))
            if self.visual.get(item_id) == state:
                continue
            self.visual[item_id] = state
            if graphics.pixmap().cacheKey() != pixmap.cacheKey():
                graphics.setPixmap(pixmap)

            bounds = graphics.boundingRect()

            if bounds.width() <= 0 or bounds.height() <= 0:
                continue

            base_scale = min(
                width / bounds.width(),
                height / bounds.height()
            )

            scale = (
                base_scale
                * style.get("scale", 50) / 100
            )

            graphics.setTransformOriginPoint(
                bounds.center()
            )

            graphics.setScale(scale)

            graphics.setRotation(
                style.get("rotation", 0)
            )

            graphics.setOpacity(
                style.get("opacity", 100) / 100
            )

            x = (
                width / 2
                - bounds.center().x()
                + style.get("x", 0) * width / 200
            )

            y = (
                height / 2
                - bounds.center().y()
                + style.get("y", 0) * height / 200
            )

            graphics.setPos(x, y)

            graphics.setZValue(
                100 + order.get(item.get("track"), 0)
            )