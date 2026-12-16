"""Separate process: reuse the preview's Qt graphics renderers."""
import json, math, os, subprocess, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.export_video import build_command, duration_ms, layers, overlay_size, SIZES

def main():
    job=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); project=job['project']
    cmd=build_command(project,job['output'],job['ffmpeg'],job['ffprobe'],job['optical'])
    if not any(k in ('text','overlay') for k,i in layers(project)):
        return subprocess.call(cmd)
    # 'offscreen' has no real font database on Windows -> text turns into dots/boxes.
    # The 'windows' platform loads system fonts; nothing is shown on screen since we only render to QImage.
    os.environ['QT_QPA_PLATFORM']='windows' if os.name=='nt' else 'offscreen'
    from PySide6.QtWidgets import QApplication,QGraphicsScene
    from PySide6.QtCore import QRectF,Qt
    from PySide6.QtGui import QImage,QPainter,QFontDatabase
    from widgets.text_overlay import TextOverlay
    from widgets.caption_renderer import CaptionRenderer
    from widgets.image_overlay import ImageOverlay
    app=QApplication([])
    for path in job.get('fonts',[]):
        if QFontDatabase.addApplicationFont(path)==-1: print('Could not load font:',path,file=sys.stderr)
    w,h=overlay_size(project)              # layout space used by the preview/text styles
    W,H=SIZES.get(project.get('aspect_ratio'),(1920,1080))  # real output resolution
    class Surface:
        def __init__(self): self.scene_obj=QGraphicsScene(0,0,w,h)
        def viewport(self): return self
        def width(self): return w
        def height(self): return h
    surface=Surface(); renderers=[ImageOverlay(surface),TextOverlay(surface),CaptionRenderer(surface)]
    image=QImage(W,H,QImage.Format.Format_RGBA8888); src=QRectF(0,0,w,h); dst=QRectF(0,0,W,H)
    def signature(scene):
        out=[]
        for it in scene.items():
            brush=it.brush().color().rgba() if hasattr(it,'brush') else 0
            out.append((id(it),it.x(),it.y(),it.scale(),it.rotation(),it.opacity(),it.zValue(),it.isVisible(),brush))
        return tuple(out)
    last_sig=None
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    try:
        for frame in range(math.ceil(duration_ms(project)*60/1000)):
            t=frame*1000/60
            for renderer in renderers: renderer.update(project,t)
            sig=signature(surface.scene_obj)
            if sig!=last_sig:   # re-render only when something visibly changed
                image.fill(Qt.GlobalColor.transparent)
                painter=QPainter(image)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                surface.scene_obj.render(painter,dst,src); painter.end()  # vector text scaled to full HD
                last_sig=sig
            proc.stdin.write(image.constBits())
        proc.stdin.close(); return proc.wait()
    except BaseException:
        proc.kill(); proc.wait(); raise

if __name__=='__main__': sys.exit(main())
