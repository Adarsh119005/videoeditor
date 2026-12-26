"""Separate, streaming FFmpeg upscaler. No timeline or Qt dependencies."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from fractions import Fraction

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
THREADS = str(max(1, min(8, os.cpu_count() or 2)))
PRESETS = {1080: "1080p (Full HD)", 1440: "1440p (2K / QHD)", 2160: "2160p (4K / UHD)"}


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class MediaInfo:
    width: int
    height: int
    fps: float
    duration: float
    sar: float = 1.0
    rotation: int = 0
    hdr: bool = False

    @property
    def aspect(self):
        ratio = self.width * self.sar / self.height
        return 1 / ratio if self.rotation % 180 else ratio


def content_size(info, level):
    """Fit the picture within the resolution preset, without stretching."""
    if level not in PRESETS:
        raise ValueError("Select 1080p, 1440p or 2160p.")
    aspect = info.aspect
    long_side = round(level * 16 / 9)
    limit_w, limit_h = (long_side, level) if aspect >= 1 else (level, long_side)
    w = min(limit_w, limit_h * aspect)
    h = w / aspect
    return max(2, round(w / 2) * 2), max(2, round(h / 2) * 2)


def target_size(info, level):
    """Guarantee the selected short edge. Very wide/tall inputs get black padding."""
    w, h = content_size(info, level)
    return max(level, w), max(level, h)


def ffmpeg_candidates():
    paths = [os.getenv("IMAGEIO_FFMPEG_EXE"), shutil.which("ffmpeg")]
    try:
        import imageio_ffmpeg
        paths.append(imageio_ffmpeg.get_ffmpeg_exe())
    except (ImportError, RuntimeError, OSError):
        pass
    seen = set()
    for path in paths:
        if path:
            full = shutil.which(path) or path
            key = os.path.normcase(os.path.abspath(full))
            if key not in seen:
                seen.add(key)
                yield full


def ffmpeg_path():
    for exe in ffmpeg_candidates():
        try:
            result = subprocess.run([exe, "-version"], capture_output=True, timeout=5,
                                    creationflags=NO_WINDOW)
            if result.returncode == 0:
                return exe
        except (OSError, subprocess.SubprocessError):
            pass
    raise RuntimeError("FFmpeg not found. Install imageio-ffmpeg or add FFmpeg to PATH.")


def _number(value, default=0.0):
    try:
        result = float(Fraction(str(value).replace(":", "/")))
        return result if math.isfinite(result) else default
    except (ValueError, ZeroDivisionError, TypeError):
        return default


def probe_media(path, exe=None):
    path = str(Path(path).resolve())
    exe = exe or ffmpeg_path()
    suffix = ".exe" if os.name == "nt" else ""
    sibling = Path(exe).parent / ("ffprobe" + suffix)
    probe = str(sibling) if sibling.is_file() else shutil.which("ffprobe")
    if probe:
        try:
            result = subprocess.run([probe, "-v", "error", "-show_streams", "-show_format",
                                     "-of", "json", path], capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=15,
                                    creationflags=NO_WINDOW)
            data = json.loads(result.stdout)
            stream = next(s for s in data["streams"] if s.get("codec_type") == "video"
                          and not s.get("disposition", {}).get("attached_pic"))
            rotation = stream.get("tags", {}).get("rotate", 0)
            for side in stream.get("side_data_list", []):
                rotation = side.get("rotation", rotation)
            duration = _number(stream.get("duration")) or _number(data.get("format", {}).get("duration"))
            return MediaInfo(int(stream["width"]), int(stream["height"]),
                             _number(stream.get("avg_frame_rate")) or _number(stream.get("r_frame_rate")),
                             duration, _number(stream.get("sample_aspect_ratio"), 1) or 1,
                             round(_number(rotation)), stream.get("color_transfer") in ("smpte2084", "arib-std-b67"))
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration, TypeError):
            pass
    # imageio-ffmpeg ships FFmpeg but not FFprobe; parse FFmpeg's stream summary.
    result = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=15, creationflags=NO_WINDOW)
    log = result.stderr
    lines = [line for line in log.splitlines() if "Stream #" in line and "Video:" in line
             and "attached pic" not in line.lower()]
    if not lines:
        raise ValueError("No readable video stream found.")
    line = lines[0]
    size = re.search(r"(?<![\w])([1-9]\d{1,5})x([1-9]\d{1,5})(?![\w])", line)
    if not size:
        raise ValueError("Could not read the video dimensions.")
    fps = re.search(r"([\d.]+)\s+fps", line)
    sar = re.search(r"SAR\s+([\d]+:[\d]+)", line)
    duration = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", log)
    seconds = (int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3])) if duration else 0.0
    # Rotation is metadata on the first real video stream, not later audio/cover streams.
    block = log.split(line, 1)[1].split("Stream #", 1)[0]
    rot = re.search(r"(?:rotation of|rotate\s*:)\s*(-?[\d.]+)", block)
    return MediaInfo(int(size[1]), int(size[2]), float(fps[1]) if fps else 0.0,
                     seconds, _number(sar[1], 1) if sar else 1.0,
                     round(float(rot[1])) if rot else 0, "smpte2084" in line or "arib-std-b67" in line)


@dataclass(frozen=True)
class Route:
    title: str
    encoder: str
    gpu_filter: str = ""


CPU = Route("CPU · FFmpeg", "libx264")
HARDWARE = [
    Route("Intel Quick Sync · GPU scaling + encoding", "h264_qsv", "qsv"),
    Route("NVIDIA CUDA · GPU scaling + encoding", "h264_nvenc", "cuda"),
    Route("Intel Quick Sync · hardware encoding", "h264_qsv"),
    Route("NVIDIA NVENC · hardware encoding", "h264_nvenc"),
    Route("AMD AMF · hardware encoding", "h264_amf"),
]


def build_command(exe, source, destination, info, level, route, detail=False, trial=False):
    mode = detail if isinstance(detail, str) else ("detail" if detail else "fast")
    quality = mode != "fast"
    w, h = target_size(info, level)
    command = [exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-progress", "pipe:1", "-nostats", "-filter_threads", "2"]
    if route.gpu_filter == "qsv":
        command += ["-hwaccel", "qsv", "-hwaccel_output_format", "qsv", "-noautorotate"]
    elif route.gpu_filter == "cuda":
        command += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-noautorotate"]
    command += ["-i", str(source), "-map", "0:V:0"]
    if route.gpu_filter == "qsv":
        filt = f"scale_qsv=w={w}:h={h}:format=nv12,setsar=1"
    elif route.gpu_filter == "cuda":
        filt = f"scale_cuda=w={w}:h={h}:format=nv12:interp_algo=bicubic,setsar=1"
    else:
        cw, ch = content_size(info, level)
        filt = ("hqdn3d=1.7:1.4:3.0:2.5," if mode == "restore" else "")
        filt += f"scale={cw}:{ch}:flags={'lanczos' if mode in ('detail', 'restore') else 'bicubic'},setsar=1"
        if mode in ("detail", "restore"):
            filt += ",unsharp=5:5:0.35:5:5:0.0"
        if (cw, ch) != (w, h):
            filt += f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black"
    command += ["-vf", filt, "-c:v", route.encoder]
    if route.encoder == "libx264":
        command += ["-preset", "veryfast" if quality else "ultrafast", "-crf", "18" if quality else "20",
                    "-threads", THREADS, "-pix_fmt", "yuv420p"]
    else:
        rate = round({1080: 12000, 1440: 20000, 2160: 35000}[level] *
                     (1.25 if info.fps > 40 else 1.0) * (1.2 if quality else 1.0))
        if route.encoder == "h264_qsv":
            command += ["-preset", "veryfast", "-async_depth", "4"]
        elif route.encoder == "h264_nvenc":
            command += ["-preset", "p1"]
        elif route.encoder == "h264_amf":
            command += ["-quality", "speed"]
        command += ["-b:v", f"{rate}k", "-maxrate", f"{round(rate*1.5)}k", "-bufsize", f"{rate*2}k"]
        if not route.gpu_filter:
            command += ["-pix_fmt", "nv12" if route.encoder != "h264_nvenc" else "yuv420p"]
    command += ["-fps_mode", "passthrough", "-metadata:s:v:0", "rotate=0"]
    if trial:
        command += ["-an", "-frames:v", "3", "-f", "null", "-"]
    else:
        command += ["-map", "0:a?", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", "-f", "mp4", str(destination)]
    return command


class Upscaler:
    """Runs a single job, selecting a tested hardware route, with cancellation."""
    def __init__(self):
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._process = None

    def cancel(self):
        self._cancel.set()
        with self._lock:
            process = self._process
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def _check(self):
        if self._cancel.is_set():
            raise Cancelled()

    def _spawn(self, command):
        self._check()
        with self._lock:
            self._check()
            self._process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             text=True, encoding="utf-8", errors="replace",
                                             creationflags=NO_WINDOW)
            return self._process

    def _clear(self, process):
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout:
            process.stdout.close()
        with self._lock:
            if self._process is process:
                self._process = None

    def _capture(self, command, timeout=12):
        p = self._spawn(command)
        try:
            try:
                out, _ = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                out, _ = p.communicate()
                self._check()
                return False, out
            self._check()
            return p.returncode == 0, out
        finally:
            self._clear(p)

    def _render(self, command, info, progress):
        p = self._spawn(command)
        tail = []
        speed = ""
        try:
            for line in p.stdout:
                self._check()
                line = line.strip()
                if line.startswith("speed="):
                    speed = line.split("=", 1)[1].strip()
                elif line.startswith("out_time_us="):
                    try:
                        elapsed = max(0, int(line.split("=", 1)[1]) / 1_000_000)
                        pct = min(99, int(elapsed / info.duration * 100)) if info.duration > 0 else -1
                        progress(pct, elapsed, speed)
                    except ValueError:
                        pass
                elif "=" not in line or line.startswith("["):
                    tail.append(line)
                    tail = tail[-12:]
            p.wait()
            self._check()
            return p.returncode == 0, "\n".join(tail)
        finally:
            self._clear(p)

    def run(self, source, destination, info, level, detail=False, force_cpu=False,
            status=lambda message: None, progress=lambda percent, seconds, speed: None):
        source, destination = Path(source).resolve(), Path(destination).resolve()
        if source == destination:
            raise ValueError("Choose a different output path. The original video will not be overwritten.")
        if not source.is_file():
            raise FileNotFoundError(source)
        if destination.suffix.lower() != ".mp4":
            raise ValueError("Output must use the .mp4 extension.")
        if not destination.parent.is_dir():
            raise ValueError("Output folder does not exist.")
        self._check()
        exe = ffmpeg_path()
        status("Checking available encoders…")
        ok, encoders = self._capture([exe, "-hide_banner", "-encoders"], timeout=8)
        if not ok:
            raise RuntimeError("Cannot query FFmpeg encoders.")
        available = set(re.findall(r"(?m)^\s*V\S{5}\s+(\S+)", encoders))
        routes = []
        quality = detail not in (False, "fast")
        if not force_cpu:
            for route in HARDWARE:
                if route.encoder not in available:
                    continue
                # Native decode/filter paths cannot automatically rotate or correct pixels.
                if route.gpu_filter and (quality or info.rotation % 360 or abs(info.sar - 1) > 0.001
                                         or content_size(info, level) != target_size(info, level)):
                    continue
                status("Testing " + route.title + "…")
                ok, _ = self._capture(build_command(exe, source, None, info, level, route, detail, True), 10)
                if ok:
                    routes.append(route)
                    break
        # CPU is always a fallback, including after a real GPU job fails.
        if CPU.encoder in available:
            routes.append(CPU)
        if not routes:
            raise RuntimeError("No usable H.264 encoder found in FFmpeg.")
        fd, temp_name = tempfile.mkstemp(prefix=".upscale-", suffix=".mp4", dir=destination.parent)
        os.close(fd)
        temporary = Path(temp_name)
        try:
            errors = []
            for route in routes:
                self._check()
                status("Upscaling with " + route.title + "…")
                progress(0, 0, "")
                ok, log = self._render(build_command(exe, source, temporary, info, level, route, detail), info, progress)
                if ok and temporary.stat().st_size > 0:
                    self._check()
                    os.replace(temporary, destination)
                    progress(100, info.duration, "")
                    return route.title
                errors.append(route.title + ": " + (log or "FFmpeg failed"))
                if route != CPU:
                    status("Hardware failed during processing. Retrying on CPU…")
            raise RuntimeError("\n\n".join(errors))
        finally:
            temporary.unlink(missing_ok=True)
