"""Content-addressed, lossless, export-profile-specific adjustment cache.

Only derived video files are written. Project media paths and original files
are never changed. Audio and composition remain on the normal export timeline.
"""
from dataclasses import dataclass
from pathlib import Path
from copy import deepcopy
import hashlib
import json
import os
import shutil

from config import CACHE_DIR
from core.editing import clip_duration,clip_speed
from core import manual_fx as mfx
from core.media import media_kind
from core.keyframes import constant_group
from core.background import resolved_clip
from engine.export_video import graphics_size,normalized_options,RESOLUTIONS,FPS_OPTIONS

CACHE_VERSION=3
RENDER_DIR=CACHE_DIR/"adjustment_renders_v1"
MAX_CACHE_BYTES=4*1024**3
MIN_FREE_BYTES=1024**3
MIN_JOB_BYTES=16*1024**2


def profile(value=None):
    p=value or {}
    try:
        resolution=int(p.get("resolution",1080))
        fps=int(p.get("fps",60))
    except (ValueError,TypeError):
        resolution,fps=1080,60
    if resolution not in RESOLUTIONS:resolution=1080
    if fps not in FPS_OPTIONS:fps=60
    optical=p.get("optical",False)
    if fps!=60 or optical not in ("fast","fastest","quality",True):
        optical=False
    if optical is True:optical="fast"
    return {"resolution":resolution,"fps":fps,"hq_scale":bool(p.get("hq_scale",False)),
            "optical":optical}


def profile_for_export(options,optical=False):
    p=profile({**(options or {}),"optical":optical})
    return p


def label(p):
    p=profile(p)
    extra=(" + Optical Flow" if p["optical"] else "")+(" + Lanczos" if p["hq_scale"] else "")
    return f'{p["resolution"]}p / {p["fps"]} fps{extra}'


def adjusted_clip(clip):
    if media_kind(clip)!="video" or mfx.has_visual(clip):return False
    if mfx.preview_motion(clip):return True
    static=constant_group(clip,"adjustments")
    if static is not None:return any(static.values())
    if any(clip.get("adjustments",{}).values()):return True
    return any(frame.get("value",0) for frames in clip.get("keyframes",{}).get("adjustments",{}).values()
               for frame in frames)


def _identity(path):
    p=Path(path).resolve()
    st=p.stat()
    if not p.is_file():raise OSError("Missing source media")
    return str(p),st.st_size,st.st_mtime_ns


def _digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CacheSpec:
    key:str
    clip:dict
    profile:dict
    canvas:tuple
    start:int
    duration:int
    first_frame:int
    frames:int
    source_stamp:tuple
    alternate_keys:tuple=()

    @property
    def first_time(self):return self.first_frame*1000/self.profile["fps"]

    def job(self):
        return {"key":self.key,"clip":self.clip,"profile":self.profile,
                "canvas":list(self.canvas),"start":self.start,"duration":self.duration,
                "first_frame":self.first_frame,"frames":self.frames,
                "source_stamp":list(self.source_stamp)}


def make_spec(project,clip,start,p):
    if not adjusted_clip(clip):return None
    try:
        p=profile(p);fps=p["fps"]
        length=clip_duration(clip)
        first=(int(start)*fps+999)//1000
        last=((int(start)+length)*fps+999)//1000
        frames=last-first
        if frames<=0:return None
        path,mi,mo=resolved_clip(clip,strict=True)
        canvas=graphics_size(project,p)
        source=_identity(path)
        # Only material that changes the graded video contributes to the key.
        # Text, audio, overlay, rotation and transform edits keep it valid.
        adjustments=dict(clip.get("adjustments",{}))
        keyed=clip.get("keyframes",{}).get("adjustments",{})
        static=constant_group(clip,"adjustments")
        if static is not None:
            # The true evaluated grade is independent of redundant keys
            # added by transform animation; share an identical static cache.
            adjustments=static
            keyed={}
        if not adjustments.get("blur"):adjustments.pop("blur",None)
        # Cache frames are rendered on graphics_size(), not at the final
        # encoder size. 1080p and 1440p/2160p often have the exact same
        # canvas; share only when dimensions and all other settings match.
        canonical={**p,"resolution":1080} if p["resolution"]>1080 and not p["optical"] and canvas==graphics_size(project,{**p,"resolution":1080}) else p
        flow_backend = "ffmpeg"
        if mfx.effective_motion(clip,p["optical"]) in ("fast","fastest") and p["resolution"]<=1080:
            from engine.optical_flow import backend
            if backend() is not None:flow_backend="dis"
        payload={"version":CACHE_VERSION,"flow_backend":flow_backend,"source":source,
                 "trim":[int(mi),int(mo)],"speed":clip_speed(clip),"motion":mfx.signature(clip)[:2],
                 "length":length,"phase":first*1000-int(start)*fps,"frames":frames,
                 "canvas":canvas,"profile":canonical,"adjustments":adjustments,
                 "keyframes":keyed}
        key=_digest(payload)
        alternate=() if canonical==p else (_digest({**payload,"profile":p}),)
        c=deepcopy(clip);c["start"]=int(start);c["duration"]=length
        return CacheSpec(key,c,p,tuple(canvas),int(start),length,first,frames,source,alternate)
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        return None


def specs(project,p=None):
    pos=0;result=[]
    for c in project.get("clips",[]):
        s=make_spec(project,c,pos,p)
        if s:result.append(s)
        pos+=clip_duration(c)
    return result


def paths(key,directory=None):
    root=Path(directory or RENDER_DIR)
    # Never let external input select a path outside the cache.
    if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("Invalid render cache key")
    return root/(key+".mkv"),root/(key+".json")


def lookup(spec,directory=None):
    if spec is None:return None
    for key in (spec.key,*spec.alternate_keys):
        try:
            video,meta=paths(key,directory)
            m=json.loads(meta.read_text(encoding="utf-8"))
            if (m.get("version")!=CACHE_VERSION or m.get("key")!=key
                    or m.get("frames")!=spec.frames or m.get("fps")!=spec.profile["fps"]
                    or not isinstance(m.get("opaque"),bool)
                    or video.stat().st_size!=m["bytes"] or m["bytes"]<=0):
                continue
            w,h=int(m["width"]),int(m["height"])
            if not (2<=w<=spec.canvas[0] and 2<=h<=spec.canvas[1]):
                continue
            return {**m,"path":str(video)}
        except (OSError,ValueError,KeyError,TypeError,OverflowError):
            continue
    return None


def summary(project,p,directory=None):
    count=sum(adjusted_clip(c) for c in project.get("clips",[]))
    ready=sum(lookup(s,directory) is not None for s in specs(project,p))
    return ready,count


def room(directory,protected=(),limit_bytes=MAX_CACHE_BYTES):
    """Prune only older derived files outside the currently open project.

    Run between jobs only, never while the export reader is active.
    """
    root=Path(directory);root.mkdir(parents=True,exist_ok=True)
    pinned=set(protected);files=[]
    for v in root.glob("*.mkv"):
        if len(v.stem)!=64 or any(c not in "0123456789abcdef" for c in v.stem):
            continue
        try:
            st=v.stat();files.append((st.st_mtime,st.st_size,v))
        except OSError:pass
    total=sum(x[1] for x in files)
    free=shutil.disk_usage(root).free
    # Reserve space for a reasonable job rather than churn the current timeline.
    for _,size,v in sorted(files):
        if limit_bytes-total>=512*1024**2 and free-MIN_FREE_BYTES>=512*1024**2:break
        if v.stem in pinned:continue
        try:
            v.unlink()
            v.with_suffix(".json").unlink(missing_ok=True)
            total-=size;free+=size
        except OSError:pass
    return max(0,min(limit_bytes-total,free-MIN_FREE_BYTES))


def render_seed(clip):
    # Both direct export and cached render use the same deterministic grain
    # stream for a clip, independent of preceding clips and export cache hits.
    data={"path":clip.get("path"),"in":clip.get("in"),"out":clip.get("out"),
          "speed":clip_speed(clip)}
    return int(_digest(data)[:16],16)
