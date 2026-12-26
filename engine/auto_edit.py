"""Local, lightweight auto-edit planner for the existing editable timeline.
Audio onsets/tempo and low-resolution motion/scene samples are analyzed;
no upload, song generation, raw full-resolution frame cache or LLM required.
"""
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from fractions import Fraction
from time import monotonic
import json,math,os,shutil,subprocess,sys,signal
import numpy as np
from PIL import Image
from core.adjustments import DEFAULT_AUDIO,DEFAULT_VIDEO
from core.text import DEFAULT_TEXT_STYLE
from core.overlays import DEFAULT_OVERLAY_STYLE
from core.editing import clip_duration
from core.keyframes import add_keyframe

FPS=30
MOODS={
    "fight": {"interval":.72,"min":.35,"max":1.6,"grade":{"contrast":19,"saturation":18,"temperature":7,"sharpen":14},"title":"THE CLASH"},
    "comedy":{"interval":1.55,"min":.8,"max":2.8,"grade":{"contrast":7,"saturation":10,"brilliance":5},"title":"WAIT FOR IT"},
    "sad":   {"interval":2.7,"min":1.35,"max":4.5,"grade":{"contrast":-6,"saturation":-22,"temperature":-12,"fade":12},"title":"WHAT REMAINS"},
}
RATIOS={"9:16":(9,16),"16:9":(16,9),"1:1":(1,1),"4:5":(4,5)}

class Cancelled(Exception):pass

def uid():return uuid4().hex

def check_cancel(cancel):
    if cancel():raise Cancelled("Auto Edit cancelled.")

def capture(cmd,cancel=lambda:False,timeout=90):
    """Bounded output, cancellable subprocess, no command-shell interpolation."""
    check_cancel(cancel)
    flags=getattr(subprocess,"CREATE_NO_WINDOW",0)|getattr(subprocess,"BELOW_NORMAL_PRIORITY_CLASS",0)
    with subprocess.Popen([str(x) for x in cmd],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=flags,start_new_session=(os.name!="nt")) as proc:
        deadline=monotonic()+timeout
        while True:
            if cancel() or monotonic()>deadline:
                if os.name=="nt":
                    try:subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                    except (OSError,subprocess.SubprocessError):pass
                else:
                    try:os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                if proc.poll() is None:proc.kill()
                proc.communicate()
                check_cancel(cancel)
                raise RuntimeError("Media analysis timed out.")
            try:out,err=proc.communicate(timeout=.2);break
            except subprocess.TimeoutExpired:continue
        if proc.returncode:
            raise RuntimeError(err.decode("utf-8","replace")[-1800:].strip() or "Media process failed.")
        return out

def inspect_media(path,ffprobe,cancel,kind):
    path=str(Path(path).resolve())
    if not Path(path).is_file():raise ValueError("Missing source: "+path)
    doc=json.loads(capture([ffprobe,"-v","error","-show_streams","-show_format","-of","json",path],cancel,20))
    streams=doc.get("streams",[])
    v=next((s for s in streams if s.get("codec_type")=="video" and not s.get("disposition",{}).get("attached_pic")),None)
    a=next((s for s in streams if s.get("codec_type")=="audio"),None)
    stream=v if kind=="video" else a
    if stream is None:raise ValueError(f"No {kind} stream in {Path(path).name}.")
    duration=None
    for raw in (stream.get("duration"),doc.get("format",{}).get("duration")):
        try:
            d=float(raw)
            if math.isfinite(d) and d>0:duration=math.floor(d*1000);break
        except (TypeError,ValueError):pass
    if not duration or duration<100:raise ValueError("Media duration unavailable: "+Path(path).name)
    w,h=(int(v.get("width",0)),int(v.get("height",0))) if v else (0,0)
    rotation=next((int(x.get("rotation",0)) for x in (v or {}).get("side_data_list",[]) if "rotation" in x),0)
    if rotation%180:w,h=h,w
    return {"path":path,"duration":duration,"name":Path(path).name,"type":kind,"media_type":kind,"width":w,"height":h,"has_audio":bool(a)}

def smooth(x,n):
    if n<=1:return x
    return np.convolve(x,np.ones(n,dtype=np.float32)/n,mode="same")

def beat_analysis(samples,sr=16000):
    """Spectral flux + low-frequency transients, autocorrelation tempo,
    weighted grid phase and locally snapped beats. Confidence is heuristic."""
    x=np.asarray(samples,dtype=np.float32)
    if len(x)<sr or np.max(np.abs(x),initial=0)<1e-4:return dict(beats=[],bpm=None,confidence=0.)
    hop=160;win=1024
    # stride view (not a copy of the entire song); 60s at 100 hops/s.
    if len(x)<win:return dict(beats=[],bpm=None,confidence=0.)
    frames=np.lib.stride_tricks.sliding_window_view(x,win)[::hop]
    mag=np.abs(np.fft.rfft(frames*np.hanning(win),axis=1)).astype(np.float32)
    logs=np.log1p(mag*4)
    delta=np.maximum(0,np.diff(logs,axis=0,prepend=logs[:1]))
    flux=delta.mean(axis=1)+1.4*delta[:,2:15].mean(axis=1)
    e=np.log1p(80*np.sqrt((frames*frames).mean(axis=1)))
    flux+=np.maximum(0,np.diff(e,prepend=e[:1]))*1.5
    flux=np.maximum(0,flux-smooth(flux,21))
    maxv=float(np.percentile(flux,97))
    if maxv<1e-5:return dict(beats=[],bpm=None,confidence=0.)
    flux=np.minimum(flux/maxv,3.)
    # Peak-picking excludes tremolo/noisy adjacent frames.
    peaks=[]
    for n in range(2,len(flux)-2):
        if flux[n]>=.35 and flux[n]>=max(flux[n-2:n+3]):
            if peaks and n-peaks[-1]<13:
                if flux[n]>flux[peaks[-1]]:peaks[-1]=n
            else:peaks.append(n)
    if len(peaks)<3:return dict(beats=[],bpm=None,confidence=0.)
    z=flux-flux.mean()
    ac=np.correlate(z,z,"full")[len(z)-1:];ac=ac/max(1e-9,float(ac[0]))
    lo,hi=30,min(110,len(ac)-2)
    if hi<=lo:return dict(beats=[],bpm=None,confidence=0.)
    # Prefer plausible downbeat periods but allow the slower/faster meter.
    lags=np.arange(lo,hi+1)
    scores=ac[lags]+.04*np.exp(-((lags-50)/27)**2)
    lag=int(lags[int(np.argmax(scores))])
    confidence=float(max(0,min(1,ac[lag])))
    # Estimate phase modulo period using peak energy. The window's center
    # gives the onset time, not its beginning.
    phases=np.arange(lag)
    phase=np.zeros(lag)
    for p in peaks:
        dist=np.minimum(abs(phases-p%lag),lag-abs(phases-p%lag))
        phase+=float(flux[p])*np.exp(-(dist/3.5)**2)
    offset=int(np.argmax(phase))
    duration=len(x)/sr
    if confidence<.065:
        # Irregular audio: actual onset peaks are more useful than fake BPM.
        return dict(beats=[round((p*hop+win/2)/sr,4) for p in peaks],bpm=None,confidence=confidence)
    beat=[]
    for n in range(offset,len(flux),lag):
        candidates=[p for p in peaks if abs(p-n)<=min(9,lag*.25)]
        p=max(candidates,key=lambda v:float(flux[v])-.06*abs(v-n)) if candidates else n
        t=(p*hop+win/2)/sr
        if t<duration and (not beat or t-beat[-1]>.15):beat.append(round(t,4))
    return dict(beats=beat,bpm=round(6000/lag,1),confidence=confidence)

def analyze_song(info,start,limit,ffmpeg,cancel):
    pcm=capture([ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-threads","1","-ss",start/1000,
                 "-t",limit/1000,"-i",info["path"],"-map","0:a:0","-vn","-sn","-dn",
                 "-ac","1","-ar","16000","-f","f32le","pipe:1"],cancel,120)
    return beat_analysis(np.frombuffer(pcm,dtype="<f4"))

def cut_boundaries(duration_ms,beats,mood,with_title=False,density="mood"):
    """Choose frame-quantized musical cuts, favoring the preset's pacing."""
    cfg=MOODS[mood];total=max(3,int(duration_ms*FPS//1000));ends=[0]
    frames=sorted(set(round(t*FPS) for t in beats if 0<t*FPS<total))
    if density in ("every","two") and frames:
        # Honor detected musical beats (not fabricated evenly spaced cuts).
        # Keep at least a few frames per shot and room for the opening title.
        stride=1 if density=="every" else 2
        chosen=[0]
        first_index=next((i for i,f in enumerate(frames) if f>=round((.9 if with_title else .22)*FPS)),len(frames))
        for f in frames[first_index::stride]:
            if f-chosen[-1]>=round(.22*FPS) and total-f>=round(.22*FPS):
                chosen.append(f)
        # A 60-second rapid montage on 4 GB RAM should not open hundreds
        # of timeline cuts. Keep this cap explicit in the output warning.
        if len(chosen)>121:
            ids=np.linspace(0,len(chosen)-1,121).round().astype(int)
            chosen=[chosen[j] for j in ids]
        return [round(f*1000/FPS) for f in chosen+[total]]
    target=cfg["interval"]*FPS;minimum=round(cfg["min"]*FPS);maximum=round(cfg["max"]*FPS)
    while total-ends[-1]>maximum:
        prev=ends[-1]
        # Leave time to read an opening title, while staying on a beat.
        desired=max(target,1.35*FPS) if with_title and len(ends)==1 else target
        if mood=="fight" and len(ends)%5==0:desired*=1.65
        lo=prev+(max(minimum,round(.9*FPS)) if with_title and len(ends)==1 else minimum)
        hi=min(total-minimum,prev+max(maximum,round(desired)))
        choices=[f for f in frames if lo<=f<=hi]
        if choices:
            nxt=min(choices,key=lambda f:abs(f-prev-desired))
        else:
            nxt=max(prev+1,min(total-minimum,prev+round(desired)))
        if nxt<=prev:break
        ends.append(nxt)
    # A short single remaining shot is valid. If the last two beats offer
    # good spacing, insert one last musical cut.
    remain=total-ends[-1]
    if remain>target*1.65:
        options=[f for f in frames if ends[-1]+minimum<=f<=total-minimum]
        if options:ends.append(min(options,key=lambda f:abs(f-ends[-1]-target)))
    ends.append(total)
    return [round(f*1000/FPS) for f in ends]

@dataclass
class VisualSample:
    times:np.ndarray
    motion:np.ndarray
    detail:np.ndarray
    light:np.ndarray
    cuts:list

def visual_samples(info,ffmpeg,cancel):
    """Decode only a few seconds at a time for long episodes.
    Small grayscale frames, 4 samples/s, cap analysis to ~72 seconds/file.
    """
    dur=info["duration"]
    windows=[(0,dur)] if dur<=75000 else [(int(t),min(6000,dur-int(t))) for t in np.linspace(0,dur-6000,12)]
    times=[];motion=[];detail=[];light=[];cuts=[]
    for start,length in windows:
        raw=capture([ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-threads","1","-ss",start/1000,
                  "-t",length/1000,"-i",info["path"],"-map","0:v:0","-an","-sn","-dn",
                  "-filter_threads","1","-vf","fps=4,scale=96:54:flags=fast_bilinear,format=gray",
                  "-threads","1","-f","rawvideo","pipe:1"],cancel,max(60,length/1000*3+20))
        n=len(raw)//(96*54)
        if not n:continue
        a=np.frombuffer(raw[:n*96*54],np.uint8).reshape(n,54,96).astype(np.float32)
        m=np.zeros(n,np.float32)
        if n>1:
            m[1:]=np.abs(np.diff(a,axis=0)).mean(axis=(1,2));m[0]=m[1]
        d=np.abs(np.diff(a,axis=2)).mean(axis=(1,2))
        l=a.mean(axis=(1,2))
        threshold=max(27,float(np.median(m)+3.5*np.median(abs(m-np.median(m)))))
        cuts.extend(start+j*250 for j in range(1,n) if m[j]>threshold)
        times.extend(start+np.arange(n)*250);motion.extend(m);detail.extend(d);light.extend(l)
    return VisualSample(np.array(times),np.array(motion),np.array(detail),np.array(light),cuts)

def visual_score(sample,start,length,mood):
    choose=(sample.times>=start)&(sample.times<start+length)
    if not np.any(choose):return -.25
    m=float(np.mean(sample.motion[choose]));d=float(np.mean(sample.detail[choose]));l=float(np.mean(sample.light[choose]))
    visible=min(1.,l/28,(255-l)/28)
    internal=sum(start+120<c<start+length-120 for c in sample.cuts)
    if mood=="fight":score=min(m,36)/20+.045*d
    elif mood=="comedy":score=1.0-abs(m-13)/27+.04*d
    else:score=1.15-min(m,40)/38+.025*d
    return score*visible-.46*internal-(1-visible)*1.1

def pick_shots(infos,samples,bounds,mood,keep_order=True,intensity="pro"):
    """Use unused source ranges. Prefer high-scoring windows; never loop
    media to fill time. Fall back to sequential allocation if fragmented."""
    lengths=[b-a for a,b in zip(bounds,bounds[1:])]
    free=[[(0,p["duration"])] for p in infos]
    out=[];last=(0,0)
    total=sum(lengths)
    for j,length in enumerate(lengths):
        remaining=sum(lengths[j+1:])
        rate=1.0
        if intensity=="pro" and mood=="fight" and j>0:
            rate=.82 if j%6==0 else 1.12 if j%4==0 else 1.
        if intensity=="pro" and mood=="sad" and j%4==2:rate=.88
        src_len=max(1,round(length*rate))
        best=None
        for wanted in dict.fromkeys((src_len,length)):
            for i,intervals in enumerate(free):
                if keep_order and i<last[0]:continue
                for a,b in intervals:
                    if keep_order and i==last[0]:a=max(a,last[1])
                    if b-a<wanted:continue
                    max_start=b-wanted
                    candidates={a,max_start}
                    s=samples[i]
                    for v in s.times[::2]:
                        if a<=v<=max_start:candidates.add(int(v))
                    # Source boundary samples & time-order constraint.
                    for start in sorted(candidates):
                        if keep_order:
                            avail=infos[i]["duration"]-(start+wanted)+sum(p["duration"] for p in infos[i+1:])
                            if avail<remaining:continue
                        else:
                            if sum(y-x for ranges in free for x,y in ranges)-wanted<remaining:continue
                        score=visual_score(s,start,wanted,mood)
                        # Chronological mode favors nearby material, not jumping
                        # to the end merely for a small motion advantage.
                        if keep_order:score-=.000035*max(0,start-(last[1] if i==last[0] else 0))+.18*max(0,i-last[0])
                        elif out and i==out[-1]["source"] and abs(start-out[-1]["out"])<350:score-=.12
                        if best is None or score>best[0]:best=(score,i,start,wanted)
            if best is not None:break
        if best is None:return sequential_shots(infos,bounds),True
        _,i,start,wanted=best;end=start+wanted
        updated=[]
        for a,b in free[i]:
            if end<=a or start>=b:updated.append((a,b))
            else:
                if a<start:updated.append((a,start))
                if end<b:updated.append((end,b))
        free[i]=updated
        out.append(dict(source=i,**{"in":start,"out":end},duration=length,speed=wanted/length))
        last=(i,end)
    return out,False

def sequential_shots(infos,bounds):
    result=[];i=0;pos=0
    for a,b in zip(bounds,bounds[1:]):
        remain=b-a
        while remain>0:
            if i>=len(infos):raise ValueError("Not enough source footage.")
            n=min(remain,infos[i]["duration"]-pos)
            if n>0:result.append(dict(source=i,**{"in":pos,"out":pos+n},duration=n,speed=1.))
            pos+=n;remain-=n
            if pos>=infos[i]["duration"]:i+=1;pos=0
    return result

def canvas_size(ratio,short=720):
    a,b=RATIOS[ratio];scale=short/min(a,b)
    return max(2,round(a*scale/2)*2),max(2,round(b*scale/2)*2)

def crop_factor(info,ratio,fill):
    if not fill:return 100.
    w,h=info["width"],info["height"];a,b=RATIOS[ratio]
    if not w or not h:return 100.
    return min(480.,100*max((w/h)/(a/b),(a/b)/(w/h)))

def effects(clip,info,length,j,mood,ratio,fill,intensity):
    base=crop_factor(info,ratio,fill);v={**DEFAULT_VIDEO,"scale":round(base,3)}
    grade=dict(MOODS[mood]["grade"])
    if intensity=="clean":grade={k:round(x*.65) for k,x in grade.items()}
    if intensity=="pro":
        if mood=="fight":
            v["scale"]=min(500,base*(1.035 if j%3 else 1.07))
            if j%4==1 and length>=400:
                # quick impact zoom and a short, restrained screen shake
                for t,x,y in [(0,1.2,-.7),(65,-.9,.5),(130,.55,-.3),(200,0,0)]:
                    add_keyframe(clip,"video","x",min(length-1,t),x)
                    add_keyframe(clip,"video","y",min(length-1,t),y)
                add_keyframe(clip,"video","scale",0,min(500,v["scale"]*1.10))
                add_keyframe(clip,"video","scale",min(220,length-1),v["scale"])
            elif j%4==3:v["scale"]=min(500,base*1.12)
        elif mood=="comedy" and j%3==1:
            v["scale"]=min(500,base*1.17)
            if length>=500:
                add_keyframe(clip,"video","scale",0,base)
                add_keyframe(clip,"video","scale",min(250,length-1),v["scale"])
        elif mood=="sad" and length>800:
            v["scale"]=min(500,base*1.025)
            if j%2:
                add_keyframe(clip,"video","scale",0,base)
                add_keyframe(clip,"video","scale",length-1,min(500,base*1.085))
    clip["video"]=v;clip["adjustments"]=grade

def new_track(kind,name,items):
    tid=uid()
    for item in items:item["track"]=tid;item["type"]=kind
    return dict(id=tid,type=kind,name=name,items=items)

def image_item(path,start,length,opacity=100):
    return dict(id=uid(),path=str(path),name=Path(path).name,media_type="image",start=start,duration=length,
                muted=True,source_in=0,style={**DEFAULT_OVERLAY_STYLE,"scale":100,"opacity":opacity})

def text_item(text,start,length,mood,ratio,behind=False):
    size=canvas_size(ratio,360)[0]
    font_size=max(23,min(84,round(size*1.45/max(5,len(text)))))
    return dict(id=uid(),name=text,text=text,start=start,duration=length,
                style={**DEFAULT_TEXT_STYLE,"font":"Arial","bold":True,"size":font_size,"stroke_width":1,
                       "color":"#FFFFFF","y":-12 if behind else 14,
                       "animation_in":"None" if behind else ("Fade In" if mood=="sad" else "Zoom In"),
                       "animation_out":"None" if behind else "Fade Out","animation_duration":min(220,length//3)})

def matte_python():
    root=Path(__file__).resolve().parents[1]
    exe=root/".bg-venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    return str(exe) if exe.is_file() else sys.executable

def make_reveal(spec,folder,ffmpeg,ffprobe,cancel,progress):
    job={**spec,"folder":str(folder),"ffmpeg":ffmpeg,"ffprobe":ffprobe}
    jf=Path(folder)/"reveal_job.json";jf.write_text(json.dumps(job,ensure_ascii=False),encoding="utf8")
    worker=Path(__file__).resolve().parent/"auto_edit_matte_worker.py"
    progress("Preparing AI character cutout (first run may download a model)…",80)
    output=capture([matte_python(),str(worker),str(jf)],cancel,900)
    result=Path(folder)/"reveal_result.json"
    if not result.is_file():raise RuntimeError("AI reveal did not produce its expected output.")
    return json.loads(result.read_text(encoding="utf8"))

def generate(options,folder,progress=lambda *args:None,cancel=lambda:False,reveal_fn=make_reveal):
    """Build project payload and assets in a temporary directory. No actual
    project is saved until the dialog commits a successful result."""
    ffmpeg,ffprobe=shutil.which("ffmpeg"),shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:raise RuntimeError("FFmpeg and FFprobe must be installed in PATH.")
    mood=options.get("mood","fight");ratio=options.get("ratio","9:16");intensity=options.get("intensity","pro")
    if mood not in MOODS or ratio not in RATIOS or intensity not in ("clean","pro"):raise ValueError("Invalid Auto Edit settings.")
    paths=list(dict.fromkeys(options.get("clips",[])))
    if not 1<=len(paths)<=24:raise ValueError("Select 1–24 video files.")
    folder=Path(folder).resolve();folder.mkdir(parents=True,exist_ok=True)
    infos=[];samples=[];warnings=[]
    progress("Reading source videos…",3)
    for path in paths:infos.append(inspect_media(path,ffprobe,cancel,"video"))
    duration=min(60000,max(3000,int(options.get("duration",25000))),sum(p["duration"] for p in infos))
    song=None;offset=max(0,int(options.get("song_start",0)));beats=dict(beats=[],bpm=None,confidence=0.)
    if options.get("song"):
        song=inspect_media(options["song"],ffprobe,cancel,"audio")
        if offset>=song["duration"]-300:raise ValueError("Song start is beyond the usable audio.")
        duration=min(duration,song["duration"]-offset)
        progress("Analyzing music beats and tempo…",10)
        beats=analyze_song(song,offset,duration,ffmpeg,cancel)
        if not beats["beats"]:warnings.append("No reliable beats detected; using mood-based cut timing.")
        elif beats["bpm"] is None:warnings.append("Irregular rhythm: using detected onsets rather than a fixed BPM.")
    if duration<1000:raise ValueError("At least one second of usable media is required.")
    for i,info in enumerate(infos):
        check_cancel(cancel)
        progress(f"Finding motion and scene changes • {i+1}/{len(infos)}",18+int(42*i/len(infos)))
        samples.append(visual_samples(info,ffmpeg,cancel))
    title=str(options.get("title","")).strip()[:160]
    title_mode=options.get("title_mode","kinetic")
    if title_mode not in ("none","kinetic","freeze","motion"):raise ValueError("Invalid title mode.")
    words=[t.strip()[:60] for t in title.split("|") if t.strip()] if title_mode!="none" else []
    if title_mode in ("freeze","motion") and not words:words=[MOODS[mood]["title"]]
    if title_mode in ("freeze","motion") and options.get("backdrop")=="image" and not Path(options.get("bg_image") or "").is_file():
        raise ValueError("Choose an image for the replacement background.")
    density=options.get("beat_density","mood")
    bounds=cut_boundaries(duration,beats["beats"],mood,bool(words),density)
    if density in ("every","two") and len(beats["beats"])>120 and len(bounds)>=121:
        warnings.append("Very dense beat sequence: limited timeline to about 120 cuts for low-memory editing.")
    progress("Selecting highlights and building timeline…",66)
    shots,fallback=pick_shots(infos,samples,bounds,mood,bool(options.get("keep_order",True)),intensity)
    if fallback:warnings.append("Some source ranges were too short for highlight ranking; used sequential cuts without repeating footage.")
    total=sum(s["duration"] for s in shots)
    fill=bool(options.get("fill",True))
    source_volume=max(0,min(200,int(options.get("source_volume",15 if song else 100))))
    clips=[];media=[{k:v for k,v in p.items() if k!="has_audio"} for p in infos]
    if song and song["path"] not in {p["path"] for p in infos}:media.append({k:v for k,v in song.items() if k!="has_audio"})
    texts=[];foreground=[];accents=[];extra_audio=[];start=0
    actual_reveal="none";title_index=None;reveal=None
    # Pick an opening, readable shot; the AI is run only on that interval.
    if title_mode in ("freeze","motion") and words:
        indices=[i for i,s in enumerate(shots) if s["duration"]>=550]
        if indices:
            title_index=max(indices[:min(4,len(indices))],key=lambda i:shots[i]["duration"])
            shot=shots[title_index];info=infos[shot["source"]]
            spec=dict(mode=title_mode,source=info["path"],source_in=shot["in"],source_out=shot["out"],
                      duration=shot["duration"],speed=shot["speed"],ratio=ratio,fill=fill,title=words[0],
                      mood=mood,model=options.get("model","u2netp"),backdrop=options.get("backdrop","original"),bg_image=options.get("bg_image",""))
            try:
                reveal=reveal_fn(spec,folder,ffmpeg,ffprobe,cancel,progress)
                actual_reveal=title_mode
            except Cancelled:raise
            except Exception as exc:
                warnings.append("AI reveal unavailable; used editable normal title instead. "+str(exc)[-300:])
                title_index=None
        else:warnings.append("No shot was long enough for an AI title. Used normal title.")
    for j,shot in enumerate(shots):
        check_cancel(cancel)
        info=infos[shot["source"]];length=shot["duration"]
        c=dict(id=uid(),path=info["path"],name=info["name"],media_type="video",
               **{"in":shot["in"],"out":shot["out"]},speed=shot["speed"],
               audio={**DEFAULT_AUDIO,"volume":source_volume},audio_track=0)
        effects(c,info,length,j,mood,ratio,fill,intensity)
        if j==title_index and reveal:
            file=reveal["base"]
            # Generated assets are project-local and intentionally silent.
            kind="image" if actual_reveal=="freeze" else "video"
            c=dict(id=uid(),path=file,name="AI title • "+words[0],media_type=kind,
                   **{"in":0,"out":length},speed=1.,muted=True,audio=DEFAULT_AUDIO.copy(),
                   video=DEFAULT_VIDEO.copy(),adjustments={})
            media.append(dict(path=file,name=c["name"],type=kind,media_type=kind,duration=length))
            if actual_reveal=="freeze":
                fg=reveal["foreground"];foreground.append(image_item(fg,start,length))
                media.append(dict(path=fg,name="AI character cutout",type="image",media_type="image",duration=length))
                texts.append(text_item(words[0],start,length,mood,ratio,behind=True))
            elif source_volume and info["has_audio"]:
                extra_audio.append(dict(id=uid(),path=info["path"],name="Reveal original audio",media_type="audio",
                                        source_in=shot["in"],start=start,duration=length,speed=shot["speed"],
                                        audio={**DEFAULT_AUDIO,"volume":source_volume},audio_track=0))
        clips.append(c)
        start+=clip_duration(c)
    # User-entered title phrases are timed to successive edit beats; no
    # fabricated lyrics or speech transcript. The first AI title is already done.
    starts=np.cumsum([0]+[clip_duration(c) for c in clips]).tolist()
    title_words=words[1:] if actual_reveal!="none" else words
    if title_words:
        available=[i for i in range(len(clips)) if i!=title_index and clip_duration(clips[i])>=300]
        shown=title_words[:len(available)]
        for k,word in enumerate(shown):
            i=available[min(len(available)-1,round(k*(len(available)-1)/max(1,len(shown)-1)))] if len(shown)>1 else available[0]
            texts.append(text_item(word,starts[i],min(clip_duration(clips[i]),1800),mood,ratio))
    if intensity=="pro" and mood=="fight" and options.get("flash",False):
        w,h=canvas_size(ratio,64);flash=folder/"accent.png";Image.new("RGBA",(w,h),(255,255,255,255)).save(flash)
        last=-2500
        for i,t in enumerate(starts[1:-1],1):
            if len(accents)>=3:break
            if t-last>=2500 and i!=title_index and i%4==0:
                accents.append(image_item(flash,t,67,opacity=22));last=t
        if accents:media.append(dict(path=str(flash),name="Impact light",type="image",media_type="image",duration=67))
    tracks=[]
    if accents:tracks.append(new_track("overlay","Impact light",accents))
    if foreground:tracks.append(new_track("overlay","AI foreground",foreground))
    if texts:tracks.append(new_track("text","Auto titles",sorted(texts,key=lambda t:t["start"])))
    tracks.append(dict(id="video",type="video",name="VIDEO"))
    if song:
        music=dict(id=uid(),path=song["path"],name=song["name"],media_type="audio",start=0,source_in=offset,
                   duration=start,audio={**DEFAULT_AUDIO,"volume":max(0,min(200,int(options.get("song_volume",100)))),"fade_out":.15},audio_track=0)
        tracks.append(new_track("audio","Music • beat sync",[music]))
    if extra_audio:tracks.append(new_track("audio","Reveal audio",extra_audio))
    if not song and not extra_audio:tracks.append(new_track("audio","Audio",[]))
    # Final beat/cut data remains visible to later editing tools; original
    # clips and songs remain untouched.
    progress("Auto Edit ready",100)
    return dict(aspect_ratio=ratio,resolution=list(canvas_size(ratio,1080)),fps=FPS,preview_quality="Medium",
                duration=start/1000,playhead=0,media=media,clips=clips,tracks=tracks,
                render_cache_profile={"resolution":1080,"fps":FPS,"optical":False,"hq_scale":False},
                render_cache_auto=False,auto_edit={"mood":mood,"bpm":beats["bpm"],"beat_confidence":beats["confidence"],
                    "beats_ms":[round(t*1000) for t in beats["beats"]],"cuts_ms":starts,"title_reveal":actual_reveal,
                    "warnings":warnings,"song_start_ms":offset,"beat_density":density})
