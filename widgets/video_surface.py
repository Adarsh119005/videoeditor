from PySide6.QtCore import Qt, QSizeF

from PySide6.QtWidgets import (
    QGraphicsView,
    QGraphicsScene,
    QFrame
)

from PySide6.QtMultimediaWidgets import QGraphicsVideoItem

from widgets.color_effect import ColorEffect


class VideoSurface(QGraphicsView):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.scene_obj = QGraphicsScene(self)
        self.setScene(self.scene_obj)

        self.video = QGraphicsVideoItem()
        self.scene_obj.addItem(self.video)

        # Actual color adjustment renderer
        self.color_effect = ColorEffect()
        self.video.setGraphicsEffect(
            self.color_effect
        )

        self.setBackgroundBrush(Qt.black)

        self.setFrameShape(
            QFrame.Shape.NoFrame
        )

        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.settings = {}
        self.adjustments = {}

    def resizeEvent(self, event):

        super().resizeEvent(event)
        self.update_geometry()

    def update_geometry(self):

        w = self.viewport().width()
        h = self.viewport().height()

        self.scene_obj.setSceneRect(
            0, 0, w, h
        )

        self.video.setSize(QSizeF(w, h))

        self.video.setTransformOriginPoint(
            w / 2,
            h / 2
        )

        self.apply_settings(
            self.settings,
            self.adjustments
        )

    def apply_settings(self, settings, adjustments=None):

        if adjustments is not None:

            if adjustments != self.adjustments:

                self.adjustments = adjustments.copy()

                self.color_effect.set_settings(
                    self.adjustments
                )

        self.settings = settings.copy()

        w = self.viewport().width()
        h = self.viewport().height()

        scale = settings.get("scale", 100) / 100
        rotation = settings.get("rotation", 0)
        opacity = settings.get("opacity", 100) / 100

        x = settings.get("x", 0) * w / 100
        y = settings.get("y", 0) * h / 100

        self.video.setScale(scale)
        self.video.setRotation(rotation)
        self.video.setOpacity(opacity)
        self.video.setPos(x, y)