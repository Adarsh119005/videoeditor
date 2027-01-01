"""Preview-only, range-based H.264 proxies. Never modify project source paths."""
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Condition, Event, Thread
from time import monotonic
import hashlib
import json
import os
import shutil
import subprocess
import struct
import uuid

from PySide6.QtCore import QObject, Signal
from config import CACHE_DIR
from core import manual_fx as mfx
from core.editing import clip_speed,clip_duration
from core.media import IMAGE_EXT

PROXY_DIR = CACHE_DIR / "preview_proxies_v3"
PROFILES = {"Low": (640, 360, 30, 28), "Medium": (960, 540, 30, 25),
            "High": (1280, 720, 30, 22)}
PROFILE_LABEL = {"Low": "360p", "Medium": "540p", "High": "720p"}
MAX_CACHE_BYTES = 768 * 1024 * 1024
MAX_MERGE_MS = 120000
MAX_QUEUE = 8
MAX_PROXY_BYTES = 256 * 1024 * 1024


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, OSError, RuntimeError):
        return None


@dataclass(frozen=True)
class ProxyJob:
    source: str
    start: int
    end: int
    quality: str
    key: str
    clip: dict | None = None
    previous: tuple | None = None
    clip_id: str = ""


@dataclass(frozen=True)
class PreviewMedia:
    path: str
    media_in: int
    media_out: int
    state: str = "original"  # original, preparing, proxy, failed
    key: str = ""
    retimed: bool = False
    manual: bool = False


def make_job(path, start, end, quality):
    if quality not in PROFILES or end <= start:
        return None
    try:
        p = Path(path).resolve()
        st = p.stat()
        if not p.is_file():
            return None
        start, end = max(0, int(start)), int(end)
        identity = f"v3|{p}|{st.st_size}|{st.st_mtime_ns}|{start}|{end}|{quality}"
        return ProxyJob(str(p), start, end, quality,
                        hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32])
    except (OSError, ValueError, TypeError):
        return None


def make_manual_job(path,start,end,quality,clip,previous=None):
    if end<=start:return None
    try:
        def stamp(p):
            p=Path(p).resolve();st=p.stat()
            return str(p),st.st_size,st.st_mtime_ns
        source=stamp(path)
        prior=None
        if previous and mfx.transition(clip)!='none':
            pp,pi,po=previous
            prior=(stamp(pp),int(pi),int(po))
        data=('manualfx-v4',source,int(start),int(end),quality,clip_speed(clip),clip_duration(clip),
              mfx.signature(clip),prior)
        key=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()[:32]
        # Snapshot only settings needed by the background worker, never the
        # mutable UI/timeline dictionary.
        settings={k:clip[k] for k in ('path','media_type','in','out','speed','slow_motion_mode','clip_effect','incoming_transition','transition_ms','effect_strength','transition_strength') if k in clip}
        return ProxyJob(source[0],int(start),int(end),quality,key,settings,
                        (prior[0][0],prior[1],prior[2]) if prior else None,str(clip.get('id','')))
    except (OSError,ValueError,TypeError,KeyError):return None

def _tempo(speed):
    values=[]
    while speed<.5:values.append(.5);speed/=.5
    while speed>2.:values.append(2.);speed/=2.
    values.append(speed)
    return ','.join(f'atempo={v:.9g}' for v in values)

def manual_proxy_command(exe,job,output):
    c=job.clip;speed=clip_speed(c);fps=60;length=clip_duration(c)/1000
    long,short,_,crf=PROFILES.get(job.quality,PROFILES['High'])
    mode=mfx.preview_motion(c)
    # Small preview-only motion fields; export never uses these lossy files.
    if mode=='clip_flow':
        cap=480 if job.quality in ('Low','Medium') else 640
        factor=min(1,cap/long);long,short=round(long*factor/2)*2,round(short*factor/2)*2
    scale=(f"scale=w='min(iw,if(gte(iw,ih),{long},{short}))':"
           f"h='min(ih,if(gte(iw,ih),{short},{long}))':"
           "force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bilinear,setsar=1")
    vf=f'setpts=(PTS-STARTPTS)/{speed:.9g},{scale},format=yuv420p'
    if mode:vf+=f',tpad=stop_mode=clone:stop_duration=0.3,{mfx.motion_filter(mode,fps,preview=True)}'
    vf+=f',tpad=stop_mode=clone:stop_duration=0.2,fps={fps},trim=duration={length:.6f},setpts=PTS-STARTPTS'
    cmd=[exe,'-hide_banner','-loglevel','error','-nostdin','-y','-threads','1',
         '-filter_threads','1','-filter_complex_threads','1','-ss',f'{job.start/1000:.6f}',
         '-t',f'{(job.end-job.start)/1000:.6f}','-i',job.source]
    prior=None
    if job.previous:
        pp,pi,po=job.previous
        if Path(pp).suffix.lower() in IMAGE_EXT:cmd+=['-threads','1','-i',pp]
        else:cmd+=['-threads','1','-ss',f'{max(pi,po-45)/1000:.6f}','-t','0.12','-i',pp]
        prior='[1:V:0]'
    if mfx.has_visual(c):
        graph=[f'[0:V:0]{vf}[preFX]']
        graph.extend(mfx.visual_graph('[preFX]','[outFX]',c,prior,prefix='pfx'))
        cmd+=['-filter_complex',';'.join(graph),'-map','[outFX]']
    else:cmd+=['-map','0:V:0','-vf',vf]
    cmd+=['-map','0:a?','-sn','-dn','-map_chapters','-1']
    if abs(speed-1.)>1e-6:cmd+=['-af',_tempo(speed)+',apad']
    return cmd+['-t',f'{length:.6f}','-c:v','libx264','-preset','ultrafast','-tune','fastdecode',
                '-crf',str(crf),'-g','30','-bf','0','-r','60','-pix_fmt','yuv420p','-threads','1',
                '-c:a','aac','-b:a','96k','-ar','48000','-movflags','+faststart',str(output)]

def proxy_command(exe, job, output):
    if job.clip is not None:return manual_proxy_command(exe,job,output)
    long, short, fps, crf = PROFILES[job.quality]
    # Fit the orientation; don't enlarge a low-resolution source. Qt plays
    # trimmed proxy time starting at zero, not the original file time.
    vf = (f"scale=w='min(iw,if(gte(iw,ih),{long},{short}))':"
          f"h='min(ih,if(gte(iw,ih),{short},{long}))':"
          "force_original_aspect_ratio=decrease:force_divisible_by=2,"
          f"fps={fps},tpad=stop_mode=clone:stop_duration=0.12")
    return [exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-threads", "1", "-filter_threads", "1",
            "-ss", f"{job.start/1000:.3f}", "-i", job.source,
            "-map", "0:V:0", "-map", "0:a?", "-sn", "-dn", "-map_chapters", "-1",
            "-vf", vf, "-t", f"{(job.end-job.start)/1000:.3f}",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "fastdecode",
            "-crf", str(crf), "-g", str(fps//2), "-bf", "0",
            "-pix_fmt", "yuv420p", "-threads", "1",
            "-c:a", "aac", "-b:a", "96k", "-ar", "48000",
            "-movflags", "+faststart", str(output)]


def generate_proxy(job, output, cancel):
    exe = ffmpeg_exe()
    if not exe:
        return False, "FFmpeg not found"
    # Below-normal priority on Windows, one decoder/encoder thread.
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) |
             getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    try:
        if cancel.is_set():
            return False, "cancelled"
        with subprocess.Popen(proxy_command(exe, job, output),
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              creationflags=flags) as proc:
            # Allow long clips, but never leave hung jobs running forever.
            deadline = monotonic() + max(180, (job.end-job.start)/1000*(25 if job.clip is not None else 10))
            while True:
                if cancel.is_set() or monotonic() > deadline:
                    proc.kill()
                    proc.communicate()
                    return False, "cancelled" if cancel.is_set() else "proxy timed out"
                try:
                    _, err = proc.communicate(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    # Prevent a long/high-motion clip from exhausting a small SSD.
                    if ((output.exists() and output.stat().st_size > MAX_PROXY_BYTES)
                            or shutil.disk_usage(output.parent).free < 128*1024*1024):
                        proc.kill()
                        proc.communicate()
                        return False, "preview cache space limit"
            if proc.returncode != 0:
                return False, err.decode("utf-8", "replace")[-400:].strip() or "FFmpeg proxy failed"
        return output.is_file() and output.stat().st_size > 0, "proxy ready"
    except OSError as e:
        return False, str(e)


def proxy_file_complete(path):
    """Cheap structural validation of our non-fragmented MP4 cache files.

    Reads box headers only, not the video payload. FFmpeg's finalized
    faststart files have ftyp, moov and a sized mdat within EOF. A truncated
    file or interrupted encode is never treated as a finished proxy.
    Decoder errors inside an otherwise valid payload are handled separately.
    """
    try:
        with Path(path).open("rb") as f:
            total = os.fstat(f.fileno()).st_size
            pos = 0
            seen = set()
            for _ in range(4096):
                if pos == total:
                    return {b"ftyp", b"moov", b"mdat"} <= seen
                if pos + 8 > total:
                    return False
                f.seek(pos)
                size, kind = struct.unpack(">I4s", f.read(8))
                header = 8
                if size == 1:
                    if pos + 16 > total:
                        return False
                    size = struct.unpack(">Q", f.read(8))[0]
                    header = 16
                # The generated MP4 is finalized with explicit box sizes.
                if size < header or pos + size > total:
                    return False
                if kind in (b"ftyp", b"moov", b"mdat") and size == header:
                    return False
                seen.add(kind)
                pos += size
            return False
    except (OSError, struct.error, ValueError):
        return False


class ProxyManager(QObject):
    """One asynchronous, bounded queue; file publication is atomic."""
    ready = Signal(str)  # key (also on failure)
    workingChanged = Signal(bool)

    def __init__(self, parent=None, directory=None):
        super().__init__(parent)
        self.directory = Path(directory or PROXY_DIR)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._cv = Condition()
        self._queue = OrderedDict()
        self._current = None
        self._cancel = None
        self._thread = None
        self._closed = False
        self._failed = set()
        self._validated = OrderedDict()
        self.revision = 0
        # Only prune at window startup, never delete media while it is playing.
        self._prune()

    def _prune(self):
        try:
            files = sorted(self.directory.glob("*.mp4"),
                           key=lambda p:p.stat().st_mtime, reverse=True)
            total = 0
            for p in files:
                if ".tmp." in p.name:
                    # An interrupted encoding from an old session isn't a proxy.
                    if __import__("time").time()-p.stat().st_mtime > 86400:
                        p.unlink(missing_ok=True)
                    continue
                total += p.stat().st_size
                if total > MAX_CACHE_BYTES:
                    try: p.unlink()
                    except OSError: pass
        except OSError:
            pass

    def working(self):
        with self._cv:
            return self._current is not None or bool(self._queue)

    def _usable(self, dest):
        # Check a persistent reject marker before trusting even a previously
        # validated file. A Windows player may still hold the MP4 open.
        if dest.with_suffix(".invalid").exists():
            return False
        try:
            st=dest.stat()
            stamp=(st.st_size,st.st_mtime_ns,st.st_ctime_ns)
        except OSError:
            return False
        key=str(dest)
        with self._cv:
            cached=self._validated.get(key)
            if cached is not None and cached[0]==stamp:
                self._validated.move_to_end(key)
                return cached[1]
        ok=proxy_file_complete(dest)
        with self._cv:
            self._validated[key]=(stamp,ok)
            while len(self._validated)>512:
                self._validated.popitem(last=False)
        return ok

    def is_rejected(self, key):
        with self._cv:
            return key in self._failed

    def resolve(self, path, media_in, media_out, quality, span=None, priority=False, request=True):
        original = PreviewMedia(str(path), int(media_in), int(media_out))
        if quality not in PROFILES:
            return original
        a, b = span or (media_in, media_out)
        job = make_job(path, a, b, quality)
        if not job:
            return original
        with self._cv:
            if job.key in self._failed:
                return PreviewMedia(str(path),int(media_in),int(media_out),"failed",job.key)
        dest = self.directory / (job.key + ".mp4")
        if self._usable(dest):
            return PreviewMedia(str(dest), int(media_in)-job.start,
                                int(media_out)-job.start, "proxy", job.key)
        if request:
            self.request(job, priority)
        return PreviewMedia(str(path),int(media_in),int(media_out),"preparing",job.key)

    def resolve_manual(self,path,media_in,media_out,quality,clip,previous=None,priority=False,request=True):
        original=PreviewMedia(str(path),int(media_in),int(media_out),manual=True)
        job=make_manual_job(path,media_in,media_out,quality,clip,previous)
        if job is None:return original
        with self._cv:
            if job.key in self._failed:
                return PreviewMedia(str(path),int(media_in),int(media_out),'failed',job.key,manual=True)
        dest=self.directory/(job.key+'.mp4')
        if self._usable(dest):
            return PreviewMedia(str(dest),0,clip_duration(clip),'proxy',job.key,retimed=True,manual=True)
        if request:self.request(job,priority)
        return PreviewMedia(str(path),int(media_in),int(media_out),'preparing',job.key,manual=True)

    def request(self, job, priority=False):
        with self._cv:
            if self._closed or job.key in self._failed:
                return
            if priority and job.clip_id:
                # Cancel obsolete previews of the same edited clip.
                self._queue=OrderedDict((k,j) for k,j in self._queue.items()
                                        if j.clip_id!=job.clip_id or k==job.key)
                if self._current and self._current.key!=job.key and self._cancel and (
                        self._current.clip_id==job.clip_id or self._current.clip is None):
                    self._cancel.set()
            if self._current and self._current.key == job.key and not (self._cancel and self._cancel.is_set()):
                return
            if job.key in self._queue:
                if priority:
                    self._queue.move_to_end(job.key,last=False)
                return
            if len(self._queue)>=MAX_QUEUE:
                if not priority:
                    return
                self._queue.popitem(last=True)
            self._queue[job.key] = job
            if priority:
                self._queue.move_to_end(job.key,last=False)
            if not self._thread:
                self._thread = Thread(target=self._work, name="preview-proxy", daemon=True)
                self._thread.start()
            self._cv.notify()

    def change_quality(self, quality):
        # Cancel outdated work, including the active conversion.
        with self._cv:
            self._queue = OrderedDict((k,j) for k,j in self._queue.items() if j.quality==quality)
            if self._current and self._current.quality != quality and self._cancel:
                self._cancel.set()
            self._cv.notify_all()

    def _work(self):
        while True:
            with self._cv:
                while not self._queue and not self._closed:
                    self._cv.wait()
                if self._closed:
                    return
                _, job = self._queue.popitem(last=False)
                self._current = job
                cancel = self._cancel = Event()
            try: self.workingChanged.emit(True)
            except RuntimeError: return
            final = self.directory / (job.key+".mp4")
            partial = self.directory / (job.key+".tmp."+uuid.uuid4().hex+".mp4")
            ok = self._usable(final)
            if not ok:
                # Don't exhaust the user's disk space for a preview.
                try:
                    free = shutil.disk_usage(self.directory).free
                except OSError:
                    free = 0
                if free >= 256 * 1024 * 1024:
                    ok, _ = generate_proxy(job, partial, cancel)
                if ok and not cancel.is_set():
                    ok = proxy_file_complete(partial)
                    if ok:
                        try:
                            os.replace(partial, final)
                            final.with_suffix(".invalid").unlink(missing_ok=True)
                            with self._cv:
                                self._validated.pop(str(final), None)
                            ok = self._usable(final)
                        except OSError:
                            # If the old file is still locked by the decoder,
                            # keep using the original, never the broken cache.
                            ok = self._usable(final)
            try: partial.unlink(missing_ok=True)
            except OSError: pass
            with self._cv:
                self._current = None
                self._cancel = None
                if self._closed:
                    return
                if not cancel.is_set():
                    if not ok: self._failed.add(job.key)
                    self.revision += 1
                busy = bool(self._queue)
            try:
                if not cancel.is_set(): self.ready.emit(job.key)
                self.workingChanged.emit(busy)
            except RuntimeError:
                return

    def reject(self, key):
        # Don't retry a decoder failure endlessly this session. Keep using
        # original media. Mark the generated cache for one fresh rebuild
        # next session; do not unlink a file while Qt may hold it open.
        with self._cv:
            if key in self._failed:
                return
            self._failed.add(key)
            self._queue.pop(key, None)
            self.revision += 1
        if len(key)==32 and all(c in "0123456789abcdef" for c in key):
            try:
                (self.directory / (key+".invalid")).touch()
            except OSError:
                pass

    def close(self):
        with self._cv:
            self._closed = True
            self._queue.clear()
            if self._cancel: self._cancel.set()
            self._cv.notify_all()
