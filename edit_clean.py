"""Badass Direct Auto Edit V2.2 — local beat-synced Shorts, based on edit_clean.py.
Requires FFmpeg/FFprobe, numpy and Pillow. Behind-subject titles additionally need rembg[cpu].
Only processes local user-selected media. No online music retrieval or generation.
"""
from __future__ import annotations
import argparse, json, math, os, signal, shutil, subprocess, sys, tempfile, threading
from pathlib import Path
from dataclasses import dataclass
from time import monotonic
os.environ.setdefault("OMP_NUM_THREADS","2")
os.environ.setdefault("OPENBLAS_NUM_THREADS","2")
os.environ.setdefault("MKL_NUM_THREADS","2")
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps

class Cancelled(Exception):pass

STOP=threading.Event()
_CHILDREN=set()
_CHILD_LOCK=threading.Lock()

def spawn_child(cmd,**kwargs):
    # Only media subprocesses spawned by this job are tracked. Each has its
    # own process group on Unix, so cancelling won't touch other jobs.
    with _CHILD_LOCK:
        if STOP.is_set():raise Cancelled("Auto Edit cancelled.")
        kwargs.setdefault("start_new_session",os.name!="nt")
        proc=subprocess.Popen([str(x) for x in cmd],**kwargs)
        _CHILDREN.add(proc)
        return proc

def kill_child(proc):
    if proc is None:return
    try:
        if proc.poll() is None:
            if os.name=="nt":proc.kill()
            else:os.killpg(proc.pid,signal.SIGKILL)
    except (OSError,subprocess.SubprocessError):pass

def forget_child(proc):
    with _CHILD_LOCK:_CHILDREN.discard(proc)

def cancel_children():
    with _CHILD_LOCK:children=list(_CHILDREN)
    for p in children:kill_child(p)

def watch_cancel(cancel_path,done):
    # Main worker may be inside a blocking read/write, native AI inference
    # or model download and cannot reach its usual cancellation checks.
    while not done.wait(.06):
        if STOP.is_set() or (cancel_path and cancel_path.is_file()):
            STOP.set();cancel_children()
            # Give normal exception unwinding a short opportunity to clean
            # up. The GUI owns the job directory and removes leftovers.
            if not done.wait(1.2):
                cancel_children()
                # No Python shutdown / native-library finalizer wait.
                os._exit(130)
            return

def check_cancel(cancel):
    if cancel():raise Cancelled("Auto Edit cancelled.")

def capture(cmd,cancel=lambda:False,timeout=90):
    """Bounded output and cancellable media subprocess."""
    check_cancel(cancel)
    flags=getattr(subprocess,"CREATE_NO_WINDOW",0)|getattr(subprocess,"BELOW_NORMAL_PRIORITY_CLASS",0)
    proc=spawn_child(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=flags)
    try:
        deadline=monotonic()+timeout
        while True:
            if cancel() or STOP.is_set() or monotonic()>deadline:
                kill_child(proc)
                try:proc.communicate(timeout=1)
                except subprocess.TimeoutExpired:pass
                check_cancel(cancel)
                if STOP.is_set():raise Cancelled("Auto Edit cancelled.")
                raise RuntimeError("Media analysis timed out.")
            try:out,err=proc.communicate(timeout=.15);break
            except subprocess.TimeoutExpired:continue
        check_cancel(cancel)
        if STOP.is_set():raise Cancelled("Auto Edit cancelled.")
        if proc.returncode:
            raise RuntimeError(err.decode("utf-8","replace")[-1800:].strip() or "Media process failed.")
        return out
    finally:stop_proc(proc)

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
    base=info.get("offset",0)
    windows=[(0,dur)] if dur<=75000 else [(int(t),min(6000,dur-int(t))) for t in np.linspace(0,dur-6000,12)]
    times=[];motion=[];detail=[];light=[];cuts=[]
    for start,length in windows:
        start+=base
        raw=capture([ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-threads","1","-ss",start/1000,
                  "-t",length/1000,"-i",info["path"],"-map","0:V:0","-an","-sn","-dn",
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


# Small independent renderer, no editor imports or edit_short.py dependency.
RATIOS = {'9:16': (9,16), '16:9': (16,9), '1:1': (1,1), '4:5': (4,5)}
MOODS = {'fight': (.38, .82, 1.65), 'comedy': (.75, 1.55, 2.8), 'sad': (1.2, 2.4, 4.0)}
GRADES = {'fight': 'eq=contrast=1.10:saturation=1.13:brightness=-0.018',
          'comedy': 'eq=contrast=1.04:saturation=1.08',
          'sad': 'eq=contrast=0.98:saturation=0.78:brightness=-0.018'}
RESAMPLE = Image.Resampling if hasattr(Image, 'Resampling') else Image

def report(message, pct=0, **extras):
    print('EDIT '+json.dumps({'message':str(message), 'progress':max(0,min(100,int(pct))),**extras}, ensure_ascii=True), flush=True)

def tc(value):
    if isinstance(value,(float,int)):
        if not math.isfinite(value) or value<0: raise ValueError('Invalid time.')
        return float(value)
    args=str(value).strip().split(':')
    try:
        if len(args)>3: raise ValueError()
        n=sum(float(v)*60**i for i,v in enumerate(args[::-1]))
        if n<0 or not math.isfinite(n) or any(float(v)<0 for v in args): raise ValueError()
        return n
    except ValueError: raise ValueError('Invalid time. Enter seconds or HH:MM:SS.mmm: '+str(value))

def fixed_frames(seconds, fps): return max(1, math.floor(seconds*fps+1e-6))

def decode_audio(path, start, length, ffmpeg, cancel):
    raw=capture([ffmpeg,'-v','error','-nostdin','-threads','1','-ss',start,'-t',length,'-i',path,'-map','0:a:0','-vn','-sn','-dn','-ac','1','-ar','16000','-f','f32le','pipe:1'],cancel,120)
    return np.frombuffer(raw,dtype='<f4')

def auto_song_start(samples, duration, max_start):
    # Locate a loud, sustained passage with an energy increase. A heuristic,
    # not semantic music/drop recognition. Examine only first 90 seconds.
    sr=16000; hop=4000; n=len(samples)//hop
    if n<5: return 0.0
    rms=np.sqrt(np.mean(samples[:n*hop].reshape(-1,hop)**2,axis=1))
    usable=min(n-2, max(0,int(max_start*4)), max(0,n-int(duration*4)))
    if usable<4: return 0.0
    scores=[]
    for j in range(usable+1):
        post=np.mean(rms[j:min(n,j+12)]); pre=np.mean(rms[max(0,j-8):j]) if j else post
        sustained=np.mean(rms[j:min(n,j+max(4,int(duration*4)))])
        scores.append(float(.65*sustained+.35*post+.45*max(0,post-pre)))
    best=int(np.argmax(scores))
    # If an initial section is equally good, avoid unnecessarily skipping it.
    if best==0 or scores[best]<scores[0]*1.15: return 0.0
    return best/4

def boundaries(total, fps, beats, mood, density, cuts=None):
    if total<2: return [0,total]
    fs=sorted({int(round(t*fps)) for t in beats if .18<t<total/fps-.18})
    minimum,target,maximum=MOODS[mood]
    minf=max(3,round(minimum*fps)); ends=[0]
    if cuts is not None:
        # Legacy argument: desired number of cuts/shots. Snap near evenly
        # spaced target positions, without producing zero-length clips.
        count=min(max(1,cuts),max(1,total//max(3,round(.25*fps))))
        for k in range(1,count):
            desired=round(k*total/count); lo=ends[-1]+3; hi=total-3*(count-k)
            nearby=[f for f in fs if lo<=f<=hi and abs(f-desired)<=.35*fps]
            ends.append(min(nearby,key=lambda f:abs(f-desired)) if nearby else max(lo,min(hi,desired)))
    elif fs and density in ('every','two'):
        # Start with at least a brief readable hook. Subsequent cuts follow
        # actual observed beat grid, not a fixed two-second interval.
        first=next((i for i,f in enumerate(fs) if f>=round(.65*fps)),len(fs))
        for f in fs[first::(1 if density=='every' else 2)]:
            if f-ends[-1]>=max(3,round(.19*fps)) and total-f>=max(3,round(.19*fps)): ends.append(f)
    else:
        while total-ends[-1]>maximum*fps:
            prev=ends[-1]; goal=max(target,.95) if len(ends)==1 else target*(1.5 if mood=='fight' and len(ends)%5==0 else 1)
            lo=prev+minf; hi=min(total-minf,prev+round(maximum*fps))
            if hi<lo: break
            choices=[f for f in fs if lo<=f<=hi]
            ends.append(min(choices,key=lambda f:abs(f-prev-goal*fps)) if choices else max(lo,min(hi,prev+round(goal*fps))))
        if total-ends[-1]>target*fps*1.65:
            options=[f for f in fs if ends[-1]+minf<=f<=total-minf]
            if options: ends.append(min(options,key=lambda f:abs(f-ends[-1]-target*fps)))
    return ends+[total]

def choose_shots(sample, start, end, edges, fps, mood, hook='start', order='chronological', speed_effect=True):
    """Selected-range, non-overlapping source intervals. Reserve enough
    remaining footage for every later shot; avoid reusing frames."""
    lengths=[(b-a)/fps for a,b in zip(edges,edges[1:])]
    free=[(start,end)]; result=[]; cursor=start
    for j,length in enumerate(lengths):
        remaining=sum(lengths[j+1:]); chosen=None
        rate=1.
        if speed_effect and mood=='fight' and j>0:
            rate=.72 if j%4==1 else 1.08 if j%4==3 else 1.
        elif speed_effect and mood=='sad' and j%3==1: rate=.85
        for need in dict.fromkeys((length*rate,length)):
            available=sum(b-a for a,b in free)
            if available-need<remaining-1e-6: continue
            choices=[]
            for a,b in free:
                a=max(a,cursor) if order=='chronological' else a
                last=b-need
                # If chronological, reserve the subsequent source time.
                if order=='chronological': last=min(last,end-remaining-need)
                if last<a-1e-6: continue
                if j==0 and hook=='start':
                    if not (a-1e-6<=start<=last+1e-6): continue
                    candidates=[start]
                else:
                    candidates=sorted(set([a,max(a,last)]+[float(v)/1000 for v in sample.times if a<=v/1000<=last]))
                for t in candidates:
                    score=visual_score(sample,t*1000,need*1000,mood)
                    if order=='chronological': score-=.012*max(0,t-cursor)
                    elif result and abs(t-result[-1]['end'])<.18: score-=.1
                    choices.append((score,t))
            if choices:
                _,t=max(choices,key=lambda v:(v[0],-v[1])); chosen=(t,t+need); break
        if chosen is None:
            # Fragmented montage: safe sequential fallback, exact range.
            pos=start; result=[]
            for k,l in enumerate(lengths):
                result.append({'start':pos,'end':pos+l,'speed':1.,'frames':edges[k+1]-edges[k],'output_start':edges[k]/fps,'zoom':1.})
                pos+=l
            return result,True
        t,u=chosen; u=min(end,u)
        result.append({'start':t,'end':u,'speed':(u-t)/length,'frames':edges[j+1]-edges[j], 'output_start':edges[j]/fps,
                       'zoom':1.08 if speed_effect and mood=='fight' and j%4==3 else 1.})
        updated=[]
        for a,b in free:
            if t>=b or u<=a: updated.append((a,b))
            else:
                if t>a+1e-6: updated.append((a,t))
                if u<b-1e-6: updated.append((u,b))
        free=updated; cursor=u
        # In chronological mode skipped earlier intervals are unavailable.
        if order=='chronological': free=[(max(a,cursor),b) for a,b in free if b>cursor+1e-6]
    return result,False

def assign_words(shots, text, mode):
    if mode=='none' or not text.strip(): return
    words=[x.strip() for x in text.split('|')] if '|' in text else text.split()
    words=[w[:80].upper() for w in words if w.strip()]
    if not words: return
    # Spread readable title shots across the edit. Every phrase gets a shot
    # when possible, otherwise join neighboring phrases rather than discard.
    count=min(len(words),len(shots)); groups=np.array_split(np.array(words,dtype=object),count)
    pool=list(range(1,len(shots))) if len(shots)>count else list(range(len(shots)))
    indices=np.linspace(0,len(pool)-1,count).round().astype(int)
    for i,g in zip(indices,groups): shots[pool[i]]['text']=' '.join(g.tolist())

def plan_edit(a, ffmpeg, ffprobe, cancel, progress):
    info=inspect_media(a.clip,ffprobe,cancel,'video')
    start=tc(a.start); end=min(info['duration']/1000,tc(a.end)) if a.end is not None else info['duration']/1000
    if end-start<.5: raise ValueError('Choose at least 0.5 seconds inside the source video.')
    desired=min(float(a.duration if a.duration is not None else 2*(a.cuts or 10)),end-start,60.)
    if desired<=0 or not math.isfinite(desired): raise ValueError('Duration must be positive.')
    notices=[]; song=None; at=0.; beats=[]; bpm=None; confidence=0.
    if a.song:
        song=inspect_media(a.song,ffprobe,cancel,'audio'); sd=song['duration']/1000
        if str(a.song_start).lower()=='auto':
            progress('Finding energetic music section…',3)
            sample=decode_audio(song['path'],0,min(90.,sd),ffmpeg,cancel)
            at=auto_song_start(sample,desired,max(0,sd-desired))
        else: at=tc(a.song_start)
        if at>=sd-.25: raise ValueError('Song start is outside the available audio.')
        desired=min(desired,sd-at)
    total=fixed_frames(desired,a.fps); duration=total/a.fps
    if duration<.5: raise ValueError('Selected audio/video range is too short.')
    if a.duration is not None and duration+1/a.fps<a.duration: notices.append('Output shortened to available source/song duration (maximum 60 seconds).')
    if song:
        progress('Analyzing beats and music onsets…',6)
        pcm=decode_audio(song['path'],at,duration,ffmpeg,cancel)
        beat=beat_analysis(pcm); beats=beat['beats']; bpm=beat['bpm']; confidence=beat['confidence']
        if len(beats)<2: notices.append('No stable beat detected; using preset cut pacing.')
    elif a.original_volume and info['has_audio']:
        progress('Analyzing source audio…',6)
        # Without a separate song, the source audio moves with each cut.
        # Avoid pretending its original beat grid will stay aligned.
        notices.append('No separate song: cuts use preset pacing, and selected source audio follows each shot.')
    progress('Finding clear, high-motion shots in your selected range…',12)
    visual=visual_samples({**info,'duration':int((end-start)*1000),'offset':int(start*1000)},ffmpeg,cancel)
    edges=boundaries(total,a.fps,beats,a.mood,a.pacing,a.cuts)
    shots,fallback=choose_shots(visual,start,end,edges,a.fps,a.mood,a.hook,a.order,a.effects=='pro')
    if fallback: notices.append('Source range was tight; using sequential, non-repeated shots.')
    assign_words(shots,a.words,a.text_mode)
    w,h=RATIOS[a.ratio]; factor=a.resolution/min(w,h); w,h=round(w*factor/2)*2,round(h*factor/2)*2
    return {'source':info,'song':song,'song_start':at,'source_start':start,'source_end':end,'duration':duration,'fps':a.fps,'width':w,'height':h,
            'beats':beats,'bpm':bpm,'beat_confidence':confidence,'shots':shots,'notices':notices}

# Child processes: no shell, bounded log files, checked exits, and cleaned pipes.
FLAGS=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'BELOW_NORMAL_PRIORITY_CLASS',0)

def stop_proc(p):
    if p is None:return
    try:
        kill_child(p)
        p.wait(timeout=1)
    except (OSError,subprocess.SubprocessError):pass
    finally:forget_child(p)

def run_file(cmd,cancel,log):
    with open(log,'wb') as err:
        p=spawn_child(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=err,creationflags=FLAGS)
        try:
            while p.poll() is None:
                check_cancel(cancel); STOP.wait(.08)
            check_cancel(cancel)
            if STOP.is_set():raise Cancelled("Auto Edit cancelled.")
            if p.returncode: raise RuntimeError(Path(log).read_text(encoding='utf8',errors='replace')[-2000:] or 'FFmpeg failed.')
        finally: stop_proc(p)

def base_ff(ffmpeg): return [ffmpeg,'-hide_banner','-v','error','-nostdin','-y','-threads','2','-filter_threads','1','-filter_complex_threads','1']

def video_filter(shot,w,h,fps,a):
    zoom=shot.get('zoom',1.) if a.framing=='fill' else 1.
    zw=max(w,round(w*zoom/2)*2); zh=max(h,round(h*zoom/2)*2)
    v=[f'setpts=(PTS-STARTPTS)/{shot["speed"]:.9f}',f'fps={fps}']
    if a.framing=='fill':
        v.append(f'scale={zw}:{zh}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=bicubic')
        if zoom>1.01:
            # A short damped impact shake at selected musical cut points.
            # Crop coordinates stay inside overscan; no flashing or repeated
            # full-frame Python effects on ordinary cuts.
            # Crop overscan first so landscape-to-portrait does not shake
            # across the whole extra landscape width.
            v.append(f'crop={zw}:{zh}')
            v.append(f"crop={w}:{h}:x='(iw-ow)/2+(iw-ow)*0.20*exp(-9*t)*sin(34*t)':y='(ih-oh)/2+(ih-oh)*0.19*exp(-9*t)*cos(29*t)'")
        else: v.append(f'crop={w}:{h}')
    else: v.extend([f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic',f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black'])
    v.extend(['setsar=1',GRADES[a.mood],f'tpad=stop_mode=clone:stop_duration={max(.2,2/fps):.4f}'])
    return ','.join(v)

def input_shot(ffmpeg,source,shot):
    return base_ff(ffmpeg)+['-ss',f'{shot["start"]:.9f}','-t',f'{shot["end"]-shot["start"]:.9f}','-i',source,'-map','0:V:0','-an','-sn','-dn']

def enc_args(fps,frames,a):
    return ['-frames:v',frames,'-c:v','libx264','-preset',a.preset,'-crf',19 if a.resolution>=1080 else 20,'-threads','2','-pix_fmt','yuv420p','-r',fps,'-video_track_timescale',90000,'-movflags','+faststart']

def get_font(size, font=None):
    fonts=[font, str(Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/'impact.ttf'),str(Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/'arialbd.ttf'),'/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf','DejaVuSans-Bold.ttf']
    for f in fonts:
        if f:
            try: return ImageFont.truetype(f,size)
            except OSError: pass
    return ImageFont.load_default()

def title_layer(word,w,h,font=None):
    # Big, wrapped text constrained by the central Shorts safe area.
    # Must not get clipped even with a long custom phrase.
    maxw=int(w*.88); maxh=int(h*.34)
    for size in range(max(18,int(min(w,h)*.28)),11,-4):
        face=get_font(size,font); lines=[]; current=''
        for part in word.split():
            test=(current+' '+part).strip()
            if current and face.getlength(test)>maxw: lines.append(current); current=part
            else: current=test
        if current: lines.append(current)
        label='\n'.join(lines); layer=Image.new('L',(w,h)); draw=ImageDraw.Draw(layer)
        bbox=draw.multiline_textbbox((0,0),label,font=face,spacing=int(size*.05),align='center',stroke_width=1)
        if bbox[2]-bbox[0]<=maxw and bbox[3]-bbox[1]<=maxh:
            x=(w-(bbox[2]-bbox[0]))/2-bbox[0]; y=h*.45-(bbox[3]-bbox[1])/2-bbox[1]
            draw.multiline_text((x,y),label,font=face,fill=255,spacing=int(size*.05),align='center',stroke_width=1)
            return layer
    raise ValueError('Title is too long to fit. Use shorter phrases separated with |.')

class MatteEngine:
    def __init__(self,model,progress):
        # Bound ORT to two threads and avoid GPU/DirectML assumptions on HD520.
        os.environ.setdefault('OMP_NUM_THREADS','2');os.environ.setdefault('OMP_WAIT_POLICY','PASSIVE')
        try:
            from rembg import new_session, remove
        except ImportError as e: raise RuntimeError('AI text needs rembg[cpu]. Run the setup command in the README, or select Front text.') from e
        progress('Loading '+model+' (first use may download AI model)…',19)
        self.session=new_session(model,providers=['CPUExecutionProvider']); self.remove=remove
        self.begin_shot()
    def begin_shot(self):
        self.retried=False
    @staticmethod
    def valid(mask):
        # Tiny/distant subjects can be valid. Truly empty or full-frame
        # masks aren't useful for behind-text. Do not abort the export.
        if mask is None:return False
        a=np.asarray(mask.convert('L'))
        coverage=float((a>120).mean())
        return .002<=coverage<=.998 and int(a.max())>=150 and int(a.min())<=100
    def mask(self,img):
        small=img.copy(); small.thumbnail((640,640),RESAMPLE.BILINEAR)
        mask=self.remove(small,session=self.session,only_mask=True).convert('L')
        if not self.valid(mask) and not self.retried:
            # Retry once per title shot with aspect-preserving letterbox
            # and gentle contrast. Same loaded model; no extra model/RAM.
            self.retried=True
            enhanced=ImageOps.autocontrast(ImageOps.contain(small,(640,640),RESAMPLE.BILINEAR),cutoff=1)
            x=(640-enhanced.width)//2;y=(640-enhanced.height)//2
            square=Image.new('RGB',(640,640),(96,96,96));square.paste(enhanced,(x,y))
            retry=self.remove(square,session=self.session,only_mask=True).convert('L')
            retry=retry.resize(square.size,RESAMPLE.BILINEAR).crop((x,y,x+enhanced.width,y+enhanced.height))
            if self.valid(retry):mask=retry
        return mask.resize(img.size,RESAMPLE.BILINEAR) if self.valid(mask) else None

class MatteTracker:
    # Keep a recently valid mask through a short detection miss when
    # the scene is still similar, but never drag an old mask across cuts.
    def __init__(self,matte,stride,fps,cv2=None):
        self.matte=matte;self.stride=max(1,stride);self.cv2=cv2
        self.mask=None;self.prev=None;self.last_good=-10000;self.last_attempt=-10000
        self.hold=max(1,min(self.stride*2,round(.32*fps)))
        self.missed=0
        if hasattr(matte,'begin_shot'):matte.begin_shot()
    def update(self,img,n):
        w,h=img.size;scale=min(1,320/max(w,h))
        small=np.asarray(img.convert('L').resize((max(16,round(w*scale)),max(16,round(h*scale))),RESAMPLE.BILINEAR))
        change=100. if self.prev is None else float(np.abs(small.astype(np.int16)-self.prev.astype(np.int16)).mean())
        cut=self.prev is not None and change>35.
        if cut:self.mask=None
        # No-mask retries are bounded, not a costly inference each frame.
        due=n-self.last_attempt>=self.stride or (cut and n-self.last_attempt>=min(2,self.stride))
        if due:
            self.last_attempt=n
            candidate=self.matte.mask(img)
            if candidate is not None and MatteEngine.valid(candidate):
                self.mask=candidate.convert('L');self.last_good=n
                self.prev=small
                return self.mask
        if self.mask is not None:
            if n-self.last_good>self.hold or (self.cv2 is None and change>18.):
                self.mask=None
            elif self.cv2 is not None and self.prev is not None:
                cv2=self.cv2
                flow=cv2.calcOpticalFlowFarneback(small,self.prev,None,.5,2,13,2,5,1.1,0)
                mh,mw=small.shape; yy,xx=np.mgrid[:mh,:mw].astype(np.float32)
                reduced=np.asarray(self.mask.resize((mw,mh),RESAMPLE.BILINEAR))
                warped=cv2.remap(reduced,xx+flow[:,:,0],yy+flow[:,:,1],cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
                self.mask=Image.fromarray(warped).resize((w,h),RESAMPLE.BILINEAR)
        self.prev=small
        if self.mask is None:self.missed+=1
        return self.mask

def compose(img,title,mask,mood):
    if mask is None:
        glow=title.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(6))
        bg=Image.composite(Image.new('RGB',img.size,(12,9,11)),img,glow)
        return Image.composite(Image.new('RGB',img.size,(250,248,241)),bg,title)
    colors={'fight':(142,28,38),'comedy':(65,112,176),'sad':(62,78,106)}
    gray=img.convert('L'); col=colors[mood]
    bg=Image.merge('RGB',tuple(gray.point(lambda x,v=v: x*v//255) for v in col))
    bg=Image.composite(Image.new('RGB',img.size,(247,243,237)),bg,title)
    return Image.composite(img,bg,mask)

def read_exact(stream,n):
    chunks=[]; count=0
    while count<n:
        b=stream.read(n-count)
        if not b: break
        chunks.append(b); count+=len(b)
    return b''.join(chunks)

def render_title_shot(ffmpeg,source,shot,w,h,fps,a,output,matte,log,cancel,frame_progress):
    frames=shot['frames']; count=w*h*3; title=title_layer(shot['text'],w,h,a.font)
    decode=input_shot(ffmpeg,source,shot)+['-vf',video_filter(shot,w,h,fps,a),'-frames:v',frames,'-pix_fmt','rgb24','-threads','1','-f','rawvideo','pipe:1']
    encode=base_ff(ffmpeg)+['-f','rawvideo','-pix_fmt','rgb24','-s',f'{w}x{h}','-r',fps,'-i','pipe:0']+enc_args(fps,frames,a)+[output]
    with open(log,'wb') as err:
        dec=enc=None; mask=None; last=None;missed=0
        try:
            dec=spawn_child(decode,stdout=subprocess.PIPE,stderr=err,stdin=subprocess.DEVNULL,creationflags=FLAGS)
            enc=spawn_child(encode,stdin=subprocess.PIPE,stderr=err,stdout=subprocess.DEVNULL,creationflags=FLAGS)
            # Optional motion compensation on frames between AI masks.
            try: import cv2
            except ImportError: cv2=None
            if cv2 is not None: cv2.setNumThreads(1)
            tracker=MatteTracker(matte,a.mask_stride,fps,cv2) if matte else None
            for n in range(frames):
                check_cancel(cancel); raw=read_exact(dec.stdout,count);check_cancel(cancel)
                if len(raw)==count: last=raw
                elif last is None: raise RuntimeError('Could not decode selected title shot.')
                im=Image.frombytes('RGB',(w,h),last)
                if tracker:
                    mask=tracker.update(im,n)
                    check_cancel(cancel)
                    missed=tracker.missed
                # Short text entrance, no flashing. The text is still below
                # the foreground mask; its opacity ramps over ~0.15 sec.
                alpha=min(1.,(n+1)/max(1,round(.15*fps)),(frames-n)/max(1,round(.12*fps)))
                visible=title if alpha>=1 else title.point(lambda x:round(x*alpha))
                # Explicit fallback: keep the export going while preserving
                # behind-text whenever the model returns a usable mask.
                if tracker and mask is None and getattr(a,'mask_fallback','front')=='skip':
                    result=im
                else:
                    result=compose(im,visible,mask,a.mood)
                enc.stdin.write(result.tobytes())
                if n%max(1,fps//4)==0 or n==frames-1: frame_progress(n+1)
            enc.stdin.close(); dec.stdout.close()
            while enc.poll() is None or dec.poll() is None:
                check_cancel(cancel); STOP.wait(.07)
            check_cancel(cancel)
            if enc.returncode or dec.returncode: raise RuntimeError('Title shot encoding failed: '+Path(log).read_text(errors='replace')[-1400:])
            return missed
        except BrokenPipeError as e:
            check_cancel(cancel)
            if STOP.is_set():raise Cancelled('Auto Edit cancelled.') from e
            raise RuntimeError('Video encoding stopped: '+Path(log).read_text(errors='replace')[-1600:]) from e
        finally:
            stop_proc(dec);stop_proc(enc)
            if dec and dec.stdout: dec.stdout.close()
            if enc and enc.stdin:
                try: enc.stdin.close()
                except OSError: pass

def render_edit(a, progress=report, cancel=STOP.is_set, matte_factory=MatteEngine):
    ffmpeg=shutil.which(a.ffmpeg); ffprobe=shutil.which(a.ffprobe)
    if not ffmpeg or not ffprobe: raise RuntimeError('FFmpeg and FFprobe must be installed and on PATH.')
    if not (1<=a.mask_stride<=12): raise ValueError('Mask stride must be between 1 and 12.')
    if a.original_volume is None: a.original_volume=0 if a.song else 100
    if not 0<=a.original_volume<=200 or not 0<=a.song_volume<=200: raise ValueError('Volumes must be 0–200%.')
    out=Path(a.out).expanduser().resolve()
    if out.suffix.lower()!='.mp4': raise ValueError('Choose an MP4 output path.')
    if any(out==Path(x).resolve() for x in (a.clip,a.song) if x): raise ValueError('Choose an output other than your source media.')
    if out.exists() and not a.overwrite and not a.plan_only: raise FileExistsError('Output already exists. Choose another path or pass --overwrite.')
    plan=plan_edit(a,ffmpeg,ffprobe,cancel,progress)
    progress('Edit planned: '+str(len(plan['shots']))+' shots'+(f', ~{plan["bpm"]} BPM' if plan['bpm'] else '')+'.',17,plan=plan)
    if a.plan_only: return plan
    w,h,fps=plan['width'],plan['height'],plan['fps']; shots=plan['shots']; total=sum(s['frames'] for s in shots)
    titles=any(s.get('text') for s in shots)
    check_cancel(cancel)
    matte=matte_factory(a.model,progress) if titles and a.text_mode=='behind' else None
    check_cancel(cancel)
    out.parent.mkdir(parents=True,exist_ok=True)
    work=Path(a.work_dir).resolve() if a.work_dir else None
    if work: work.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='badass_edit_',dir=work or out.parent) as tmp:
        tmp=Path(tmp); log=tmp/'ffmpeg.log'; vids=[]; audios=[]; done=0
        source=plan['source']['path']; has_source_audio=plan['source']['has_audio'] and a.original_volume>0
        for j,s in enumerate(shots):
            check_cancel(cancel); path=tmp/f'cut{j:03d}.mp4'; vids.append(path)
            msg=f'Shot {j+1}/{len(shots)}'+(f' • {a.text_mode} text: {s["text"]}' if s.get('text') else '')
            progress(msg,20+70*done/total)
            if s.get('text') and a.text_mode!='none':
                missed=render_title_shot(ffmpeg,source,s,w,h,fps,a,path,matte,log,cancel,lambda n:progress(msg+f' • frame {n}/{s["frames"]}',20+70*(done+n)/total))
                if missed:
                    action='front text used' if getattr(a,'mask_fallback','front')=='front' else 'text omitted'
                    notice=f'Shot {j+1}: AI could not separate a subject on {missed}/{s["frames"]} frames; {action}.'
                    plan['notices'].append(notice)
                    progress(notice,20+70*(done+s['frames'])/total,warning=notice)
            else:
                cmd=input_shot(ffmpeg,source,s)+['-vf',video_filter(s,w,h,fps,a)]+enc_args(fps,s['frames'],a)+[path]
                run_file(cmd,cancel,log)
            dur=s['frames']/fps
            if has_source_audio:
                wav=tmp/f'audio{j:03d}.wav'; audios.append(wav)
                cmd=base_ff(ffmpeg)+['-ss',s['start'],'-t',s['end']-s['start'],'-i',source,'-map','0:a:0','-vn','-af',f'aresample=48000,atempo={s["speed"]:.9f},apad,atrim=duration={dur:.9f},asetpts=PTS-STARTPTS','-ar','48000','-ac','2','-c:a','pcm_s16le',wav]
                run_file(cmd,cancel,log)
            done+=s['frames']; progress(msg+' • complete',20+70*done/total)
        progress('Joining shots and mixing audio…',93)
        listing=tmp/'video.txt'; listing.write_text(''.join(f"file '{p.name}'\n" for p in vids),encoding='utf8')
        cmd=base_ff(ffmpeg)+['-f','concat','-safe','0','-i',listing]; filters=[]; labels=[]; ix=1
        if plan['song'] and a.song_volume>0:
            cmd+=['-ss',plan['song_start'],'-t',plan['duration'],'-i',plan['song']['path']]
            filters.append(f'[{ix}:a:0]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,volume={a.song_volume/100:.5f},apad,atrim=duration={plan["duration"]:.9f}[song]'); labels.append('[song]');ix+=1
        if audios:
            audio_list=tmp/'audio.txt';audio_list.write_text(''.join(f"file '{p.name}'\n" for p in audios),encoding='utf8')
            cmd+=['-f','concat','-safe','0','-i',audio_list];filters.append(f'[{ix}:a:0]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,volume={a.original_volume/100:.5f},apad,atrim=duration={plan["duration"]:.9f}[original]');labels.append('[original]')
        cmd+=['-map','0:v:0','-c:v','copy']
        if labels:
            if len(labels)==2:
                filters.append(''.join(labels)+'amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=0[mixed]'); label='[mixed]'
            else: label=labels[0]
            cmd+=['-filter_complex',';'.join(filters),'-map',label,'-c:a','aac','-b:a','192k']
        else:cmd+=['-an']
        # Temp output on same filesystem, then atomic replacement. Never
        # leave a half-written final file or overwrite original input.
        staging=tmp/'final.mp4'
        adjacent=None
        try:
            run_file(cmd+['-t',f'{plan["duration"]:.9f}','-movflags','+faststart',staging],cancel,log)
            check_cancel(cancel)
            if out.exists() and not a.overwrite:raise FileExistsError('Output appeared during render; choose another name.')
            # GUI work directory is on the output drive. CLI callers can
            # provide a work directory on a different drive.
            try: os.replace(staging,out)
            except OSError as e:
                import errno
                if e.errno!=errno.EXDEV: raise
                with tempfile.NamedTemporaryFile(dir=out.parent,prefix='.badass_',suffix='.mp4',delete=False) as f: adjacent=Path(f.name)
                shutil.copyfile(staging,adjacent);check_cancel(cancel);os.replace(adjacent,out)
        finally:
            if adjacent and adjacent.exists(): adjacent.unlink()
            if staging.exists():staging.unlink()
    progress('Finished: '+str(out),100,output=str(out),notices=plan['notices'])
    return plan

def parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('clip');p.add_argument('song',nargs='?');p.add_argument('--start',default='0');p.add_argument('--end')
    p.add_argument('--hook',choices=['start','best'],default='start');p.add_argument('--order',choices=['chronological','montage'],default='chronological')
    p.add_argument('--duration',type=float);p.add_argument('--cuts',type=int);p.add_argument('--song-start',default='auto')
    p.add_argument('--mood',choices=list(MOODS),default='fight');p.add_argument('--pacing',choices=['auto','every','two'],default='auto')
    p.add_argument('--words',default='POWER | FOCUS | RISE');p.add_argument('--text-mode',choices=['behind','front','none'],default='behind')
    p.add_argument('--model',choices=['u2netp','isnet-anime','isnet-general-use'],default='u2netp');p.add_argument('--mask-stride',type=int,default=3);p.add_argument('--font');p.add_argument('--mask-fallback',choices=['front','skip'],default='front')
    p.add_argument('--ratio',choices=list(RATIOS),default='9:16');p.add_argument('--resolution',type=int,choices=[480,720,1080],default=720)
    p.add_argument('--fps',type=int,choices=[24,30,60],default=30);p.add_argument('--framing',choices=['fill','fit'],default='fill');p.add_argument('--effects',choices=['pro','clean'],default='pro')
    p.add_argument('--preset',choices=['ultrafast','veryfast','fast'],default='veryfast');p.add_argument('--song-volume',type=int,default=100);p.add_argument('--original-volume',type=int,default=None)
    p.add_argument('--ffmpeg',default='ffmpeg');p.add_argument('--ffprobe',default='ffprobe');p.add_argument('--work-dir');p.add_argument('--cancel-file');p.add_argument('--out',default='final_edit.mp4');p.add_argument('--overwrite',action='store_true');p.add_argument('--plan-only',action='store_true')
    return p

def main():
    a=parser().parse_args()
    # Preserve original dialogue by default when no music was selected.
    if a.original_volume is None: a.original_volume=0 if a.song else 100
    for sig in (signal.SIGINT,signal.SIGTERM):
        signal.signal(sig,lambda *_:STOP.set())
    cancel_path=Path(a.cancel_file) if a.cancel_file else None
    done=threading.Event()
    cancel=lambda:STOP.is_set() or bool(cancel_path and cancel_path.is_file())
    if cancel_path:
        threading.Thread(target=watch_cancel,args=(cancel_path,done),daemon=True,name="edit-cancel-watch").start()
    try:
        render_edit(a,cancel=cancel);return 0
    except Cancelled:
        report('Cancelled.',0,cancelled=True);return 130
    except Exception as e:
        if cancel():report('Cancelled.',0,cancelled=True);return 130
        report(str(e),0,error=str(e));return 1
    finally:
        cancel_children();done.set()

if __name__=='__main__':
    result=main()
    if '--cancel-file' in sys.argv:
        # This is a GUI-owned isolated worker. Result/error/cancel messages
        # are already flushed, and render files have been closed/committed.
        # Do not wait for ONNX/OpenCV interpreter-shutdown hooks.
        sys.stdout.flush();sys.stderr.flush();os._exit(result)
    raise SystemExit(result)
