"""List/select audio streams without requiring optional imageio."""
import os,json,shutil,subprocess,re
from functools import lru_cache

@lru_cache(maxsize=64)
def list_tracks(path):
    flags=0x08000000 if os.name=="nt" else 0
    try:
        ffprobe=shutil.which("ffprobe")
        if ffprobe:
            p=subprocess.run([ffprobe,"-v","error","-select_streams","a","-show_streams","-of","json",path],capture_output=True,text=True,encoding="utf-8",errors="replace",creationflags=flags,timeout=10)
            if p.returncode==0:
                streams=json.loads(p.stdout).get("streams",[])
                return [f"Track {n}"+(" ("+s.get("tags",{}).get("language")+")" if s.get("tags",{}).get("language") not in (None,"und") else "") for n,s in enumerate(streams,1)]
        ffmpeg=shutil.which("ffmpeg")
        if not ffmpeg:
            import imageio_ffmpeg
            ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
        r=subprocess.run([ffmpeg,"-hide_banner","-i",path],capture_output=True,text=True,encoding="utf-8",errors="ignore",creationflags=flags,timeout=10)
        found=re.findall(r"Stream #\d+:\d+(?:\[\w+\])?(?:\((\w+)\))?[^:]*: Audio:",r.stderr)
        return [f"Track {n}"+(f" ({lang})" if lang and lang!="und" else "") for n,lang in enumerate(found,1)]
    except (OSError, subprocess.SubprocessError,ImportError,ValueError):
        return []

def set_track(player,index):
    if 0<=index<len(player.audioTracks()) and player.activeAudioTrack()!=index:
        player.setActiveAudioTrack(index)
