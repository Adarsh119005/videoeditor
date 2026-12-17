"""Cancellable separate process exporting video and/or an independent audio mix."""
import json,math,os,signal,subprocess,sys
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
    buf=bytearray()
    while len(buf)<size:
        chunk=stream.read(size-len(buf))
        if not chunk:break
        buf.extend(chunk)
    return bytes(buf)

class FrameReader:
    """One streaming decoder per active clip; no full video frame cache."""
    def __init__(self,job,item,t,fps,canvas,main=False):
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
        # Do not discard alpha from transparent overlay video via interpolation.
        optical=job.get('optical') if main else False
        chain=video_chain(v,self.w,self.h,fps,speed,optical,length,False)
        scaler='lanczos' if job.get('options',{}).get('hq_scale') else 'bicubic'
        chain+=f',scale={self.w}:{self.h}:flags={scaler},setsar=1,tpad=stop_mode=clone:stop_duration=0.2'
        cmd=[job['ffmpeg'],'-hide_banner','-loglevel','error','-nostdin','-threads','2','-filter_threads','2',
             '-ss',str(start),'-t',str(length),'-i',path,'-map',f'0:{v["index"]}','-an','-vf',chain,
             '-t',str(remaining+.1),'-threads','1','-pix_fmt','rgba','-f','rawvideo','pipe:1']
        self.proc=spawn(cmd,stdout=subprocess.PIPE)
        self.last=None;self.done=False

    def next_image(self):
        from PySide6.QtGui import QImage
        if self.done:return self.last
        data=read_exact(self.proc.stdout,self.w*self.h*4)
        if len(data)!=self.w*self.h*4:
            code=wait(self.proc);self.done=True
            if code!=0 or self.last is None:
                raise RuntimeError('Video decoder did not produce a frame.')
            return self.last
        self.last=QImage(data,self.w,self.h,self.w*4,QImage.Format.Format_RGBA8888).copy()
        return self.last

    def next(self):
        from PySide6.QtGui import QPixmap
        return QPixmap.fromImage(self.next_image())

    def close(self):kill(self.proc)


def render_video(job,output):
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
    from widgets.preview_filter import ColourProcessor
    import numpy as np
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
    def adjusted(frame,settings):
        if not any(settings.values()):return frame
        result=frame.copy()
        bits=result.bits()
        if hasattr(bits,'setsize'):bits.setsize(result.sizeInBytes())
        rgba=np.frombuffer(bits,dtype=np.uint8,count=result.sizeInBytes()).reshape(result.height(),result.bytesPerLine())[:,:result.width()*4].reshape(result.height(),result.width(),4)
        colour.process(rgba,settings)
        return result
    colour=ColourProcessor()
    # Repeatable film grain for repeatable export, while preview remains live.
    colour.rng=np.random.default_rng(3401)
    last_sig=None;main_idx=-1;main_reader=None;still=None
    proc=spawn(cmd,stdin=subprocess.PIPE)
    try:
        for frame in range(math.ceil(duration_ms(project)*fps/1000)):
            t=frame*1000/fps
            texts=[i for k,i in visual if k=='text' and i['start']<=t<i['start']+i['duration']]
            overlays=[i for k,i in visual if k=='overlay' and i['start']<=t<i['start']+i['duration']]
            # Repair old overlay metadata on a render-only copy.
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
                painter=painter_for(graphics)
                surface.scene_obj.render(painter,dst,src,Qt.AspectRatioMode.IgnoreAspectRatio);painter.end()
                last_sig=sig
            if composite:
                image.fill(Qt.GlobalColor.black)
                # Seek monotonically by timeline frame, including non-frame-aligned cuts.
                target=main_idx
                if target<0:target=0
                while target<len(main) and t>=main[target]['start']+main[target]['duration']:target+=1
                if target!=main_idx:
                    if main_reader:main_reader.close();main_reader=None
                    still=None;main_idx=target
                    if main_idx<len(main):
                        c=main[main_idx];path=resolved_clip(c,strict=True)[0]
                        if Path(path).suffix.lower() in IMAGE_EXT:
                            still=QImage(path)
                            if still.isNull():raise ValueError('Could not read image: '+path)
                            still=still.convertToFormat(QImage.Format.Format_RGBA8888)
                            if still.width()>W or still.height()>H:
                                still=still.scaled(W,H,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
                        else:main_reader=FrameReader(job,c,t,fps,(W,H),main=True)
                painter=painter_for(image)
                if main_idx<len(main):
                    c=main[main_idx]
                    raw=still if still is not None else main_reader.next_image()
                    local=max(0,t-c['start'])
                    settings=evaluate_group(c,'video',local)
                    adjustments=evaluate_group(c,'adjustments',local)
                    im=adjusted(raw,adjustments)
                    if not im.isNull():
                        factor=min(W/im.width(),H/im.height())
                        iw,ih=im.width()*factor,im.height()*factor
                        painter.save()
                        painter.translate(W*(.5+settings.get('x',0)/100),H*(.5+settings.get('y',0)/100))
                        painter.rotate(settings.get('rotation',0))
                        painter.scale(settings.get('scale',100)/100,settings.get('scale',100)/100)
                        painter.setOpacity(max(0,min(1,settings.get('opacity',100)/100)))
                        painter.drawImage(QRectF(-iw/2,-ih/2,iw,ih),im)
                        painter.restore()
                painter.drawImage(dst,graphics);painter.end()
            bits=image.constBits()
            if hasattr(bits,'setsize'):bits.setsize(image.bytesPerLine()*H)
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
