"""Size-aware, bounded CPU preview processing, with shared colour math for export."""
from threading import Condition, Thread
from time import monotonic

import numpy as np
from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtGui import QImage, QTransform
from widgets.media_blur import blur_image

# Fallback dimensions when no viewport is provided, and frame-rate cap.
# In the editor the physical preview size, not these defaults, determines
# resolution. Only explicit Low quality is allowed to undersample the view.
QUALITY = {
    "Low": (320, 180, 30),
    "Medium": (720, 405, 30),
    "High": (1080, 608, 30),
    "Full": (1920, 1080, 60),
}


def preview_size(width, height, quality, viewport=None):
    """Fit to the displayed source aspect ratio, never upscale source pixels.

    viewport is the logical video viewport multiplied by display pixel ratio
    and clip zoom. Preserve visible pixel detail regardless of CPU load.
    """
    if min(width, height) <= 0:
        raise ValueError("Invalid video frame size")
    long_edge, short_edge, _ = QUALITY[quality]
    fallback_w, fallback_h = (
        (long_edge, short_edge) if width >= height else (short_edge, long_edge)
    )
    if viewport is None:
        factor = min(fallback_w / width, fallback_h / height)
    else:
        view_w, view_h = viewport
        fitted = min(max(1, view_w) / width, max(1, view_h) / height)
        if quality == "Low":
            factor = fitted * 0.65
        elif quality == "Medium":
            factor = fitted
        elif quality == "High":
            factor = fitted * 1.5
        else:
            # Prefer source detail up to 1080p, or the screen's actual
            # displayed size if a larger display/zoom needs more pixels.
            factor = max(fitted, min(fallback_w / width, fallback_h / height))
    factor = min(1.0, factor)
    # Ceil so rendering the fitted area never magnifies by a rounding pixel.
    from math import ceil
    return min(width, max(1, ceil(width * factor))), min(height, max(1, ceil(height * factor)))


class FrameReadError(RuntimeError):
    pass


class ImageFrame:
    def __init__(self, image):
        self._image = image
    def toImage(self):
        return self._image


class MappedFrame:
    """Snapshot a decoder frame on the GUI thread, then own its pixels."""
    def __init__(self, frame):
        self._image = frame.toImage().copy()
        if self._image.isNull():
            raise FrameReadError("Decoder did not provide readable pixels")
        self._rotation = frame.rotation() if hasattr(frame, "rotation") else 0
        self._mirrored = frame.mirrored() if hasattr(frame, "mirrored") else False

    def toImage(self):
        return self._image

    def rotation(self):
        return self._rotation

    def mirrored(self):
        return self._mirrored


class ColourProcessor:
    """Colour math operates on worker-owned pixels, never the GUI thread."""
    def __init__(self):
        self.vignette = None
        self.rng = np.random.default_rng()
        self._lut_key = None
        self._lut = None

    @staticmethod
    def luminance(rgb):
        return (rgb[..., 0:1] * 0.2126 + rgb[..., 1:2] * 0.7152
                + rgb[..., 2:3] * 0.0722)

    @staticmethod
    def blur(rgb):
        padded = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
        return (padded[1:-1, 1:-1] * 4 + padded[:-2, 1:-1]
                + padded[2:, 1:-1] + padded[1:-1, :-2]
                + padded[1:-1, 2:]) * 0.125

    def big_blur(self, rgb, k=8):
        """Coarse local mean with smooth interpolation (no square blocks).

        Clarity operates on broader detail than sharpen. Stronger clarity
        exposes the old repeated-block boundaries, so interpolate the coarse
        mean instead of magnifying each cell as a constant square.
        """
        h, w, channels = rgb.shape
        k = min(k, h, w)
        if k <= 1:
            return self.blur(self.blur(rgb))
        pad_h, pad_w = (-h) % k, (-w) % k
        padded = np.pad(rgb, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge") if pad_h or pad_w else rgb
        ph, pw = padded.shape[:2]
        small = padded.reshape(ph // k, k, pw // k, k, channels).mean(axis=(1, 3))
        small = self.blur(self.blur(small))

        def indices(length, count):
            positions = np.clip((np.arange(length, dtype=np.float32) + .5) / k - .5,
                                0., count - 1.)
            left = positions.astype(np.intp)
            return left, np.minimum(left + 1, count - 1), positions - left.astype(np.float32)

        left, right, frac = indices(w, small.shape[1])
        rows = np.take(small, left, axis=1)
        other = np.take(small, right, axis=1)
        other -= rows
        other *= frac[None, :, None]
        rows += other
        top, bottom, frac = indices(h, small.shape[0])
        big = np.take(rows, top, axis=0)
        other = np.take(rows, bottom, axis=0)
        other -= big
        other *= frac[:, None, None]
        big += other
        return big

    def process(self, rgba, settings):
        # Independent stronger tuning. Stored slider values / keyframes
        # remain unchanged; both preview and export use these same curves.
        def g(key, lo=-100., hi=100.):
            return max(lo, min(hi, float(settings.get(key, 0)))) / 100.

        temp, tint, exp, contrast = (g(k) for k in ("temperature", "tint", "exposure", "contrast"))
        highlights, brilliance, sat = (g(k) for k in ("highlights", "brilliance", "saturation"))
        # The UI permits 150; previously 101..150 were all clipped to 100.
        sharpen = g("sharpen", 0., 150.)
        clarity = g("clarity", 0.)
        fade = g("fade", 0.)
        particles, vignette = g("particles", 0.), g("vignette")

        # Make negative saturation responsive without overshooting into
        # inverted colours. -100 still maps exactly to monochrome.
        saturation_gain = (1. + sat) ** 2 if sat < 0 else 1. + 1.85 * sat
        # Negative contrast should flatten progressively, not invert tones.
        contrast_gain = 1. + 1.65 * contrast if contrast >= 0 else .06 + .94 * (1. + contrast) ** 1.45
        fade_gain = 1. - fade * .55
        fade_lift = fade * .30

        # Fuse channel offsets, exposure and contrast into a three-channel LUT.
        # This avoids repeated full-frame arithmetic for common adjustments.
        key = (temp, tint, exp, contrast)
        if self._lut_key != key:
            v = np.arange(256, dtype=np.float32)[:, None] / 255.
            v = v + np.asarray([temp*.20+tint*.09, -tint*.18, -temp*.20+tint*.09], dtype=np.float32)
            v *= 2. ** (exp * 1.65)
            v = (v - .5) * contrast_gain + .5
            self._lut = np.clip(v, 0., 1.)
            self._lut_key = key
        if not any((highlights, brilliance, sat, sharpen, clarity, vignette, particles)):
            # Pointwise-only adjustments can be fused into an 8-bit LUT. No
            # float image, neighborhood blur, or temporary full-frame RGB.
            lut = self._lut
            if fade:
                lut = lut * fade_gain + fade_lift
            lut = np.rint(np.clip(lut, 0., 1.) * 255.).astype(np.uint8)
            for channel in range(3):
                rgba[..., channel] = lut[rgba[..., channel], channel]
            return
        if key == (0., 0., 0., 0.):
            # Planar RGB makes channel-wise luminance math contiguous.
            rgb = np.moveaxis(rgba[..., :3], -1, 0).astype(np.float32, order="C")
            rgb *= np.float32(1. / 255.)
        else:
            rgb = np.empty((3,) + rgba.shape[:2], dtype=np.float32)
            for channel in range(3):
                rgb[channel] = self._lut[rgba[..., channel], channel]
        rgb = np.moveaxis(rgb, 0, -1)

        if highlights:
            lum = self.luminance(rgb)
            rgb += (lum * lum) * highlights * .48
        if brilliance:
            lum = self.luminance(rgb)
            rgb += (1.-lum)**2 * brilliance * .36
        if sat:
            gray = self.luminance(rgb)
            rgb *= saturation_gain
            gray *= 1. - saturation_gain
            rgb += gray
        np.clip(rgb, 0., 1., out=rgb)
        if sharpen:
            # Stronger cross-shaped unsharp filter; calculate the
            # high-frequency residual directly. No padded full-frame image.
            detail = rgb * 4.
            detail[1:] -= rgb[:-1]
            detail[:-1] -= rgb[1:]
            detail[:, 1:] -= rgb[:, :-1]
            detail[:, :-1] -= rgb[:, 1:]
            # Replicate border pixels, including one-pixel dimensions.
            detail[0] -= rgb[0]
            detail[-1] -= rgb[-1]
            detail[:, 0] -= rgb[:, 0]
            detail[:, -1] -= rgb[:, -1]
            detail *= sharpen * 2.75 / 8.
            rgb += detail
        if clarity:
            rgb += (rgb - self.big_blur(rgb)) * clarity * 1.45
        if fade:
            rgb *= fade_gain
            rgb += fade_lift
        if vignette:
            h, w = rgb.shape[:2]
            if self.vignette is None or self.vignette.shape != (h,w,1):
                x = np.linspace(-1., 1., w, dtype=np.float32)[None,:]
                y = np.linspace(-1., 1., h, dtype=np.float32)[:,None]
                self.vignette = np.clip((x*x+y*y-.10)/1.40, 0., 1.)[...,None]
            rgb *= 1. - vignette*.88*self.vignette
        if particles:
            # Shared luminance grain keeps memory and CPU costs small.
            grain = self.rng.random(rgb.shape[:2]+(1,), dtype=np.float32)-.5
            rgb += grain * particles*.28
        np.clip(rgb, 0., 1., out=rgb)
        rgb *= 255.
        np.rint(rgb, out=rgb)
        rgba[..., :3] = rgb.astype(np.uint8)

    def decode_image(self, frame):
        try:
            image = frame.toImage()
            if image.isNull():
                raise RuntimeError("Decoder did not provide a readable video frame")
        except Exception as error:
            raise FrameReadError(str(error)) from error
        # toImage returns pixel data before presentation rotation/mirroring.
        angle = frame.rotation() if hasattr(frame, "rotation") else 0
        rotation = getattr(angle, "value", angle)
        if rotation:
            image = image.transformed(QTransform().rotate(rotation))
        if hasattr(frame, "mirrored") and frame.mirrored():
            image = image.mirrored(True, False)

        return image

    @staticmethod
    def resize_image(image, quality, viewport=None, draft=False):
        # Use one high-quality resample before colour processing, preserving
        # the actual fitted preview size. This replaces the old fixed
        # 480x270 Medium cap and adaptive factor that caused blurry previews.
        if not isinstance(viewport, (tuple, list)):
            viewport = None
        w, h = preview_size(image.width(), image.height(), quality, viewport)
        if draft:
            # While the user is moving an adjustment slider, render a small
            # sharp proxy of the CURRENT frame. After a brief idle interval
            # the surface requests its normal quality again.
            factor = min(1., 640./max(w,h))
            w,h = max(1,round(w*factor)),max(1,round(h*factor))
        if (w, h) != (image.width(), image.height()):
            image = image.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        return image

    def source_image(self, frame, quality, viewport=None):
        return self.resize_image(self.decode_image(frame), quality, viewport)

    def image(self, frame, settings, quality, viewport=None):
        return self.grade_image(self.source_image(frame, quality, viewport), settings)

    def grade_image(self, image, settings, fast=None):
        if not any(v for k,v in settings.items() if k!="blur"):
            return blur_image(image, settings.get("blur",0))
        image = QImage(image).convertToFormat(QImage.Format.Format_RGBA8888)
        # Detach if conversion returned a shared image of the original frame.
        h, w = image.height(), image.width()
        bits = image.bits()  # writable bits also detach a shared QImage
        if hasattr(bits, "setsize"):  # compatibility with Qt5 test bindings
            bits.setsize(image.sizeInBytes())
        data = np.frombuffer(bits, np.uint8, count=image.sizeInBytes())
        rgba = data.reshape(h, image.bytesPerLine())[:, :w*4].reshape(h,w,4)
        if fast is not None and fast.supports(settings):
            try:
                fast.process(rgba, settings)
            except Exception:
                # Restore untouched input on failure.
                raise
        else:
            self.process(rgba, settings)
        return blur_image(image, settings.get("blur",0))


class PreviewFilter(QObject):
    """One in-flight frame plus one replaceable pending frame; never queue a backlog."""
    available = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._condition = Condition()
        self._pending = None
        self._closed = False
        self._thread = None
        self._result = None
        self._notification_pending = False
        self._surface = None
        self._gpu_checked = False
        self.backend = "Preparing"

    def submit(self, frame, settings, quality, generation, viewport=None, token=None, draft=False):
        with self._condition:
            if self._closed:
                return
            self._pending = (frame, dict(settings), quality, generation, viewport, token, bool(draft))
            if not draft and not self._gpu_checked:
                from widgets.gpu_colour import create_surface
                self._surface = create_surface()
                self._gpu_checked = True
            if self._thread is None:
                self._thread = Thread(target=self._run, name="preview-colour", daemon=True)
                self._thread.start()
            self._condition.notify()

    def discard_pending(self):
        with self._condition:
            self._pending = None
            self._result = None

    def take_result(self):
        with self._condition:
            result = self._result
            self._result = None
            self._notification_pending = False
            return result

    def _publish(self, generation, image, error=None):
        with self._condition:
            if self._closed:
                return
            self._result = (generation, image, error)
            notify = not self._notification_pending
            self._notification_pending = True
        if notify:
            try:
                self.available.emit()
            except RuntimeError:
                pass

    def close(self):
        with self._condition:
            self._closed = True
            self._pending = None
            self._result = None
            self._condition.notify_all()
        # A worker may be completing a frame. Signals are guarded below, and
        # the bounded wait prevents a slow decoder from freezing window close.
        if self._thread is not None:
            self._thread.join(timeout=1.0 if self._surface is not None else .25)

    def _run(self):
        processor = ColourProcessor()
        from widgets.gpu_colour import GPUColour, matches_reference
        gpu = None
        gpu_verified = False
        fast = None
        fast_checked = False
        raw_key = raw = source_key = source = None
        last_finished = 0.
        try:
            while True:
                with self._condition:
                    while self._pending is None and not self._closed:
                        self._condition.wait()
                    if self._closed:
                        return
                    quality = self._pending[2]
                    draft = self._pending[6]
                    # Interactive edits have priority. No artificial FPS
                    # delay between slider changes on the same source frame.
                    wait = 0. if draft else 1./QUALITY[quality][2] - (monotonic()-last_finished)
                    if wait > 0:
                        self._condition.wait(timeout=wait)
                        continue
                    frame, settings, quality, generation, viewport, token, draft = self._pending
                    self._pending = None
                started = monotonic()
                try:
                    new_raw_key = (generation, token)
                    key = (new_raw_key, quality, tuple(viewport or ()), draft)
                    if token is None or raw_key != new_raw_key or raw is None:
                        raw = processor.decode_image(frame)
                        raw_key = new_raw_key
                        source_key = None
                    if source_key != key or source is None:
                        source = processor.resize_image(raw, quality, viewport, draft)
                        source_key = key
                    # No shader compilation, OpenCV import or GPU readback
                    # before the first live slider image. The full-grade
                    # worker can use verified acceleration after that.
                    image = None
                    complex_grade=any(settings.get(k,0) for k in
                        ("sharpen","saturation","highlights","brilliance","vignette"))
                    if not draft and gpu is None and self._surface is not None:
                        gpu=GPUColour(self._surface)
                    if not draft and complex_grade and gpu is not None and gpu_verified and not gpu.failed:
                        image=gpu.render(source,settings,key)
                        if image is not None:image=blur_image(image,settings.get("blur",0))
                    if image is None:
                        self.backend = "Live CPU" if draft else "CPU"
                        try:
                            image=processor.grade_image(source,settings,fast)
                        except Exception:
                            fast=None
                            image=processor.grade_image(source,settings)
                    else:
                        self.backend="OpenGL GPU"
                    self._publish(generation,image)
                    # Lazy acceleration initialization AFTER publishing a
                    # full-quality image, only when no newer edit is waiting.
                    with self._condition:
                        idle=self._pending is None and not self._closed
                    if not draft and idle and not fast_checked:
                        fast_checked=True
                        try:
                            from engine.export_acceleration import verified_opencv
                            fast=verified_opencv(processor)
                        except Exception:
                            fast=None
                    # Test shader once on a real complex grade. Keep CPU if
                    # shader + fresh texture upload/readback is slower.
                    with self._condition:
                        idle=self._pending is None and not self._closed
                    if not draft and idle and complex_grade and gpu is not None and not gpu_verified and not gpu.failed and gpu.supports(source,settings):
                        no_blur={**settings,"blur":0}
                        try:
                            reference=processor.grade_image(source,no_blur,fast)
                            candidate=gpu.render(source,no_blur,("warmup",key))
                            if candidate is not None and matches_reference(candidate,reference):
                                t=monotonic()
                                candidate=gpu.render(source,no_blur,("fresh",key))
                                elapsed=monotonic()-t
                                t=monotonic()
                                reference=processor.grade_image(source,no_blur,fast)
                                cpu_elapsed=monotonic()-t
                                if candidate is not None and matches_reference(candidate,reference) and elapsed<=cpu_elapsed*1.10:
                                    gpu_verified=True
                                    print("GPU preview: OpenGL shader active",flush=True)
                                else:
                                    gpu.failed=True;gpu.close()
                            else:
                                gpu.failed=True;gpu.close()
                        except Exception:
                            gpu.failed=True;gpu.close()
                except FrameReadError as error:
                    self._publish(generation, None, "Frame read: " + str(error))
                except Exception as error:
                    self._publish(generation, None, str(error))
                del frame
                last_finished=started
        finally:
            if gpu is not None:gpu.close()
            if self._surface is not None:
                self._surface.deleteLater()
                self._surface=None
