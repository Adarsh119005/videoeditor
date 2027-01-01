"""Local beat markers and safe compatibility import for editable draft JSON.

No downloaded effects, external AI requests, executable expressions or new models.
Markers are source milliseconds, so moving, trimming or retiming music keeps sync.
"""
from pathlib import Path
from statistics import median
from uuid import uuid4
import json
import math
import shutil
import subprocess
from bisect import bisect_left, bisect_right
from core.editing import clip_speed
from core.media import media_kind
from core.tracks import add_item, ensure_tracks
from core.text import add_text
from core.overlays import DEFAULT_OVERLAY_STYLE

def source_range(item):
    start = max(0, int(item.get("source_in", 0)))
    return start, start + max(1, round(item["duration"] * clip_speed(item)))

def beat_times(item, start=None, end=None):
    if item.get("type") != "audio":
        return []
    a,b=source_range(item)
    origin=int(item["start"]); speed=clip_speed(item)
    marks=item.get("beat_markers",[])
    if not marks:return []
    lo=max(a,a+(start-origin)*speed) if start is not None else a
    hi=min(b,a+(end-origin)*speed) if end is not None else b
    return [origin+round((m-a)/speed) for m in marks[bisect_left(marks,lo):bisect_left(marks,hi)]]

def all_beats(project, start=None, end=None):
    return sorted({t for tr in project.get("tracks",[]) if tr.get("type")=="audio"
                   for item in tr.get("items",[]) for t in beat_times(item,start,end)})

def scan_beats(path, source_in, source_out, audio_track=0, every=1, gap_ms=100,
               progress=lambda p: None, cancelled=lambda: False):
    """Bound analysis memory with overlapping 30-second windows. All returned
    marks have observed audio attacks; tempo estimates never create fake marks."""
    import numpy as np
    from engine.badass_runtime import beat_analysis
    exe=shutil.which("ffmpeg")
    if not exe:
        try:
            import imageio_ffmpeg
            exe=imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as exc:raise RuntimeError("FFmpeg is required.") from exc
    if source_out<=source_in:raise ValueError("Empty music range.")
    sr=16000; step=30000; overlap=1500
    marks=[]; tempos=[]; confidence=[]
    for start in range(source_in,source_out,step):
        if cancelled():raise InterruptedError("Beat generation cancelled.")
        end=min(source_out,start+step); left=max(source_in,start-overlap); right=min(source_out,end+overlap)
        cmd=[exe,"-hide_banner","-loglevel","error","-nostdin","-threads","1",
             "-ss",str(left/1000),"-i",str(path),"-t",str((right-left)/1000),
             "-map",f"0:a:{max(0,int(audio_track))}","-vn","-ac","1","-ar",str(sr),"-f","f32le","pipe:1"]
        with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)|getattr(subprocess,"BELOW_NORMAL_PRIORITY_CLASS",0)) as proc:
            while True:
                if cancelled():
                    proc.kill();proc.communicate();raise InterruptedError("Beat generation cancelled.")
                try:raw,err=proc.communicate(timeout=.25);break
                except subprocess.TimeoutExpired:continue
        if proc.returncode:raise RuntimeError(err.decode(errors="replace")[-500:] or "Could not decode audio.")
        result=beat_analysis(np.frombuffer(raw,dtype="<f4"),sr)
        if result.get("bpm"):tempos.append(result["bpm"])
        confidence.append(result.get("confidence",0))
        marks.extend(left+round(t*1000) for t in result["beats"] if start<=left+round(t*1000)<end)
        progress(round(100*(end-source_in)/(source_out-source_in)))
    filtered=[]
    for t in sorted(set(marks)):
        if not filtered or t-filtered[-1]>=max(100,int(gap_ms)):
            filtered.append(t)
    return {"markers":filtered[::max(1,int(every))],"bpm":round(median(tempos),1) if tempos else None,
            "confidence":round(median(confidence),2) if confidence else 0}

def map_effect(name, transition=False):
    """Map a supported descriptive name to an original local filter.
    No CapCut effect IDs or engine assets are executed or copied."""
    s=" ".join(str(name).lower().replace("_"," ").replace("-"," ").split())
    if any(x in s for x in ("shake","tremor","jitter")):return "shake"
    if any(x in s for x in ("glitch","rgb split","chromatic")):return "glitch"
    if any(x in s for x in ("distortion","fisheye","fish eye","warp")):return "distortion"
    if any(x in s for x in ("flash","flicker","strobe")):return "flash"
    if transition and any(x in s for x in ("blend","dissolve","crossfade","cross fade","fade")):return "blend"
    if not transition and any(x in s for x in ("monochrome","black and white","black & white","grayscale","greyscale")):return "mono"
    return None

def _ms(value):
    return max(0,round(float(value)/1000))

def _range(seg,key):
    d=seg.get(key) or {}
    return _ms(d.get("start",0)),_ms(d.get("duration",0))

def merge_presets(*groups):
    from core import manual_fx as mfx
    result=[]
    for group in groups:
        for pr in group or []:
            if not isinstance(pr,dict):continue
            category=pr.get("category");kind=pr.get("kind")
            if category not in ("effect","transition"):continue
            if kind not in (mfx.EFFECTS if category=="effect" else mfx.TRANSITIONS):continue
            clean={"name":str(pr.get("name","Imported"))[:100],"category":category,"kind":kind}
            if clean not in result:result.append(clean)
    return result[:250]

def load_presets():
    from config import APP_DATA
    try:return merge_presets(json.loads((APP_DATA/"local_fx_presets.json").read_text(encoding="utf-8")))
    except (OSError,ValueError,TypeError):return []

def save_presets(presets):
    from config import APP_DATA
    merged=merge_presets(load_presets(),presets)
    target=APP_DATA/"local_fx_presets.json";temp=target.with_suffix(".tmp")
    temp.write_text(json.dumps(merged,ensure_ascii=False,indent=2),encoding="utf-8")
    temp.replace(target)
    return merged

def read_draft(filename, media_folder=None, presets_only=False):
    """Read a publicly accessible draft_content JSON; do not decode encrypted
    projects. Main track must be contiguous. Unsupported items are reported."""
    path=Path(filename)
    if path.stat().st_size>80*1024*1024:raise ValueError("Draft JSON exceeds 80 MB.")
    try:data=json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError,UnicodeError) as exc:raise ValueError("Select an unencrypted draft_content.json file.") from exc
    if not isinstance(data,dict) or not isinstance(data.get("materials"),dict) or not isinstance(data.get("tracks"),list):
        raise ValueError("Unsupported draft schema. Select draft_content.json.")
    materials=data["materials"]; index={}; presets=[]; warnings=[]; skipped=set()
    def warn(msg):
        if msg not in skipped:skipped.add(msg);warnings.append(msg)
    effect_groups={"effects","video_effects","transitions"}
    for group,values in materials.items():
        if not isinstance(values,list):continue
        for m in values:
            if not isinstance(m,dict):continue
            if m.get("id"):index[m["id"]]=(group,m)
            if group not in effect_groups:continue
            name=str(m.get("name") or m.get("effect_name") or m.get("resource_name") or m.get("id") or "Unnamed")[:100]
            category="transition" if group=="transitions" else "effect"
            kind=map_effect(name,category=="transition")
            if kind:
                p={"name":name,"kind":kind,"category":category}
                if p not in presets:presets.append(p)
            else:warn("Unsupported "+category+": "+name)
    result={"clips":[],"tracks":[],"media":[],"fx_presets":presets}
    if presets_only:return result,warnings
    tracks=data["tracks"]; video_tracks=[t for t in tracks if t.get("type")=="video" and t.get("segments")]
    if not video_tracks:raise ValueError("No editable video track in draft.")
    main=video_tracks[0]
    media={}
    def resolve(m):
        raw=m.get("path") or m.get("file_path") or m.get("local_path") or ""
        if not isinstance(raw,str) or not raw:return None
        name=raw.replace("\\","/").rsplit("/",1)[-1]
        pp=Path(raw)
        options=[pp] if pp.is_absolute() else [path.parent/pp]
        options.append(path.parent/name)
        if media_folder:options.append(Path(media_folder)/name)
        return next((str(p.resolve()) for p in options if p.is_file()),None)
    def get_source(seg):
        group,m=index.get(seg.get("material_id"),("",{}))
        p=resolve(m)
        if not p:raise ValueError("Missing media: "+str(m.get("path") or m.get("name") or seg.get("material_id"))[:250]+"\nChoose a folder containing the original files.")
        kind=media_kind({"path":p})
        if not kind:raise ValueError("Unsupported media file: "+p)
        si,sl=_range(seg,"source_timerange")
        a,d=_range(seg,"target_timerange")
        if not d:raise ValueError("Invalid draft segment duration.")
        speed=sl/d if sl and kind!="image" else float(seg.get("speed",1) or 1)
        if not math.isfinite(speed) or kind!="image" and not .25<=speed<=4:
            raise ValueError("Draft contains unsupported playback speed.")
        if kind=="image":speed=1
        if not sl or kind=="image":sl=round(d*speed)
        value=media.setdefault(p,dict(path=p,name=Path(p).name,type=kind,duration=max(si+sl,_ms(m.get("duration",0)))))
        value["duration"]=max(value["duration"],si+sl)
        return p,kind,si,sl,a,d,speed
    def apply_refs(c,seg,allow_transition=True):
        for ref in seg.get("extra_material_refs",[]):
            group,m=index.get(ref,("",{}))
            if group not in effect_groups:continue
            name=m.get("name") or m.get("effect_name") or m.get("resource_name") or str(ref)
            tr=group=="transitions";kind=map_effect(name,tr)
            if not kind:continue
            if tr and allow_transition:
                c["incoming_transition"]=kind
                c["transition_ms"]=max(60,min(1000,_ms(m.get("duration",250000)) or 250))
            elif not tr:c["clip_effect"]=kind
    cursor=0; main_ranges=[]
    for seg in sorted(main["segments"],key=lambda s:_range(s,"target_timerange")[0]):
        p,kind,si,sl,a,d,speed=get_source(seg)
        if abs(a-cursor)>25:raise ValueError("Main track has gaps/overlaps. Close them in the source draft before importing.")
        if kind not in ("video","image"):raise ValueError("Unexpected main track media.")
        c={"id":uuid4().hex,"path":p,"name":Path(p).name,"media_type":kind,"in":si,"out":si+sl,"speed":speed}
        try:c["audio"]={"volume":max(0,min(200,round(float(seg.get("volume",1))*100)))}
        except (ValueError,TypeError):pass
        apply_refs(c,seg)
        if not result["clips"]:c.pop("incoming_transition",None)
        if seg.get("clip") and isinstance(seg["clip"],dict):
            # Basic uniform scaling/rotation/position only; unsupported animation
            # and complex masks are not copied.
            tr=seg["clip"];scale=tr.get("scale") or {};pos=tr.get("transform") or {}
            try:
                from core.adjustments import DEFAULT_VIDEO
                v=DEFAULT_VIDEO.copy()
                v.update(scale=max(10,min(300,round(float(scale.get("x",1))*100))),
                         rotation=max(-180,min(180,round(float(tr.get("rotation",0))))),
                         opacity=max(0,min(100,round(float(tr.get("alpha",1))*100))))
                if "x" in v:v["x"]=max(-100,min(100,round(float(pos.get("x",0))*50)))
                if "y" in v:v["y"]=max(-100,min(100,round(-float(pos.get("y",0))*50)))
                c["video"]=v
            except (TypeError,ValueError):warn("Some transforms were skipped.")
        result["clips"].append(c);main_ranges.append((a,a+d,c));cursor+=d
    for track in tracks:
        if track is main:continue
        typ=track.get("type")
        for seg in track.get("segments",[]):
            a,d=_range(seg,"target_timerange")
            if not d:continue
            if typ in ("video","audio"):
                p,kind,si,sl,a,d,speed=get_source(seg)
                layer="audio" if kind=="audio" else "overlay"
                opts={"path":p,"name":Path(p).name,"media_type":kind,"source_in":si,"speed":speed,
                      "audio":{"volume":max(0,min(200,round(float(seg.get("volume",1))*100)))}}
                if layer=="overlay":opts.update(style={**DEFAULT_OVERLAY_STYLE,"scale":100})
                add_item(result,layer,a,d,**opts)
                if seg.get("extra_material_refs"):warn("Layer effects/advanced settings may be skipped.")
            elif typ in ("effect","video_effect"):
                group,mat=index.get(seg.get("material_id"),("",{}))
                name=mat.get("name") or mat.get("effect_name") or mat.get("resource_name") or "Unnamed"
                kind=map_effect(name)
                # The local effect is clip-wide. Never silently expand a
                # partial-range effect onto unrelated frames.
                if not kind:warn("Unsupported effect track: "+str(name));continue
                applied=False
                for ca,cb,c in main_ranges:
                    if media_kind(c)=="video" and ca>=a-25 and cb<=a+d+25:
                        if c.get("clip_effect","none") not in ("none",kind):
                            warn("Stacked effects reduced to one per clip.");continue
                        c["clip_effect"]=kind;applied=True
                if not applied:warn("Partial-range effect retained as preset only: "+str(name))
            elif typ=="text":
                _,m=index.get(seg.get("material_id"),("",{}));content=m.get("content") or m.get("text") or ""
                if isinstance(content,str):
                    try:
                        parsed=json.loads(content)
                        if isinstance(parsed,dict):content=parsed.get("text","")
                    except ValueError:pass
                if isinstance(content,str) and content.strip():
                    item=add_text(result,a,d);item.update(text=content,name=content)
                warn("Text imported with local default styling.")
            else:warn("Unsupported track: "+str(typ))
    result["media"]=list(media.values());ensure_tracks(result)
    canvas=data.get("canvas_config") or {}
    w,h=canvas.get("width",0),canvas.get("height",0)
    if isinstance(w,int) and isinstance(h,int) and 0<w<=8192 and 0<h<=8192:
        result.update(resolution=[w,h],aspect_ratio="Original")
    warn("Advanced keyframes, masks, proprietary effects, templates and fonts are not imported.")
    return result,warnings
