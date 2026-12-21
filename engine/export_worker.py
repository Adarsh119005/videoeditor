"""Cancellable separate process exporting video and/or an independent audio mix."""
import json,math,os,signal,subprocess,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.export_video import (build_command,build_audio_command,duration_ms,layers,
                                 overlay_size,graphics_size,normalized_options,probe,video_chain,needs_composite)

from core.editing import clip_duration,clip_speed
from core.background import resolved_clip
from core.keyframes import evaluate_group
from core.media import IMAGE_EXT,media_kind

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
    def __init__(self,job,item,t,fps,canvas,main=False,acceleration=None):
        from fractions import Fraction
        speed=clip_speed(item)
        if main:
            path,mi,mo=resolved_clip(item,strict=True)
            source_in=mi;source_length=mo-mi
            remaining=max(.001,(item['duration']-(t-item['start']))/1000)
        else:
            path=item['path'];source_in=item.get('source_in',0);source_length=item['duration']*speed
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
        optical=job.get('optical') if main else False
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
        native=acceleration.filter_for(item) if main and acceleration and self.opaque else None
        # A native grade runs in this sequential decoder (not a giant graph
        # opening every source video simultaneously on a low-memory laptop).
        self.native_applied=bool(native)
        self.cwd=str(acceleration.directory) if native else None
        self.cmd0=[job['ffmpeg'],'-hide_banner','-loglevel','error','-nostdin','-threads','2','-filter_threads','2',
             '-ss',str(start),'-t',str(length),'-i',str(Path(path).resolve()),'-map',f'0:{v["index"]}','-an']
        self.cmd1=['-t',str(remaining+.1),'-threads','1','-pix_fmt','rgba','-f','rawvideo','pipe:1']
        self.plain_chain=base+tail
        used=base+(","+native if native else "")+tail
        self.proc=spawn(self.cmd0+['-vf',used]+self.cmd1,stdout=subprocess.PIPE,
                        cwd=self.cwd)
        self.last=None;self.last_bytes=None;self.done=False

    def next_image(self):
        from PySide6.QtGui import QImage
        if self.done:return self.last
        size=self.w*self.h*4
        data=read_exact(self.proc.stdout,size)
        if len(data)!=size:
            code=wait(self.proc)
            if self.native_applied and self.last is None:
                # Older FFmpeg builds may list a filter but refuse the
                # requested pixel format. Restart before emitting any frames
                # with the exact, tiled CPU path; never lose the adjustments.
                print("Native adjustment unavailable; using CPU adjustment renderer",file=sys.stderr,flush=True)
                self.native_applied=False
                self.proc=spawn(self.cmd0+['-vf',self.plain_chain]+self.cmd1,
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
        return QPixmap.fromImage(self.next_image())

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


def render_video(job,output):
    with tempfile.TemporaryDirectory(prefix="videoeditor-export-") as folder:
        return _render_video(job,output,folder)


def _render_video(job,output,folder):
    project=job['project'];options=normalized_options(job.get('options'));fps=options['fps']
    # Use the exact global frame clock for edited clips and sub-frame cuts.
    # Pure frame-aligned clips still use the faster native FFmpeg pipeline.
    boundaries=[];position=0
    main=[]
    for c in project.get('clips',[]):
        length=clip_duration(c)
        main.append({**c,'start':position,'duration':length})
        position+=length;boundaries.append(position)
    composite=(needs_composite(project) or any(t*fps%1000 for t in boundaries[:-1])
               or (len(main)>4 and options['resolution']<=1080))
    cmd=build_command(project,output,job['ffmpeg'],job['ffprobe'],job.get('optical'),options,composite=composite)
    visual=[(k,i) for k,i in layers(project) if k in ('text','overlay')]
    if not visual and not composite:return wait(spawn(cmd))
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
        enabled=composite and any(adjusted_clip(c) for c in main))
    export_profile=profile_for_export(options,job.get("optical",False))
    use_cache=job.get("use_render_cache",True)
    cache_dir=job.get("render_cache_dir")
    total_adjusted=sum(adjusted_clip(c) for c in main)
    cache_hits=0
    print(f"EXPORT_CACHE=0/{total_adjusted}",flush=True)
    def frame_for(item,t):
        uid=item['id']
        if uid not in readers:readers[uid]=FrameReader(job,item,t,fps,(W,H))
        return readers[uid].next()
    image_renderer=ImageOverlay(surface,video_provider=frame_for)
    text_renderer=TextOverlay(surface);caption_renderer=CaptionRenderer(surface)
    graphics=QImage(W,H,QImage.Format.Format_RGBA8888)
    image=QImage(W,H,QImage.Format.Format_RGBA8888) if composite else graphics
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
    adjuster=FrameAdjuster()
    last_sig=None;main_idx=-1;main_reader=None;still=None
    reader_first_t=0.
    still_opaque=False;graphics_bounds=None
    from core.adjustments import DEFAULT_VIDEO
    def identity(settings):
        return all(v==DEFAULT_VIDEO.get(k) for k,v in settings.items())
    def paint_graphics(painter):
        if graphics_bounds is not None:
            painter.drawImage(graphics_bounds,graphics,graphics_bounds)
    proc=spawn(cmd,stdin=subprocess.PIPE)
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
                caption_renderer.update(project,t,active=texts)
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
                    if main_idx<len(main):
                        c=main[main_idx];path=resolved_clip(c,strict=True)[0]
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
                                main_reader=FrameReader(job,c,t,fps,(W,H),main=True,acceleration=acceleration)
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
                            main_reader=FrameReader(job,c,reader_first_t,fps,(W,H),main=True,acceleration=acceleration)
                            adjuster.reset(render_seed(c))
                            for n in range(used):
                                skipped=main_reader.next_image()
                                if not main_reader.native_applied:
                                    adjuster.image(skipped,evaluate_group(c,"adjustments",
                                        max(0,reader_first_t+n*1000/fps-c["start"])))
                            raw=main_reader.next_image()
                    local=max(0,t-c['start'])
                    settings=evaluate_group(c,'video',local)
                    adjustments=evaluate_group(c,'adjustments',local)
                    im=raw if (main_reader is not None and main_reader.native_applied) else adjuster.image(raw,adjustments)
                    opaque=still_opaque if still is not None else main_reader.opaque
                direct=(im is not None and not im.isNull() and opaque and identity(settings)
                        and im.width()==W and im.height()==H)
                if direct:
                    # With no transform, no letterboxing and opaque video,
                    # avoid a full QPainter render / fill for the main frame.
                    if graphics_bounds is None:rendered=im
                    else:
                        rendered=im.copy()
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
            bits=rendered.constBits()
            if hasattr(bits,'setsize'):bits.setsize(rendered.bytesPerLine()*H)
            proc.stdin.write(bits)
        proc.stdin.close()
        return wait(proc)
    except BaseException:
        kill(proc);raise
    finally:
        if main_reader:main_reader.close()
        for r in readers.values():r.close()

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
