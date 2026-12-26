"""Optional neural subject reveal. Freeze produces editable PNG layers;
moving reveal composites a short MP4 so Windows/Qt does not lose video alpha.
Only caller-provided frames are used. Reuses editor's rembg models.
"""
from pathlib import Path
import json,math,os,signal,subprocess,sys
os.environ.setdefault("OMP_NUM_THREADS","2")
os.environ.setdefault("OPENBLAS_NUM_THREADS","2")
os.environ.setdefault("MKL_NUM_THREADS","2")
import numpy as np
from PIL import Image,ImageDraw,ImageFont,ImageEnhance,ImageOps
from functools import lru_cache
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.auto_edit import canvas_size
from engine.background_worker import AutoMask,read_exact


def framing(w,h,fill):
    if fill:
        return f"scale={w}:{h}:force_original_aspect_ratio=increase,setsar=1,crop={w}:{h}"
    return f"scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"

@lru_cache(maxsize=2)
def load_backdrop(path,size):
    with Image.open(path) as src:return ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"),size,method=Image.Resampling.LANCZOS)

def background(im,kind,image_path=""):
    if kind=="image":return load_backdrop(image_path,im.size).copy()
    if kind=="solid":return Image.new("RGB",im.size,"#15151a")
    if kind=="dark":return ImageEnhance.Brightness(im).enhance(.42)
    return im.copy()

def valid_mask(mask):
    a=np.asarray(mask,np.uint8)
    coverage=float((a>120).mean())
    if coverage<.012 or coverage>.985:raise RuntimeError("AI could not reliably separate the character from this shot. Try a clearer source or another model.")
    return a

def foreground(im,mask):
    rgba=im.convert("RGBA");rgba.putalpha(Image.fromarray(np.asarray(mask,np.uint8),"L"));return rgba

def title_layer(size,title,mood):
    w,h=size
    root=Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"
    paths=[str(root/"impact.ttf"),str(root/"arialbd.ttf"),"/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf","DejaVuSans-Bold.ttf"]
    font=None
    for font_size in range(max(30,round(w*.23)),max(14,round(w*.035)),-3):
        for path in paths:
            try:font=ImageFont.truetype(path,font_size);break
            except OSError:continue
        if font is None:font=ImageFont.load_default()
        b=font.getbbox(title,stroke_width=1)
        if b[2]-b[0]<=w*.94:break
    layer=Image.new("RGBA",size,(0,0,0,0))
    draw=ImageDraw.Draw(layer);b=draw.textbbox((0,0),title,font=font,stroke_width=1)
    x=(w-(b[2]-b[0]))/2-b[0]
    y=h*.40-(b[3]-b[1])/2-b[1]
    color="#FFFFFF" if mood!="fight" else "#F5EFE7"
    draw.text((x,y),title,font=font,fill=color,stroke_width=max(1,round(w/600)),stroke_fill="#18151B")
    return layer

def composite_frame(im,mask,title,backdrop,image_path=""):
    """Order: background → typography → original subject (true matte)."""
    base=Image.alpha_composite(background(im,backdrop,image_path).convert("RGBA"),title)
    return Image.alpha_composite(base,foreground(im,mask)).convert("RGB")

def result(folder,base,fg=None):
    out={"base":str(base)}
    if fg:out["foreground"]=str(fg)
    (folder/"reveal_result.json").write_text(json.dumps(out),encoding="utf8")

def freeze(job,masker,folder):
    w,h=canvas_size(job["ratio"],720)
    frame=folder/"source_frame.png"
    mid=(int(job["source_in"])+int(job["source_out"]))/2000
    subprocess.run([job["ffmpeg"],"-hide_banner","-loglevel","error","-nostdin","-y","-threads","1","-ss",str(mid),
                    "-i",job["source"],"-map","0:v:0","-an","-vf",framing(w,h,job["fill"]),
                    "-frames:v","1","-threads","1",str(frame)],check=True)
    with Image.open(frame) as src:im=src.convert("RGB")
    matte=valid_mask(masker.mask(np.asarray(im)))
    base=folder/"reveal_base.png";fg=folder/"reveal_foreground.png"
    background(im,job["backdrop"],job.get("bg_image","")).save(base)
    foreground(im,matte).save(fg)
    frame.unlink(missing_ok=True)
    result(folder,base,fg)

def motion(job,masker,folder):
    # CPU-first low-resolution 15-fps reveal; final project remains 30 fps.
    # A single decoder/encoder, no raw frame accumulation.
    w,h=canvas_size(job["ratio"],540);fps=15
    output=folder/"moving_reveal.mp4"
    seconds=job["duration"]/1000
    total=max(1,math.ceil(seconds*fps));speed=float(job["speed"])
    ff=job["ffmpeg"]
    decode=[ff,"-hide_banner","-loglevel","error","-nostdin","-threads","1","-ss",str(job["source_in"]/1000),
            "-t",str((job["source_out"]-job["source_in"])/1000),"-i",job["source"],"-map","0:v:0","-an",
            "-filter_threads","1","-vf",f"setpts=(PTS-STARTPTS)/{speed:.12g},fps={fps},{framing(w,h,job['fill'])}",
            "-threads","1","-pix_fmt","rgb24","-f","rawvideo","pipe:1"]
    encode=[ff,"-hide_banner","-loglevel","error","-nostdin","-y","-f","rawvideo","-pixel_format","rgb24",
            "-video_size",f"{w}x{h}","-framerate",str(fps),"-i","pipe:0","-an","-c:v","libx264","-preset","ultrafast",
            "-crf","17","-threads","2","-pix_fmt","yuv420p","-movflags","+faststart",str(output)]
    title=title_layer((w,h),job["title"],job["mood"])
    dec=enc=None;last=None;n=0;good=0
    try:
        dec=subprocess.Popen(decode,stdout=subprocess.PIPE)
        enc=subprocess.Popen(encode,stdin=subprocess.PIPE)
        for i in range(total):
            raw=read_exact(dec.stdout,w*h*3)
            if raw is None:break
            im=Image.frombytes("RGB",(w,h),bytes(raw))
            mask=masker.mask(np.asarray(im))
            coverage=float((np.asarray(mask)>120).mean())
            if .012<=coverage<=.985:good+=1
            last=composite_frame(im,mask,title,job["backdrop"],job.get("bg_image","")).tobytes()
            enc.stdin.write(last);n+=1
        if last is None or good<max(1,n//2):raise RuntimeError("AI could not track the character reliably.")
        while n<total:enc.stdin.write(last);n+=1
        enc.stdin.close()
        if enc.wait()!=0:raise RuntimeError("Could not encode the moving reveal.")
        if not output.is_file() or output.stat().st_size==0:raise RuntimeError("Moving reveal output missing.")
    finally:
        for p in (dec,enc):
            if p is not None and p.poll() is None:p.kill();p.wait()
    result(folder,output)

def main():
    job=json.loads(Path(sys.argv[1]).read_text(encoding="utf8"))
    folder=Path(job["folder"]);folder.mkdir(exist_ok=True,parents=True)
    if job["mode"] not in ("freeze","motion"):raise ValueError("Invalid reveal mode")
    model=job.get("model","u2netp")
    masker=AutoMask(dict(model=model,image=job["mode"]=="freeze",mask_quality="turbo",
                         sensitivity=60 if model=="isnet-anime" else 50,feather=1,stabilize=True))
    (freeze if job["mode"]=="freeze" else motion)(job,masker,folder)

if __name__=="__main__":
    def cancel(*_):raise InterruptedError("Cancelled")
    signal.signal(signal.SIGTERM,cancel)
    try:main()
    except Exception as e:print(str(e),file=sys.stderr,flush=True);sys.exit(1)
