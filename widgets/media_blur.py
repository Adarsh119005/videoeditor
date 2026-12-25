"""Scale-independent soft blur for preview, stills, overlays and full export.

Reduce the image smoothly when the blur radius is large, use a small
separable low-pass kernel at the reduced size, then interpolate back.
Work in premultiplied alpha so transparent edges do not develop dark halos.
"""
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage


def strength(value):
    try:
        return max(0., min(100., float(value or 0)))
    except (ValueError, TypeError):
        return 0.


def blur_image(image, value):
    amount = strength(value)
    if image.isNull() or amount <= 0:
        return image
    w, h = image.width(), image.height()
    radius = min(w, h)*.055*(amount/100.)**1.25
    if radius < .12:
        return image
    # Qt's smooth area downsampling and bilinear enlargement avoid hard
    # pixel blocks. Extra normalized binomial passes soften coarse detail.
    factor = 1. + radius
    sw, sh = max(1, round(w/factor)), max(1, round(h/factor))
    fmt = QImage.Format.Format_RGBA8888_Premultiplied
    small = image.convertToFormat(fmt).scaled(sw, sh, Qt.AspectRatioMode.IgnoreAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
    if radius >= 1.5:
        bits = small.bits()
        if hasattr(bits, "setsize"):
            bits.setsize(small.sizeInBytes())
        data = np.frombuffer(bits, np.uint8, count=small.sizeInBytes()).reshape(sh, small.bytesPerLine())[:, :sw*4].reshape(sh, sw, 4)
        # Two separable binomial passes: [1,2,1]/4, replicated edges.
        for _ in range(2):
            for axis in (0,1):
                v = data.astype(np.uint16)
                total = v*2
                if axis == 0:
                    total[1:] += v[:-1]; total[:-1] += v[1:]
                    total[0] += v[0]; total[-1] += v[-1]
                else:
                    total[:,1:] += v[:,:-1]; total[:,:-1] += v[:,1:]
                    total[:,0] += v[:,0]; total[:,-1] += v[:,-1]
                data[:] = ((total+2)//4).astype(np.uint8)
    return small.scaled(w,h,Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGBA8888)
