
import time
import threading
import cv2

from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage


class ThumbCache(QObject):

    ready = Signal()
    H = 56

    def __init__(self):
        super().__init__()

        self.data = {}
        self.started = set()

        self._executor = ThreadPoolExecutor(
            max_workers=1
        )

        self._playing = threading.Event()

    def set_playing(self, playing):
        if playing:
            self._playing.set()
        else:
            self._playing.clear()

    def frame_at(self, path, t):

        if path not in self.started:
            self.started.add(path)
            self._executor.submit(self._load, path)

        entry = self.data.get(path)

        if not entry:
            return None

        step, frames = entry

        i = min(
            len(frames) - 1,
            max(0, int(t / step))
        )

        while i > 0 and frames[i] is None:
            i -= 1

        return frames[i]

    def _load(self, path):

        cap = cv2.VideoCapture(path)

        try:
            if not cap.isOpened():
                return

            fps = cap.get(cv2.CAP_PROP_FPS) or 30
            n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0

            dur = n / fps

            if dur <= 0:
                return

            step = max(2.0, dur / 40)
            count = max(1, int(dur / step) + 1)

            frames = [None] * count

            self.data[path] = (step, frames)

            for i in range(count):

                # Pause thumbnail work during playback
                while self._playing.is_set():
                    time.sleep(0.15)

                cap.set(
                    cv2.CAP_PROP_POS_MSEC,
                    i * step * 1000
                )

                ok, bgr = cap.read()

                if not ok:
                    continue

                h = self.H

                w = max(
                    1,
                    int(bgr.shape[1] * h / bgr.shape[0])
                )

                small = cv2.resize(
                    bgr,
                    (w, h),
                    interpolation=cv2.INTER_AREA
                )

                rgb = cv2.cvtColor(
                    small,
                    cv2.COLOR_BGR2RGB
                )

                frames[i] = QImage(
                    rgb.data,
                    w,
                    h,
                    3 * w,
                    QImage.Format_RGB888
                ).copy()

                if i % 10 == 0:
                    self.ready.emit()

                time.sleep(0.05)

        finally:
            cap.release()
            self.ready.emit()
