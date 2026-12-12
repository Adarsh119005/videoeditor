import os
import re
import subprocess
import imageio_ffmpeg
from PySide6.QtWidgets import QFrame, QVBoxLayout, QLabel

RATIOS = {
    "Original": None,
    "16:9": 16 / 9,
    "9:16": 9 / 16,
    "1:1": 1.0,
    "4:5": 4 / 5,
    "4:3": 4 / 3,
}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".wmv", ".mpg", ".mpeg"}
LIVE_VIDEO = {"Scale", "Rotation", "Opacity", "Brightness", "Contrast",
              "Saturation", "Sharpen", "Temperature", "Vignette"}
IMAGE_DURATION = 5.0  # seconds an imported image stays on the timeline


def fmt(t):
    t = max(0, t)
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def make_panel(title, content):
    """A dark rounded panel with a title bar, like in real editors."""
    frame = QFrame()
    frame.setObjectName("panel")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    label = QLabel(title)
    label.setObjectName("panelTitle")
    lay.addWidget(label)
    lay.addWidget(content, stretch=1)
    return frame


def probe_duration(path):
    """Length of a video/audio file in seconds, using the bundled FFmpeg. None if unreadable."""
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    flags = 0x08000000 if os.name == "nt" else 0  # no console window flash on Windows
    try:
        r = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True,
                           text=True, encoding="utf-8", errors="ignore", creationflags=flags)
    except OSError:
        return None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
