"""Bounded, asynchronous timeline thumbnails and audio peak cache.

No decoding or subprocess wait happens inside the Qt paint event. One
worker uses a single decoder thread, and old off-screen jobs are evicted.
"""
from collections import OrderedDict
from threading import Condition, Event, Thread
from time import monotonic
import os
import shutil
import subprocess

import numpy as np
from PySide6.QtCore import QObject, Signal, QSize, Qt
from PySide6.QtGui import QImage, QImageReader

THUMB_W, THUMB_H = 128, 72
WAVE_CHUNK_MS = 30000
WAVE_BIN_MS = 20
SAMPLE_RATE = 8000
MAX_PENDING = 24
MAX_THUMBS = 256
MAX_WAVES = 80


def find_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return None


def _run(args, timeout=15, cancel=None):
    exe = find_ffmpeg()
    if not exe:
        return b""
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) |
             getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    try:
        if cancel is not None and cancel.is_set():
            return b""
        with subprocess.Popen(
            [exe, "-hide_banner", "-loglevel", "error", "-nostdin",
             "-threads", "1", "-filter_threads", "1", *args],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=flags,
        ) as proc:
            deadline = monotonic() + timeout
            while True:
                if (cancel is not None and cancel.is_set()) or monotonic() >= deadline:
                    proc.kill()
                    proc.communicate()
                    return b""
                try:
                    stdout, _ = proc.communicate(timeout=min(.25,max(.01,deadline-monotonic())))
                    return stdout if proc.returncode == 0 else b""
                except subprocess.TimeoutExpired:
                    pass
    except OSError:
        return b""


def decode_thumbnail(path, ms, still=False, cancel=None):
    if still:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid():
            size.scale(THUMB_W, THUMB_H, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(size)
        image = reader.read()
    else:
        data = _run(["-ss", f"{max(0, ms)/1000:.3f}", "-i", path,
                     "-map", "0:v:0", "-an", "-sn", "-frames:v", "1",
                     "-vf", f"scale={THUMB_W}:{THUMB_H}:force_original_aspect_ratio=decrease",
                     "-threads", "1", "-c:v", "mjpeg", "-q:v", "5",
                     "-f", "image2pipe", "pipe:1"], cancel=cancel)
        image = QImage.fromData(data) if data else QImage()
    if image.isNull():
        return None
    return image


def decode_peaks(path, stream, chunk, cancel=None):
    """Peak amplitude in fixed-duration bins, not a simulated waveform."""
    start = chunk * WAVE_CHUNK_MS
    data = _run(["-ss", f"{start/1000:.3f}", "-i", path,
                 "-map", f"0:a:{stream}", "-vn", "-sn",
                 "-t", str(WAVE_CHUNK_MS / 1000),
                 "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"],
                timeout=25, cancel=cancel)
    if not data:
        return None
    samples = np.abs(np.frombuffer(data, dtype="<i2").astype(np.int32))
    n = SAMPLE_RATE * WAVE_BIN_MS // 1000
    if samples.size % n:
        samples = np.pad(samples, (0, n - samples.size % n))
    return (samples.reshape(-1, n).max(axis=1) / 32768.).astype(np.float32)


class TimelineMedia(QObject):
    updated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cv = Condition()
        self._pending = OrderedDict()
        self._inflight = None
        self._thumbs = OrderedDict()
        self._waves = OrderedDict()
        self._thread = None
        self._closed = False
        self._cancel = Event()
        self._suspended = False
        self._job_cancel = None

    def _get(self, key):
        with self._cv:
            cache = self._thumbs if key[0] == "thumb" else self._waves
            if key in cache:
                cache.move_to_end(key)
                return cache[key]
            if self._closed or self._suspended or key == self._inflight or key in self._pending:
                return None
            if len(self._pending) >= MAX_PENDING:
                return None
            self._pending[key] = None
            if self._thread is None:
                self._thread = Thread(target=self._work, name="timeline-media", daemon=True)
                self._thread.start()
            self._cv.notify()
            return None

    def thumbnail(self, path, ms, still=False, nearest=False):
        key = ("thumb", str(path), 0 if still else max(0, int(ms)), bool(still))
        # Floating cards reuse already-decoded filmstrip images immediately
        # while exact previews for their new cell sizes are being decoded.
        image = self._get(key)
        if image is None and nearest:
            with self._cv:
                candidates = [(abs(k[2]-key[2]), value) for k,value in self._thumbs.items()
                              if k[1]==key[1] and k[3]==key[3] and value is not None]
                if candidates:
                    image = min(candidates,key=lambda v:v[0])[1]
        return image

    def wave(self, path, stream, chunk):
        return self._get(("wave", str(path), max(0, int(stream)), max(0, int(chunk))))

    def _work(self):
        while True:
            with self._cv:
                while (not self._pending or self._suspended) and not self._closed:
                    self._cv.wait()
                if self._closed:
                    return
                key, _ = self._pending.popitem(last=False)
                self._inflight = key
                cancel = self._job_cancel = Event()
            kind, path, a, b = key
            try:
                result = decode_thumbnail(path, a, b, cancel) if kind == "thumb" else decode_peaks(path, a, b, cancel)
            except Exception:
                # Missing/damaged media should not stop other timeline jobs.
                result = None
            with self._cv:
                self._inflight = None
                self._job_cancel = None
                if self._closed:
                    return
                if cancel.is_set():
                    continue
                cache = self._thumbs if kind == "thumb" else self._waves
                cache[key] = result
                limit = MAX_THUMBS if kind == "thumb" else MAX_WAVES
                while len(cache) > limit:
                    cache.popitem(last=False)
            try:
                self.updated.emit()
            except RuntimeError:
                return

    def set_suspended(self, suspended):
        suspended=bool(suspended)
        with self._cv:
            if suspended==self._suspended:
                return
            self._suspended=suspended
            if suspended:
                self._pending.clear()
                if self._job_cancel:self._job_cancel.set()
            self._cv.notify_all()
        if not suspended:
            self.updated.emit()

    def discard_pending(self):
        with self._cv:
            self._pending.clear()

    def close(self):
        with self._cv:
            self._closed = True
            self._cancel.set()
            if self._job_cancel:self._job_cancel.set()
            self._pending.clear()
            self._thumbs.clear()
            self._waves.clear()
            self._cv.notify_all()
        # Never stall window close; the current decoder notices cancellation
        # on the next short communicate timeout and kills its subprocess.
