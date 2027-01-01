"""Render static Qt graphics only at their actual change points.

Output is a temporary lossless PNG sequence with CFR-aligned durations.
No source files or project data are changed. Continuous animation and
video overlays deliberately use the existing per-frame compositor.
"""
from bisect import bisect_right
from pathlib import Path
import math
from core.media import media_kind
from core.editing import duration

def event_frames(project,visual,fps):
    total=math.ceil(duration(project)*fps/1000)
    def frame(ms):return max(0,min(total,math.ceil(float(ms)*fps/1000-1e-9)))
    events={0,total}
    for kind,item in visual:
        if any(frames for group in item.get("keyframes",{}).values() for frames in group.values()):return None
        if kind=="overlay" and media_kind(item)!="image":return None
        if kind=="text" and not item.get("auto_caption"):
            style=item.get("style",{})
            if any(style.get(key,"None") not in ("None",None,"") for key in ("animation_in","animation_out","animation_loop")):
                return None
        if kind=="text" and item.get("auto_caption"):
            anim=item.get("style",{}).get("caption_animation","highlight")
            if anim not in ("highlight","karaoke","none"):return None
            if anim!="none":
                for word in item.get("words",[]):
                    events.add(frame(item["start"]+word["start"]))
                    events.add(frame(item["start"]+word["end"]))
        events.add(frame(item["start"]))
        events.add(frame(item["start"]+item["duration"]))
    # On extremely dense tracks the PNG preparation is not worthwhile.
    if total<3*fps or len(events)>2500 or len(events)>total*.7+2:return None
    return sorted(events)

class SparseGraphics:
    def __init__(self,directory,frames,fps,total):
        self.directory=Path(directory);self.frames=frames;self.fps=fps;self.total=total
        self.starts=[f for f,_ in frames]
    def manifest(self,start=0,end=None,name="graphics"):
        end=self.total if end is None else end
        if not 0<=start<end<=self.total:raise ValueError("Invalid graphics range")
        index=max(0,bisect_right(self.starts,start)-1)
        points=[(start,self.frames[index][1])]
        points.extend((t,file) for t,file in self.frames[index+1:] if t<end)
        out=self.directory/(name+".ffconcat")
        rows=["ffconcat version 1.0"]
        for j,(t,file) in enumerate(points):
            after=points[j+1][0] if j+1<len(points) else end
            rows.extend((f"file {file}",f"option framerate {self.fps}",f"duration {(after-t)/self.fps:.12f}"))
        # An endpoint sample gives fps enough information to hold the last
        # real image for its complete specified duration.
        rows.extend((f"file {points[-1][1]}",f"option framerate {self.fps}"))
        out.write_text("\n".join(rows)+"\n",encoding="ascii")
        return out

_APP=None

def prepare(job,visual,options,folder):
    global _APP
    if not visual:return None
    project=job["project"];fps=options["fps"]
    events=event_frames(project,visual,fps)
    if events is None:return None
    from engine.export_video import graphics_size,overlay_size
    from PySide6.QtWidgets import QApplication,QGraphicsScene
    from PySide6.QtCore import QRectF,Qt
    from PySide6.QtGui import QImage,QPainter,QFontDatabase
    from widgets.text_overlay import TextOverlay
    from widgets.caption_renderer import CaptionRenderer
    from widgets.image_overlay import ImageOverlay
    _APP=QApplication.instance() or QApplication([])
    for path in job.get("fonts",[]):QFontDatabase.addApplicationFont(path)
    w,h=overlay_size(project,options);W,H=graphics_size(project,options)
    ref=job.get("preview_size")
    if isinstance(ref,(tuple,list)) and len(ref)==2 and all(isinstance(v,(float,int)) and 0<v<=8192 for v in ref):
        w,h=map(int,ref)
    class Surface:
        def __init__(self):self.scene_obj=QGraphicsScene(0,0,w,h)
        def viewport(self):return self
        def width(self):return w
        def height(self):return h
    surface=Surface()
    image_renderer=ImageOverlay(surface,render_size=(W,H))
    text_renderer=TextOverlay(surface);caption_renderer=CaptionRenderer(surface)
    order={tr["id"]:len(project.get("tracks",[]))-i for i,tr in enumerate(project.get("tracks",[]))}
    directory=Path(folder)/"sparse_graphics";directory.mkdir(exist_ok=True)
    files=[];blank=None
    canvas=QImage(W,H,QImage.Format.Format_RGBA8888)
    src=QRectF(0,0,w,h);dst=QRectF(0,0,W,H)
    import shutil
    for i,frame in enumerate(events[:-1]):
        # Same global sample clock as export_worker.
        t=frame*1000/fps
        texts=[item for k,item in visual if k=="text" and item["start"]<=t<item["start"]+item["duration"]]
        overlays=[{**item,"media_type":"image"} for k,item in visual if k=="overlay" and item["start"]<=t<item["start"]+item["duration"]]
        image_renderer.update(project,t,active=overlays,order=order)
        text_renderer.update(project,t,active=texts,order=order)
        caption_renderer.update(project,t,active=texts,order=order)
        if not texts and not overlays and blank:
            files.append((frame,blank));continue
        canvas.fill(Qt.GlobalColor.transparent)
        painter=QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        surface.scene_obj.render(painter,dst,src,Qt.AspectRatioMode.IgnoreAspectRatio);painter.end()
        file=f"frame_{i:06d}.png"
        if not canvas.save(str(directory/file),"PNG",80):raise RuntimeError("Could not write graphics cache")
        if not texts and not overlays:blank=file
        files.append((frame,file))
        if i%20==0 and shutil.disk_usage(directory).free<256*1024**2:
            raise OSError("Insufficient temporary disk space")
    return SparseGraphics(directory,files,fps,events[-1])
