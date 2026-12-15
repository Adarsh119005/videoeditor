import numpy as np

from PySide6.QtCore import Qt, QPoint, QRectF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QGraphicsEffect


class ColorEffect(QGraphicsEffect):

    MAX_WIDTH = 640
    MAX_HEIGHT = 360

    def __init__(self, parent=None):
        super().__init__(parent)

        self.settings = {}
        self._vignette = None
        self._vignette_size = None
        self.rng = np.random.default_rng()

        self.setEnabled(False)

    def set_settings(self, settings):

        self.settings = settings.copy()

        enabled = any(
            value != 0
            for value in self.settings.values()
        )

        self.setEnabled(enabled)
        self.update()

    def get_value(self, name):
        return float(
            self.settings.get(name, 0)
        ) / 100.0

    def luminance(self, rgb):

        return (
            rgb[:, :, 0:1] * 0.2126
            + rgb[:, :, 1:2] * 0.7152
            + rgb[:, :, 2:3] * 0.0722
        )

    def blur(self, rgb):

        padded = np.pad(
            rgb,
            ((1, 1), (1, 1), (0, 0)),
            mode="edge"
        )

        return (
            padded[1:-1, 1:-1] * 4
            + padded[:-2, 1:-1]
            + padded[2:, 1:-1]
            + padded[1:-1, :-2]
            + padded[1:-1, 2:]
        ) / 8.0

    def process(self, rgb):
        g = self.get_value
        temperature, tint = g("temperature"), g("tint")
        saturation, exposure, contrast = g("saturation"), g("exposure"), g("contrast")
        highlights, brilliance = g("highlights"), g("brilliance")
        sharpen, clarity = g("sharpen"), g("clarity")
        particles, fade, vignette = g("particles"), g("fade"), g("vignette")

        if temperature:
            rgb[:, :, 0] += temperature * 0.12
            rgb[:, :, 2] -= temperature * 0.12
        if tint:
            rgb[:, :, 1] -= tint * 0.10
            rgb[:, :, 0] += tint * 0.05
            rgb[:, :, 2] += tint * 0.05
        if exposure:
            rgb *= 2.0 ** exposure            # ±1 stop instead of ±2
        if contrast:
            factor = 1.0 + contrast * (1.0 if contrast > 0 else 0.8)   # 0.2x .. 2x
            rgb = (rgb - 0.5) * factor + 0.5

        np.clip(rgb, 0, 1, out=rgb)           # clamp before the masks

        if highlights:
            lum = self.luminance(rgb)
            rgb += (lum * lum) * highlights * 0.25     # smooth mask
        if brilliance:
            lum = self.luminance(rgb)
            rgb += (1.0 - lum) ** 2 * brilliance * 0.20
        if saturation:
            gray = self.luminance(rgb)
            rgb = gray + (rgb - gray) * (1.0 + saturation)   # 0 .. 2x

        np.clip(rgb, 0, 1, out=rgb)           # clamp before detail passes

        if sharpen:
            rgb += (rgb - self.blur(rgb)) * sharpen * 1.5
        if clarity:
            rgb += (rgb - self.big_blur(rgb)) * clarity * 0.8

        if fade:
            rgb = rgb * (1.0 - fade * 0.35) + fade * 0.20
        # vignette and grain as before
        return np.clip(rgb, 0, 1)

    def big_blur(self, rgb, k=8):
        h, w = rgb.shape[:2]
        h2, w2 = h // k * k, w // k * k
        small = rgb[:h2, :w2].reshape(h2 // k, k, w2 // k, k, 3).mean(axis=(1, 3))
        small = self.blur(self.blur(small))
        big = np.repeat(np.repeat(small, k, 0), k, 1)
        return np.pad(big, ((0, h - h2), (0, w - w2), (0, 0)), mode="edge")

    def draw(self, painter):

        if not self.settings:
            self.drawSource(painter)
            return

        offset = QPoint()

        pixmap = self.sourcePixmap(
            Qt.CoordinateSystem.LogicalCoordinates,
            offset,
            QGraphicsEffect.PixmapPadMode.NoPad
        )

        if pixmap.isNull():
            self.drawSource(painter)
            return

        original_size = pixmap.deviceIndependentSize()

        # Limit preview processing resolution
        image = pixmap.toImage()
        if image.width() > self.MAX_WIDTH or image.height() > self.MAX_HEIGHT:
            image = image.scaled(self.MAX_WIDTH, self.MAX_HEIGHT,
                                Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)

        image = image.convertToFormat(
            QImage.Format.Format_RGBA8888
        )

        w = image.width()
        h = image.height()

        data = np.frombuffer(
            image.bits(),
            dtype=np.uint8,
            count=image.sizeInBytes()
        ).reshape(
            h,
            image.bytesPerLine()
        )

        rgba = data[:, :w * 4].reshape(h, w, 4)

        rgb = rgba[:, :, :3].astype(
            np.float32
        ) / 255.0

        rgb = self.process(rgb)

        rgba[:, :, :3] = np.rint(rgb * 255.0).astype(np.uint8)

        target = QRectF(
            offset.x(),
            offset.y(),
            original_size.width(),
            original_size.height()
        )

        painter.drawImage(target, image)