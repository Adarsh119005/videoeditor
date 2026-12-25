"""Hardware encoder selection. Test the actual encoder, not just its presence.

Keep the user's codec, resolution, FPS and bitrate. Hardware is optional;
CPU uses the existing fast preset. No changes to preview or source files.
"""
import subprocess
import os
from engine.export_video import CODECS, output_size, video_bitrate

GPU_NAMES={"qsv":"Intel Quick Sync","nvenc":"NVIDIA NVENC","amf":"AMD AMF"}

def cpu_threads():
    """Keep workers bounded, while using available logical CPU cores."""
    return max(1,min(4,os.cpu_count() or 2))

def encoder_args(options,rate,encoder=None):
    codec=options["codec"]
    name=encoder or CODECS[codec]
    if name==CODECS[codec]:
        args=["-c:v",name,"-preset","ultrafast","-threads",str(cpu_threads())]
        if codec=="h265":args+=["-x265-params",f"pools={cpu_threads()}:frame-threads=2"]
        pix="yuv420p"
    elif name.endswith("_qsv"):
        args=["-c:v",name,"-preset","veryfast","-async_depth","4"]
        pix="nv12"
    elif name.endswith("_nvenc"):
        args=["-c:v",name,"-preset","p1"]
        pix="yuv420p"
    elif name.endswith("_amf"):
        args=["-c:v",name,"-quality","speed"]
        pix="nv12"
    else:raise ValueError("Unknown hardware encoder")
    return args+["-b:v",f"{rate}k","-maxrate",f"{round(rate*1.4)}k",
                 "-bufsize",f"{rate*2}k","-pix_fmt",pix]

def choose_encoder(ffmpeg,project,options):
    if options["encoder"]=="cpu":return None,"CPU (fast)"
    flags=getattr(subprocess,"CREATE_NO_WINDOW",0)
    try:
        result=subprocess.run([ffmpeg,"-hide_banner","-encoders"],capture_output=True,
                              text=True,timeout=6,creationflags=flags)
    except (OSError,subprocess.SubprocessError):
        return None,"CPU (fast)"
    # Intel first for integrated GPUs; the list is only a capability hint.
    family="h264" if options["codec"]=="h264" else "hevc"
    w,h=output_size(project,options);fps=options["fps"];rate=video_bitrate(project,options)
    for suffix in ("qsv","nvenc","amf"):
        name=family+"_"+suffix
        if (" "+name+" ") not in result.stdout:continue
        trial=[ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-f","lavfi",
               "-i",f"color=black:s={w}x{h}:r={fps}","-frames:v","4","-an","-filter_threads","2"]
        trial+=encoder_args(options,rate,name)+["-f","null","-"]
        try:
            p=subprocess.run(trial,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             timeout=10,creationflags=flags)
            if p.returncode==0:return name,GPU_NAMES[suffix]
        except (OSError,subprocess.SubprocessError):pass
    return None,"CPU (hardware unavailable)"
