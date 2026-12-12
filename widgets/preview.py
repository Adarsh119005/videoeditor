import numpy as np
import time
import cv2
cv2.setNumThreads(1)
from PySide6.QtWidgets import QWidget
from PySide6.QtCore import Qt, QRectF, QPointF, QSizeF
from PySide6.QtGui import QPainter, QColor, QPen, QImage

QUALITY = {"144p" : 144, "Low": 240, "Medium": 480, "High": 1080, "Full": 1440, "4K": 2160} 
class PreviewWidget(QWidget):
    """Draws the current video frame (with live effects), then the image overlays,
    inside a frame that has the chosen aspect ratio."""
    

    def __init__(self):
        super().__init__()
        self.setMinimumSize(160, 90)
        self.raw = None            # numpy RGB frame (small)
        self.out = None            # QImage after effects
        self.params = {}
        self.src_img = None        # latest scaled frame
        self._last_t = 0.0
        self.min_dt = 1 / 30       # max preview frames per second
        self.max_h = 480  # frames are shrunk to this width so live effects stay fast
        self._last_frame = None
        self.ratio = None          # None = original
        self.fit = False           # False = fill (crop), True = fit (black bars)
        self.show_video = False    # False when there is no video clip at the playhead
        self.overlays = []         # list of (QImage, scale, x, y, opacity)
        self._ov_sig = None
        self._vig = None
        self.min_dt = 1 / 30
        self.max_h = 360

    def set_quality(self, key):
        self.max_h = QUALITY.get(key, 360)

        if self._last_frame is not None:
            self.set_frame(self._last_frame, force=True)
    # ----- input -----
    def _has_effects(self):

        return any(
            self.params.get(k, 0)
            for k in (
                "Brightness",
                "Contrast",
                "Saturation",
                "Sharpen",
                "Temperature",
                "Vignette"
            )
        )

    def _to_raw(self, img):
        img = img.convertToFormat(QImage.Format_RGB888)
        w, h = img.width(), img.height()
        buf = np.frombuffer(img.constBits(), np.uint8, count=img.sizeInBytes())
        return buf.reshape(h, img.bytesPerLine())[:, :w * 3].reshape(h, w, 3).copy()

    def set_frame(self, frame, force=False):
        start = time.perf_counter()
        if not frame.isValid():
            return

        now = time.perf_counter()

        if not force and now - self._last_t < self.min_dt:
            return

        self._last_t = now
        self._last_frame = frame

        img = frame.toImage()

        if img.isNull():
            return

        if self.max_h and img.height() > self.max_h:
            img = img.scaledToHeight(
                self.max_h,
                Qt.FastTransformation
            )

        self.src_img = img

        if self._has_effects():
            self.raw = self._to_raw(img)
            self.render()
        else:
            self.raw = None
            self.out = img
            self.update()

        elapsed = (time.perf_counter() - start) * 1000

        

    def set_params(self, params):

        new_params = dict(params)

        if new_params == self.params:
            return

        keys = (
            "Brightness",
            "Contrast",
            "Saturation",
            "Sharpen",
            "Temperature",
            "Vignette"
        )

        effects_changed = any(
            self.params.get(k, 0) != new_params.get(k, 0)
            for k in keys
        )

        self.params = new_params

        if self.src_img is None:
            return

        if effects_changed:

            if self._has_effects():
                self.raw = self._to_raw(self.src_img)
                self.render()

            else:
                self.raw = None
                self.out = self.src_img

        self.update()

    def set_ratio(self, ratio):
        self.ratio = ratio
        self.update()

    def set_fit(self, fit):
        self.fit = fit
        self.update()

    def set_video_visible(self, visible):
        if visible != self.show_video:
            self.show_video = visible
            self.update()

    def set_overlays(self, items, sig, force=False):
        if force or sig != self._ov_sig:
            self._ov_sig = sig
            self.overlays = items
            self.update()

    # ----- effects (OpenCV) -----
    def _vignette(self, h, w):
        if self._vig is None or self._vig.shape != (h, w):
            y, x = np.ogrid[:h, :w]
            d = np.sqrt(((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2)
            self._vig = np.clip(1 - (d - 0.4) / 0.9, 0, 1).astype(np.float32)
        return self._vig

    def render(self):
        if self.raw is None:
            return
        img = self.raw
        p = self.params
        h, w = img.shape[:2]

        bright = p.get("Brightness", 0) * 1.28
        contrast = 1 + p.get("Contrast", 0) / 100
        if bright or contrast != 1:
            img = cv2.convertScaleAbs(img, alpha=contrast, beta=bright)

        sat = p.get("Saturation", 0)
        if sat:
            f = 1 + sat / 100 * 2 if sat > 0 else 1 + sat / 100     # +100 = 3x, -100 = grayscale
            gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)[..., None].astype(np.float32)
            img = np.clip(gray + (img.astype(np.float32) - gray) * f, 0, 255).astype(np.uint8)

        temp = p.get("Temperature", 0)
        if temp:
            t = img.astype(np.int16)
            t[..., 0] += int(temp * 0.4)
            t[..., 2] -= int(temp * 0.4)
            img = np.clip(t, 0, 255).astype(np.uint8)

        amt = p.get("Sharpen", 0) / 100 * 4
        if amt:
            sigma = max(0.8, h / 540)
            blur = cv2.GaussianBlur(img, (0, 0), sigma)
            img = cv2.addWeighted(img, 1 + amt, blur, -amt, 0)

        vig = p.get("Vignette", 0) / 100
        if vig:
            mask = self._vignette(h, w)
            img = (img * (1 - vig * (1 - mask))[..., None]).astype(np.uint8)

        img = np.ascontiguousarray(img)
        self.out = QImage(img.data, w, h, 3 * w, QImage.Format_RGB888).copy()
        self.update()

    # ----- drawing -----
    def canvas_rect(self):
        if self.out is not None:
            default = self.out.width() / self.out.height()
        else:
            default = 16 / 9
        ratio = self.ratio or default
        W, H = max(1, self.width() - 16), max(1, self.height() - 16)
        if W / H > ratio:
            fh, fw = H, H * ratio
        else:
            fw, fh = W, W / ratio
        return QRectF((self.width() - fw) / 2, (self.height() - fh) / 2, fw, fh)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(14, 14, 16))
        frame = self.canvas_rect()
        p.fillRect(frame, Qt.black)
        p.setClipRect(frame)
        p.setRenderHint(
            QPainter.SmoothPixmapTransform,
            False
        )

        
        if self.out is not None and self.show_video:

            iw = self.out.width()
            ih = self.out.height()

            mode = (
                Qt.KeepAspectRatio
                if self.fit
                else Qt.KeepAspectRatioByExpanding
            )

            size = QSizeF(iw, ih).scaled(
                frame.size(), mode
            )

            scale = self.params.get("Scale", 100) / 100

            rotation = self.params.get("Rotation", 0)

            opacity = self.params.get("Opacity", 100) / 100

            pos_x = (
                self.params.get("Position X", 0)
                / 100 * frame.width()
            )

            pos_y = (
                self.params.get("Position Y", 0)
                / 100 * frame.height()
            )

            p.save()

            p.translate(
                frame.center() + QPointF(pos_x, pos_y)
            )

            p.rotate(-rotation)

            p.scale(scale, scale)

            p.setOpacity(
                max(0.0, min(1.0, opacity))
            )

            target = QRectF(
                -size.width() / 2,
                -size.height() / 2,
                size.width(),
                size.height()
            )

            p.drawImage(target, self.out)

            p.restore()


        for (img, scale, x, y, opacity) in self.overlays:
            tw = frame.width() * scale / 100
            th = tw * img.height() / max(1, img.width())
            c = frame.center() + QPointF(x / 100 * frame.width(), y / 100 * frame.height())
            r = QRectF(0, 0, tw, th)
            r.moveCenter(c)
            p.setOpacity(opacity / 100)
            p.drawImage(r, img)
        p.setOpacity(1.0)

        p.setClipping(False)
        if self.out is None and not self.overlays:
            p.setPen(QColor(120, 124, 130))
            p.drawText(frame, Qt.AlignCenter, "Import media to start")
        p.setPen(QPen(QColor(90, 94, 102), 1))
        p.drawRect(frame)
