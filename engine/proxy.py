"""Lightweight preview proxies.

Editors like Premiere/DaVinci/CapCut never play heavy camera files directly:
they decode a small, easy-to-seek copy (a "proxy") for the preview and use the
ORIGINAL file for export. Heavy sources (4K, 60 fps, HEVC, high bitrate) are
what make QMediaPlayer + QGraphicsVideoItem stutter, because every frame has
to be decoded and copied to the CPU for painting.

Proxies are made in the background (one ffmpeg job at a time) and cached in
CACHE_DIR/proxies, so each source is converted only once.
"""
import hashlib
import os
import re
import subprocess
import threading
from pathlib import Path

import imageio_ffmpeg
from PySide6.QtCore import QObject, Signal

from config import CACHE_DIR

PROXY_DIR = CACHE_DIR / "proxies"
PROXY_DIR.mkdir(parents=True, exist_ok=True)

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
MAX_LONG_EDGE = 1280      # preview never needs more than 720p
MAX_FPS = 30.5
MAX_KBPS = 8000
FLAGS = 0x08000000 if os.name == "nt" else 0


def _key(path):
    st = os.stat(path)
    raw = f"{path}|{st.st_size}|{int(st.st_mtime)}|alltracks"
    return hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:20]


def _probe(exe, path):
    r = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True,
                       text=True, encoding="utf-8", errors="ignore",
                       creationflags=FLAGS)
    line = next((l for l in r.stderr.splitlines() if "Video:" in l), "")
    if not line:
        return None
    codec = re.search(r"Video:\s*(\w+)", line)
    size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
    fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
    kbps = re.search(r"bitrate:\s*(\d+)\s*kb/s", r.stderr)
    return {
        "codec": codec.group(1).lower() if codec else "",
        "long": max(int(size.group(1)), int(size.group(2))) if size else 0,
        "fps": float(fps.group(1)) if fps else 0.0,
        "kbps": int(kbps.group(1)) if kbps else 0,
    }


class ProxyManager(QObject):
    ready = Signal(str)       # original path whose proxy just became available
    started = Signal(str)

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._seen = set()
        self._queue = []
        self._thread = None

    # -- public -----------------------------------------------------------
    def lookup(self, path):
        """Path the preview player should open (proxy if ready, else original)."""
        path = str(path)
        suffix = Path(path).suffix.lower()
        if suffix in IMAGES or suffix in AUDIO or not os.path.isfile(path):
            return path
        try:
            key = _key(path)
        except OSError:
            return path
        proxy = PROXY_DIR / f"{key}.mp4"
        if proxy.is_file():
            return str(proxy)
        if (PROXY_DIR / f"{key}.skip").is_file():
            return path
        self.request(path, key)
        return path

    def request(self, path, key=None):
        path = str(path)
        with self._lock:
            if path in self._seen:
                return
            self._seen.add(path)
            self._queue.append(path)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="proxy", daemon=True)
                self._thread.start()

    # -- worker -----------------------------------------------------------
    def _run(self):
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        while True:
            with self._lock:
                if not self._queue:
                    self._thread = None
                    return
                path = self._queue.pop(0)
            try:
                self._make(exe, path)
            except Exception:
                pass

    def _make(self, exe, path):
        key = _key(path)
        proxy = PROXY_DIR / f"{key}.mp4"
        skip = PROXY_DIR / f"{key}.skip"
        if proxy.is_file() or skip.is_file():
            return
        info = _probe(exe, path)
        if info is None:
            skip.write_text("no video")
            return
        heavy = (info["codec"] != "h264" or info["long"] > MAX_LONG_EDGE
                 or info["fps"] > MAX_FPS or info["kbps"] > MAX_KBPS)
        if not heavy:
            skip.write_text("light enough")
            return
        self.started.emit(path)
        tmp = PROXY_DIR / f"{key}.tmp.mp4"
        vf = []
        if info["fps"] > MAX_FPS:
            vf.append("fps=30")
        vf.append("scale=-2:'min(720,ih)'")
        cmd = [exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-i", path, "-map", "0:v:0", "-map", "0:a?",
               "-vf", ",".join(vf),
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
               "-g", "15", "-keyint_min", "15", "-sc_threshold", "0",
               "-pix_fmt", "yuv420p", "-threads", "2",
               "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
               str(tmp)]
        r = subprocess.run(cmd, capture_output=True, creationflags=FLAGS)
        if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, proxy)
            self.ready.emit(path)
        else:
            tmp.unlink(missing_ok=True)
            skip.write_text("proxy failed")


_manager = None


def proxies():
    global _manager
    if _manager is None:
        _manager = ProxyManager()
    return _manager
