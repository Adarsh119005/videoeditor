"""Cancellable separate process exporting video and/or an independent audio mix."""
import json,math,os,signal,subprocess,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.export_video import (build_command,build_audio_command,duration_ms,layers,
                                 overlay_size,graphics_size,normalized_options,probe,video_chain,needs_composite,native_pan_zoom)

from core.editing import clip_duration,clip_speed
from core import manual_fx as mfx
from core.overlays import timing_clip
from core.background import resolved_clip
from core.keyframes import evaluate_group,constant_group
from core.media import IMAGE_EXT,media_kind
from engine.optical_flow import backend as flow_backend, eligible as flow_eligible, MotionStream, FlowError

CHILDREN=set()
def spawn(cmd,**kwargs):
    proc=subprocess.Popen(cmd,**kwargs);CHILDREN.add(proc);return proc
def wait(proc):
    try:return proc.wait()
    finally:CHILDREN.discard(proc)
def kill(proc):
    if proc is None:return
    try:
        if proc.poll() is None:proc.kill()
        wait(proc)
    except OSError:pass
def cancel(*_):
    for p in list(CHILDREN):kill(p)
    raise SystemExit(130)

def read_exact(stream,size):
    # Buffered pipe reads normally return the entire requested frame. Avoid
    # two extra 8 MB allocations/copies for every 1080p RGBA frame.
    data=stream.read(size)
    if len(data)==size or not data:return data
    parts=[data];remaining=size-len(data)
    while remaining:
        chunk=stream.read(remaining)
        if not chunk:break
        parts.append(chunk);remaining-=len(chunk)
    return b"".join(parts)

class FrameReader:
    """One streaming decoder per active clip; no full video frame cache."""
    def __init__(self,job,item,t,fps,canvas,main=False,acceleration=None,previous=None):
        from fractions import Fraction
        speed=clip_speed(item)
        if main:
            path,mi,mo=resolved_clip(item,strict=True)
            source_in=mi;source_length=mo-mi
            remaining=max(.001,(item['duration']-(t-item['start']))/1000)
        else:
            path,mi,mo=resolved_clip(timing_clip(item),strict=True)
            source_in=mi;source_length=mo-mi
            remaining=max(.001,(item['start']+item['duration']-t)/1000)
        offset=max(0,t-item['start'])*speed
        st=probe(path,job['ffprobe'])
        v=next((s for s in st if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),None)
        if not v:raise ValueError('No video stream in '+path)
        try: source_fps=float(Fraction(v.get('avg_frame_rate','0/1')))
        except (ValueError,ZeroDivisionError):source_fps=0
        if source_fps>0:offset=min(offset,max(0,source_length-1000/source_fps))
        start=(source_in+offset)/1000
        length=max(.001,(source_length-offset)/1000)
        w,h=int(v['width']),int(v['height'])
        try: sar=float(Fraction(v.get('sample_aspect_ratio','1:1').replace(':','/')))
        except (ValueError,ZeroDivisionError):sar=1
        if sar<=0:sar=1
        w=max(2,round(w*sar))
        rotation=next((int(x.get('rotation',0)) for x in v.get('side_data_list',[]) if 'rotation' in x),0)
        if rotation%180:w,h=h,w
        factor=min(1,canvas[0]/w,canvas[1]/h)
        self.w,self.h=max(2,round(w*factor/2)*2),max(2,round(h*factor/2)*2)
        pix_fmt=str(v.get("pix_fmt",""))
        self.opaque=bool(pix_fmt) and not any(x in pix_fmt for x in ("rgba","bgra","argb","abgr","yuva","gbrap","pal","ya8","ya16","ayuv"))
        # Do not discard alpha from transparent overlay video via interpolation.
        fx_item=item if main else timing_clip(item)
        optical=mfx.effective_motion(fx_item,job.get('optical') if main else False) if self.opaque else False
        visual_fx=mfx.has_visual(fx_item)
        cv=(flow_backend() if not visual_fx and not job.get("_disable_dis") and int(job.get("options",{}).get("resolution",1080))<=1080 and
            flow_eligible(optical,fps,source_fps,speed,length,self.w,self.h,self.opaque) else None)
        self.motion=None
        if cv is not None:
            # Decode at the retimed source cadence, not 60 duplicated frames.
            # Python interpolates only the missing output frames. Grade AFTER
            # interpolation, exactly like the native FFmpeg path.
            rate=source_fps*speed
            chain=f'setpts=(PTS-STARTPTS)/{speed:.12g},fps={rate:.12g}'
        else:
            chain=video_chain(v,self.w,self.h,fps,speed,optical,length,False)
        scaler='lanczos' if job.get('options',{}).get('hq_scale') else 'bicubic'
        scale=f'scale={self.w}:{self.h}:flags={scaler},setsar=1'
        # Without motion interpolation, do deterministic native scaling and
        # grading before CFR sampling. A 24 fps source exported at 60 fps
        # should not grade the same source image two or three times.
        if not optical and chain.endswith(f",fps={fps}"):
            base=chain.rsplit(",",1)[0]+","+scale
            suffix=f",fps={fps}"
        else:
            base=chain+","+scale
            suffix=""
        tail=suffix+",tpad=stop_mode=clone:stop_duration=0.2"
        native=acceleration.filter_for(item) if main and acceleration and self.opaque and cv is None else None
        # A native grade runs in this sequential decoder (not a giant graph
        # opening every source video simultaneously on a low-memory laptop).
        self.native_applied=bool(native)
        self.cwd=str(acceleration.directory) if native else None
        self.cmd0=[job['ffmpeg'],'-hide_banner','-loglevel','error','-nostdin','-threads','2','-filter_threads','2','-filter_complex_threads','1',
             '-ss',str(start),'-t',str(length),'-i',str(Path(path).resolve())]
        self.cmd1=['-an','-t',str(remaining+.1),'-threads','1','-pix_fmt','rgba','-f','rawvideo','pipe:1']
        self.plain_chain=base+tail
        self.fx_clip=fx_item if visual_fx else None
        self.fx_previous=None
        self.input_label=f'[0:{v["index"]}]'
        self.fx_offset=max(0.,(t-item['start'])/1000)
        if visual_fx and previous is not None and mfx.transition(item)!='none' and self.fx_offset<mfx.duration_seconds(item):
            pp,pi,po=resolved_clip(previous,strict=True)
            if media_kind(previous)=='image':self.cmd0+=['-threads','1','-i',str(Path(pp).resolve())]
            else:self.cmd0+=['-threads','1','-ss',str(max(pi,po-45)/1000),'-t','0.12','-i',str(Path(pp).resolve())]
            self.fx_previous='[1:V:0]'
        used=base+(","+native if native else "")+tail
        self.proc=spawn(self.decoder_command(used),stdout=subprocess.PIPE,cwd=self.cwd)
        self.last=None;self.last_bytes=None;self.done=False
        if cv is not None:
            try:
                self.motion=MotionStream(cv,self._read_motion_source,self.w,self.h,rate,fps,optical)
                print("Optical flow: OpenCV DIS ("+str(optical)+")",file=sys.stderr,flush=True)
            except Exception as exc:
                kill(self.proc)
                raise FlowError(str(exc)) from exc

    def decoder_command(self,chain):
        if self.fx_clip is None:
            return self.cmd0+['-map',self.input_label[1:-1],'-vf',chain]+self.cmd1
        graph=[f'{self.input_label}{chain}[preFX]']
        graph.extend(mfx.visual_graph('[preFX]','[outFX]',self.fx_clip,self.fx_previous,
                                      self.fx_offset,prefix='seqfx',preserve_alpha=not self.opaque))
        return self.cmd0+['-filter_complex',';'.join(graph),'-map','[outFX]']+self.cmd1

    def _read_motion_source(self):
        size=self.w*self.h*4
        data=read_exact(self.proc.stdout,size)
        if len(data)==size:return data
        if wait(self.proc)!=0 or data:
            raise FlowError("Optical flow source decoder failed")
        return None

    def next_image(self):
        from PySide6.QtGui import QImage
        if self.done:return self.last
        size=self.w*self.h*4
        if self.motion is not None:
            data=self.motion.next_bytes()
            if data is None:
                raise FlowError("No frames for optical flow")
        else:data=read_exact(self.proc.stdout,size)
        if len(data)!=size:
            code=wait(self.proc)
            if self.native_applied and self.last is None:
                # Older FFmpeg builds may list a filter but refuse the
                # requested pixel format. Restart before emitting any frames
                # with the exact, tiled CPU path; never lose the adjustments.
                print("Native adjustment unavailable; using CPU adjustment renderer",file=sys.stderr,flush=True)
                self.native_applied=False
                self.proc=spawn(self.decoder_command(self.plain_chain),
                                stdout=subprocess.PIPE)
                data=read_exact(self.proc.stdout,size)
                if len(data)!=size:
                    kill(self.proc)
                    raise RuntimeError('Video decoder did not produce a frame.')
            else:
                self.done=True
                if code!=0 or self.last is None:
                    raise RuntimeError('Video decoder did not produce a frame.')
                return self.last
        # Detect EXACT duplicates only. Optical-flow output and actual moving
        # frames are never dropped; the output still contains every CFR frame.
        if self.last_bytes is not None and data==self.last_bytes:
            return self.last
        self.last_bytes=data
        self.last=QImage(data,self.w,self.h,self.w*4,QImage.Format.Format_RGBA8888).copy()
        return self.last

    def next(self):
        from PySide6.QtGui import QPixmap
        image=self.next_image()
        if getattr(self,"_pixmap_source",None) is image:
            return self._pixmap
        self._pixmap_source=image
        self._pixmap=QPixmap.fromImage(image)
        return self._pixmap

    def close(self):kill(self.proc)


class CacheReadError(RuntimeError):pass


class CachedFrameReader:
    """A ready cache is already graded, retimed, scaled and CFR-sampled."""
    def __init__(self,job,info):
        self.w,self.h=int(info["width"]),int(info["height"])
        self.opaque=info["opaque"]
        self.native_applied=True
        self.used=0
        self.last=self.last_bytes=None
        self.proc=None
        try:
            streams=probe(info["path"],job["ffprobe"])
            v=next(x for x in streams if x.get("codec_type")=="video")
            if (int(v["width"]),int(v["height"]))!=(self.w,self.h):
                raise CacheReadError("Cache dimensions changed")
            cmd=[job["ffmpeg"],"-hide_banner","-loglevel","error","-nostdin",
                 "-threads","2","-i",info["path"],"-map","0:v:0","-an",
                 "-threads","1","-pix_fmt","rgba","-f","rawvideo","pipe:1"]
            self.proc=spawn(cmd,stdout=subprocess.PIPE)
        except (OSError,ValueError,KeyError,StopIteration,subprocess.SubprocessError) as exc:
            raise CacheReadError(str(exc)) from exc

    def next_image(self):
        from PySide6.QtGui import QImage
        size=self.w*self.h*4
        data=read_exact(self.proc.stdout,size)
        if len(data)!=size:raise CacheReadError("Incomplete adjustment cache")
        self.used+=1
        if self.last_bytes is not None and data==self.last_bytes:return self.last
        self.last_bytes=data
        self.last=QImage(data,self.w,self.h,self.w*4,QImage.Format.Format_RGBA8888).copy()
        return self.last

    def close(self):kill(self.proc)


def _native_grades(job,main,options,folder,visual):
    """Bypass main RGBA pipes for opaque, static-grade/pan-zoom clips.

    A small frame-aligned timeline may keep the main picture native while
    sending Qt captions/overlays separately. Complex transforms, animated
    grades, alpha video, ready caches and unusual geometry use the
    sequential compositor.
    """
    from core.adjustments import DEFAULT_VIDEO
    from engine.export_acceleration import NativeAdjustmentCache
    from engine.render_cache import make_spec,lookup,profile_for_export
    if not main:return None
    W,H=graphics_size(job["project"],options)
    profile=profile_for_export(options,job.get("optical",False))
    acceleration=NativeAdjustmentCache(job["ffmpeg"],folder,fast=options.get("render_mode")=="fast")
    result=[];transforms=[];stream_cache={}
    for c in main:
        grade=constant_group(c,"adjustments");transform=native_pan_zoom(c)
        if grade is None or transform is None:return None
        if media_kind(c)!="video":return None
        if job.get("use_render_cache",True) and lookup(make_spec(job["project"],c,c["start"],profile),job.get("render_cache_dir")):
            return None
        path=resolved_clip(c,strict=True)[0]
        if Path(path).resolve()!=Path(c["path"]).resolve():return None
        if path not in stream_cache:stream_cache[path]=probe(path,job["ffprobe"])
        streams=stream_cache[path]
        v=next((x for x in streams if x["codec_type"]=="video" and not x.get("disposition",{}).get("attached_pic")),None)
        if not v or min(int(v.get("width",0)),int(v.get("height",0)))<2:return None
        if v.get("sample_aspect_ratio","1:1") not in ("1:1","0:1","N/A"):return None
        if any(x.get("rotation",0) for x in v.get("side_data_list",[])):return None
        px=str(v.get("pix_fmt",""))
        if not px or any(x in px for x in ("rgba","bgra","argb","abgr","yuva","gbrap","pal","ya8","ya16","ayuv")):return None
        if str(v.get("tags",{}).get("alpha_mode","0"))=="1":return None
        native=acceleration.filter_for(c,prefer_native=True)
        if any(grade.values()) and not native:return None
        result.append(native);transforms.append(transform)
    return result,transforms


def _uses_dis(job, main, options):
    if job.get("_disable_dis") or job.get("optical") not in ("fast","fastest",True) or options["fps"]!=60 or options["resolution"]>1080:
        return False
    if flow_backend() is None:return False
    from fractions import Fraction
    for c in main:
        if media_kind(c)!="video" or mfx.has_visual(c):continue
        path,mi,mo=resolved_clip(c,strict=True)
        try:
            v=next(v for v in probe(path,job["ffprobe"]) if v["codec_type"]=="video" and not v.get("disposition",{}).get("attached_pic"))
            pix=str(v.get("pix_fmt",""))
            opaque=bool(pix) and not any(x in pix for x in ("rgba","bgra","argb","abgr","yuva","gbrap","pal","ya8","ya16","ayuv"))
            sf=float(Fraction(v.get("avg_frame_rate","0/1")))
            if flow_eligible(mfx.effective_motion(c,job.get("optical")),options["fps"],sf,clip_speed(c),(mo-mi)/1000,int(v["width"]),int(v["height"]),opaque):
                return True
        except (ValueError,ZeroDivisionError,StopIteration,KeyError,subprocess.SubprocessError):
            continue
    return False

def _forward_batch_progress(cmd,folder,offset_us,limit_us):
    proc=spawn(cmd,cwd=folder,stdout=subprocess.PIPE,text=True,bufsize=1)
    try:
        for line in proc.stdout:
            if line.startswith("out_time_us="):
                try:
                    value=max(0,min(limit_us,int(line.split("=",1)[1])))
                    print(f"out_time_us={offset_us+value}",flush=True)
                except ValueError:pass
        return wait(proc)
    except BaseException:
        kill(proc);raise

def _native_batches(job,output,folder,options,encoder,main,plan,sparse):
    """Bound decoder memory by rendering <=4 native clips at once.
    Assemble batches using stream copy, and mix all audio only once."""
    import shutil
    from engine.export_video import build_batch_mux_command,video_bitrate,output_size
    project=job["project"];fps=options["fps"];total=duration_ms(project)
    # Temporary encoded video uses approximately one additional output size.
    estimate=int(video_bitrate(project,options)*1000*total/1000/8*2)
    if shutil.disk_usage(folder).free<estimate+256*1024**2:return None
    grades,transforms=plan
    batch_size=4 if options["resolution"]<1080 else 2
    rows=["ffconcat version 1.0"];offset=0
    print("EXPORT_RENDER_PATH=Native batches (bounded RAM)",flush=True)
    for i in range(0,len(main),batch_size):
        end=min(len(main),i+batch_size)
        clips=main[i:end]
        end_ms=total if end==len(main) else clips[-1]["start"]+clips[-1]["duration"]
        length=end_ms-offset
        if length<=0:return None
        subset={**project,"clips":clips,"tracks":[]}
        local_grades=grades[i:end];local_transforms=transforms[i:end]
        if not any(local_grades) and all(t==("100","0","0") for t in local_transforms):
            local_grades=local_transforms=None
        file=Path(folder)/f"batch_{i:05d}.mp4"
        manifest=None
        if sparse:
            start_frame=round(offset*fps/1000)
            end_frame=math.ceil(end_ms*fps/1000)
            manifest=sparse.manifest(start_frame,end_frame,name=f"batch_{i:05d}")
        opts={**options,"format":"mp4"}
        cmd=build_command(subset,file,job["ffmpeg"],job["ffprobe"],job.get("optical"),opts,
                    encoder=encoder,native_grades=local_grades,native_transforms=local_transforms,
                    video_only=True,graphics_manifest=manifest,duration_override_ms=length,previous_clip_context=main[i-1] if i else None)
        code=_forward_batch_progress(cmd,folder,offset*1000,length*1000)
        if code!=0:return code
        if not file.is_file() or not file.stat().st_size:return 1
        rows.extend((f"file {file.name}",f"duration {math.ceil(length*fps/1000)/fps:.12f}"))
        offset=end_ms
    concat=Path(folder)/"batches.ffconcat";concat.write_text("\n".join(rows)+"\n",encoding="ascii")
    print("EXPORT_RENDER_PATH=Joining video + final audio mix",flush=True)
    cmd=build_batch_mux_command(project,concat,output,job["ffmpeg"],job["ffprobe"],options)
    return wait(spawn(cmd,cwd=folder))

class NativeRenderError(RuntimeError):pass


def render_video(job,output):
    from engine.export_encoder import choose_encoder
    options=normalized_options(job.get("options"))
    encoder,label=choose_encoder(job["ffmpeg"],job["project"],options)
    print("EXPORT_ENCODER="+label,flush=True)
    # Keep large temporary batches on the chosen export drive, not C:.
    # The dialog can also clean the unique directory after a forced cancel.
    destination=Path(output).resolve()
    with tempfile.TemporaryDirectory(prefix=destination.name+"-work-",dir=destination.parent) as folder:
        def attempt(selected):
            try:return _render_video(job,output,folder,selected)
            except FlowError:
                # Discard the temporary output and restart using native
                # FFmpeg interpolation. Never silently publish partial video.
                print("EXPORT_RETRY=DIS unavailable; restarting with FFmpeg optical flow…",flush=True)
                job["_disable_dis"]=True
                return _render_video(job,output,folder,selected)
            except NativeRenderError:
                print("EXPORT_RETRY=Native layer rendering failed; using frame renderer…",flush=True)
                return _render_video(job,output,folder,selected,allow_native=False)
        try:
            code=attempt(encoder)
        except (BrokenPipeError,OSError) as exc:
            if not encoder:raise
            print("Hardware export interrupted: "+str(exc),file=sys.stderr,flush=True)
            code=1
        if code!=0 and encoder:
            # The final file is an unpublished temporary output. Restart
            # with CPU rather than publish a partial/corrupt hardware file.
            print("EXPORT_RETRY=Hardware encoder failed; restarting with CPU…",flush=True)
            print("EXPORT_ENCODER=CPU (fallback)",flush=True)
            code=attempt(None)
        return code


def _render_video(job,output,folder,encoder=None,allow_native=True):
    project=job['project'];options=normalized_options(job.get('options'));fps=options['fps']
    # Use the exact global frame clock for edited clips and sub-frame cuts.
    # Pure frame-aligned clips still use the faster native FFmpeg pipeline.
    boundaries=[];position=0
    main=[]
    for c in project.get('clips',[]):
        length=clip_duration(c)
        main.append({**c,'start':position,'duration':length})
        position+=length;boundaries.append(position)
    aligned=not any(t*fps%1000 for t in boundaries[:-1])
    # Large projects use one active video decoder at all resolutions.
    # Opening dozens of 1440p decoder/filter contexts causes RAM pressure.
    dis=_uses_dis(job,main,options)
    if any(mfx.preview_motion(c) for c in main):
        print("EXPORT_MOTION=Per-clip slow-motion interpolation (native normal-speed frames)",flush=True)
    elif job.get("optical") and fps==60:
        print("EXPORT_MOTION="+("DIS low-memory optical flow" if dis else "FFmpeg optical flow / native 60 fps"),flush=True)
    composite=(needs_composite(project) or not aligned or len(main)>4 or dis)
    visual=[(k,i) for k,i in layers(project) if k in ('text','overlay')]
    native_layered=False;cmd=None;sparse=None;plan=None
    if allow_native and aligned and not dis and main:
        # Plan all eligible clips, rather than sending every long timeline
        # with >4 cuts through a Python full-resolution frame pipe.
        if composite and (len(main)<=4 or options["render_mode"]=="fast"):
            plan=_native_grades(job,main,options,folder,visual)
        can_native=(not composite or plan is not None)
        if can_native and visual and options["render_mode"]=="fast":
            try:
                os.environ['QT_QPA_PLATFORM']='windows' if os.name=='nt' else 'offscreen'
                from engine.sparse_graphics import prepare
                sparse=prepare(job,visual,options,folder)
                if sparse:
                    print("EXPORT_RENDER_PATH=Sparse native graphics",flush=True)
            except Exception as exc:
                print("Sparse graphics unavailable: "+str(exc),file=sys.stderr,flush=True)
                sparse=None
        if plan is not None and len(main)>4 and options["render_mode"]=="fast" and (not visual or sparse):
            try:
                code=_native_batches(job,output,folder,options,encoder,main,plan,sparse)
            except Exception as exc:
                print("Native batch unavailable: "+str(exc),file=sys.stderr,flush=True)
                code=1
            if code==0:return 0
            if code is not None:
                print("EXPORT_RETRY=Native batch failed; using frame renderer…",flush=True)
        elif plan is not None and len(main)<=4:
            print("EXPORT_CACHE=0/0",flush=True)
            print("EXPORT_RENDER_PATH=Native colour / transform",flush=True)
            native_grades,native_transforms=plan
            cmd=build_command(project,output,job['ffmpeg'],job['ffprobe'],job.get('optical'),options,
                              encoder=encoder,native_grades=native_grades,native_transforms=native_transforms,
                              graphics_manifest=sparse.manifest() if sparse else None)
            if visual and not sparse:
                native_layered=True;composite=False
            else:
                code=wait(spawn(cmd,cwd=folder))
                if code==0:return 0
                cmd=None
                print("EXPORT_RETRY=Native filter unavailable; using frame renderer…",flush=True)
        elif not composite and sparse:
            cmd=build_command(project,output,job['ffmpeg'],job['ffprobe'],job.get('optical'),options,
                              encoder=encoder,graphics_manifest=sparse.manifest())
            code=wait(spawn(cmd,cwd=folder))
            if code==0:return 0
            cmd=None
            print("EXPORT_RETRY=Sparse graphics failed; using original graphics renderer…",flush=True)
    if cmd is None:
        cmd=build_command(project,output,job['ffmpeg'],job['ffprobe'],job.get('optical'),options,
                          composite=composite,encoder=encoder)
    if not visual and not composite:
        print("EXPORT_RENDER_PATH=Native FFmpeg",flush=True)
        return wait(spawn(cmd))
    print("EXPORT_RENDER_PATH="+("Native video + live graphics" if native_layered else "Frame compositor"),flush=True)
    os.environ['QT_QPA_PLATFORM']='windows' if os.name=='nt' else 'offscreen'
    from PySide6.QtWidgets import QApplication,QGraphicsScene
    from PySide6.QtCore import QRectF,Qt
    from PySide6.QtGui import QImage,QPainter,QFontDatabase
    from widgets.text_overlay import TextOverlay
    from widgets.caption_renderer import CaptionRenderer
    from widgets.image_overlay import ImageOverlay
    from engine.export_acceleration import NativeAdjustmentCache,FrameAdjuster
    from engine.render_cache import make_spec,lookup,profile_for_export,adjusted_clip,render_seed
    app=QApplication.instance() or QApplication([])
    for path in job.get('fonts',[]):
        if QFontDatabase.addApplicationFont(path)==-1:print('Could not load font: '+path,file=sys.stderr)
    w,h=overlay_size(project,options);W,H=graphics_size(project,options)
    reference=job.get('preview_size')
    if isinstance(reference,(list,tuple)) and len(reference)==2 and all(isinstance(v,(int,float)) and 0<v<=8192 for v in reference):
        # Use the actual preview's logical coordinates for text font size and
        # position so the final video matches what the user arranged.
        w,h=map(int,reference)
    class Surface:
        def __init__(self):self.scene_obj=QGraphicsScene(0,0,w,h)
        def viewport(self):return self
        def width(self):return w
        def height(self):return h
    surface=Surface();readers={}
    acceleration=NativeAdjustmentCache(job['ffmpeg'],folder,
        enabled=composite and any(adjusted_clip(c) for c in main),fast=options.get('render_mode')=='fast')
    export_profile=profile_for_export(options,job.get("optical",False))
    use_cache=job.get("use_render_cache",True) and not job.get("_disable_dis")
    cache_dir=job.get("render_cache_dir")
    total_adjusted=sum(adjusted_clip(c) for c in main)
    cache_hits=0
    print(f"EXPORT_CACHE=0/{total_adjusted}",flush=True)
    def frame_for(item,t):
        uid=item['id']
        if uid not in readers:readers[uid]=FrameReader(job,item,t,fps,(W,H))
        return readers[uid].next()
    image_renderer=ImageOverlay(surface,video_provider=frame_for,render_size=(W,H))
    text_renderer=TextOverlay(surface);caption_renderer=CaptionRenderer(surface)
    # Composition onto opaque black never needs unpremultiplication. Qt's
    # premultiplied raster target avoids costly straight-alpha blending.
    # For a separate graphics pipe keep straight alpha, as FFmpeg expects.
    premul=QImage.Format.Format_ARGB32_Premultiplied
    opaque_format=QImage.Format.Format_RGB32
    graphics=QImage(W,H,premul if composite else QImage.Format.Format_RGBA8888)
    image=QImage(W,H,opaque_format) if composite else graphics
    src=QRectF(0,0,w,h);dst=QRectF(0,0,W,H)
    tracks=project.get('tracks',[]);order={tr['id']:len(tracks)-index for index,tr in enumerate(tracks)}
    def signature(scene):
        out=[]
        for it in scene.items():
            brush=it.brush().color().rgba() if hasattr(it,'brush') else 0
            key=it.pixmap().cacheKey() if hasattr(it,'pixmap') else 0
            out.append((id(it),it.x(),it.y(),it.scale(),it.rotation(),it.opacity(),it.zValue(),it.isVisible(),brush,key))
        return tuple(out)
    def painter_for(target):
        painter=QPainter(target)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        return painter
    adjuster=FrameAdjuster(enable_gpu=options["encoder"]=="auto")
    last_sig=None;main_idx=-1;main_reader=None;still=None
    reader_first_t=0.
    still_opaque=False;graphics_bounds=None
    static_transform=static_grade=None
    previous_main=previous_settings=previous_graphics=previous_rendered=None
    from core.adjustments import DEFAULT_VIDEO
    def identity(settings):
        return all(v==DEFAULT_VIDEO.get(k) for k,v in settings.items())
    def paint_graphics(painter):
        if graphics_bounds is not None:
            painter.drawImage(graphics_bounds,graphics,graphics_bounds)
    proc=spawn(cmd,stdin=subprocess.PIPE,cwd=folder if native_layered else None)
    try:
        for frame in range(math.ceil(duration_ms(project)*fps/1000)):
            t=frame*1000/fps
            if visual:
                texts=[i for k,i in visual if k=='text' and i['start']<=t<i['start']+i['duration']]
                overlays=[i for k,i in visual if k=='overlay' and i['start']<=t<i['start']+i['duration']]
                overlays=[{**i,'media_type':media_kind(i)} for i in overlays]
                active={i['id'] for i in overlays if i.get('media_type')=='video'}
                for uid in list(readers):
                    if uid not in active:readers.pop(uid).close()
                image_renderer.update(project,t,active=overlays,order=order)
                text_renderer.update(project,t,active=texts,order=order)
                caption_renderer.update(project,t,active=texts,order=order)
                sig=(tuple(i['id'] for i in texts),tuple(i['id'] for i in overlays),signature(surface.scene_obj))
                if sig!=last_sig:
                    graphics.fill(Qt.GlobalColor.transparent)
                    graphics_bounds=None
                    if texts or overlays:
                        painter=painter_for(graphics)
                        surface.scene_obj.render(painter,dst,src,Qt.AspectRatioMode.IgnoreAspectRatio);painter.end()
                        # Blend only the occupied graphics rectangle, with a
                        # small antialiasing margin. Captions rarely cover the
                        # entire HD frame, so don't composite millions of
                        # transparent pixels for every output frame.
                        bounds=surface.scene_obj.itemsBoundingRect()
                        x0=max(0,math.floor(bounds.left()*W/w)-2)
                        y0=max(0,math.floor(bounds.top()*H/h)-2)
                        x1=min(W,math.ceil(bounds.right()*W/w)+2)
                        y1=min(H,math.ceil(bounds.bottom()*H/h)+2)
                        if x1>x0 and y1>y0:graphics_bounds=QRectF(x0,y0,x1-x0,y1-y0)
                    last_sig=sig
            rendered=graphics
            if composite:
                # Same global timeline clock, including sub-frame cuts.
                target=max(0,main_idx)
                while target<len(main) and t>=main[target]['start']+main[target]['duration']:target+=1
                if target!=main_idx:
                    if main_reader:main_reader.close();main_reader=None
                    still=None;main_idx=target;still_opaque=False
                    previous_main=previous_settings=previous_graphics=previous_rendered=None
                    if main_idx<len(main):
                        c=main[main_idx];path=resolved_clip(c,strict=True)[0]
                        static_transform=constant_group(c,"video")
                        static_grade=constant_group(c,"adjustments")
                        reader_first_t=t
                        adjuster.reset(render_seed(c))
                        if Path(path).suffix.lower() in IMAGE_EXT:
                            still=QImage(path)
                            if still.isNull():raise ValueError('Could not read image: '+path)
                            still_opaque=not still.hasAlphaChannel()
                            still=still.convertToFormat(QImage.Format.Format_RGBA8888)
                            if still.width()>W or still.height()>H:
                                still=still.scaled(W,H,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
                        else:
                            info=lookup(make_spec(project,c,c["start"],export_profile),cache_dir) if use_cache else None
                            if info:
                                try:
                                    main_reader=CachedFrameReader(job,info)
                                    cache_hits+=1
                                    print(f"EXPORT_CACHE={cache_hits}/{total_adjusted}",flush=True)
                                except CacheReadError:
                                    main_reader=None
                            if main_reader is None:
                                main_reader=FrameReader(job,c,t,fps,(W,H),main=True,acceleration=acceleration,previous=main[main_idx-1] if main_idx else None)
                im=None;settings={};opaque=False
                if main_idx<len(main):
                    c=main[main_idx]
                    if still is not None:raw=still
                    else:
                        try:raw=main_reader.next_image()
                        except CacheReadError:
                            # Corrupt or evicted cache: use original media.
                            # Rebuild at the same first-frame clock, consuming
                            # the already exported frames (including grain/keyframes).
                            used=main_reader.used
                            main_reader.close()
                            cache_hits=max(0,cache_hits-1)
                            print(f"EXPORT_CACHE={cache_hits}/{total_adjusted}",flush=True)
                            print("Adjustment cache unreadable; rendering from original",file=sys.stderr,flush=True)
                            main_reader=FrameReader(job,c,reader_first_t,fps,(W,H),main=True,acceleration=acceleration,previous=main[main_idx-1] if main_idx else None)
                            adjuster.reset(render_seed(c))
                            for n in range(used):
                                skipped=main_reader.next_image()
                                if not main_reader.native_applied:
                                    adjuster.image(skipped,evaluate_group(c,"adjustments",
                                        max(0,reader_first_t+n*1000/fps-c["start"])))
                            raw=main_reader.next_image()
                    local=max(0,t-c['start'])
                    settings=static_transform if static_transform is not None else evaluate_group(c,'video',local)
                    if main_reader is not None and main_reader.native_applied:
                        im=raw
                    else:
                        adjustments=static_grade if static_grade is not None else evaluate_group(c,'adjustments',local)
                        im=adjuster.image(raw,adjustments)
                    opaque=still_opaque if still is not None else main_reader.opaque
                direct=(im is not None and not im.isNull() and opaque and identity(settings)
                        and im.width()==W and im.height()==H)
                if (previous_rendered is not None and im is previous_main and settings==previous_settings
                        and last_sig==previous_graphics):
                    # True duplicate: identical input image, transform and
                    # graphics. Still emit every frame at the requested FPS.
                    rendered=previous_rendered
                elif direct:
                    # With no transform, no letterboxing and opaque video,
                    # avoid a full QPainter render / fill for the main frame.
                    if graphics_bounds is None:rendered=im.convertToFormat(opaque_format)
                    else:
                        rendered=im.convertToFormat(opaque_format)
                        # Paint on a distinct destination, not the decoder frame.
                        painter=painter_for(rendered)
                        paint_graphics(painter);painter.end()
                else:
                    image.fill(Qt.GlobalColor.black)
                    painter=painter_for(image)
                    if im is not None and not im.isNull():
                        factor=min(W/im.width(),H/im.height())
                        iw,ih=im.width()*factor,im.height()*factor
                        painter.save()
                        painter.translate(W*(.5+settings.get('x',0)/100),H*(.5+settings.get('y',0)/100))
                        painter.rotate(settings.get('rotation',0))
                        painter.scale(settings.get('scale',100)/100,settings.get('scale',100)/100)
                        painter.setOpacity(max(0,min(1,settings.get('opacity',100)/100)))
                        painter.drawImage(QRectF(-iw/2,-ih/2,iw,ih),im)
                        painter.restore()
                    paint_graphics(painter);painter.end()
                    rendered=image
                previous_main,previous_settings,previous_graphics,previous_rendered=im,settings,last_sig,rendered
            bits=rendered.constBits()
            if hasattr(bits,'setsize'):bits.setsize(rendered.bytesPerLine()*H)
            proc.stdin.write(bits)
        proc.stdin.close()
        code=wait(proc)
        if code!=0 and native_layered:raise NativeRenderError("Native graphics pipe failed")
        return code
    except BrokenPipeError:
        kill(proc)
        if native_layered:raise NativeRenderError("Native graphics pipe closed")
        raise
    except BaseException:
        kill(proc);raise
    finally:
        if main_reader:main_reader.close()
        for r in readers.values():r.close()
        adjuster.close()

def main():
    job=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    outputs=job.get('outputs') or [{'mode':'video','path':job['output']}]
    for i,entry in enumerate(outputs,1):
        print(f'EXPORT_STAGE={i}/{len(outputs)}:{entry["mode"]}',flush=True)
        if entry['mode']=='audio':
            cmd=build_audio_command(job['project'],entry['path'],job['ffmpeg'],job['ffprobe'],job.get('options'))
            result=wait(spawn(cmd))
        else:result=render_video(job,entry['path'])
        if result!=0:return result
    return 0

if __name__=='__main__':
    signal.signal(signal.SIGTERM,cancel)
    try:sys.exit(main())
    finally:
        for p in list(CHILDREN):kill(p)
