"""Separate low-priority process creating a lossless adjusted clip.

Cooperative pause stops feeding the decoder/encoder pipes, allowing their
bounded buffers to drain; resuming continues at the very same frame.
"""
import json,os,shutil,sys,tempfile,time,signal,uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.render_cache import (CACHE_VERSION,paths,MIN_FREE_BYTES,render_seed,_identity)
from core.background import resolved_clip
from core.keyframes import evaluate_group
from engine.export_worker import FrameReader,spawn,wait,kill,CHILDREN,cancel
from engine.export_acceleration import NativeAdjustmentCache,FrameAdjuster


class Cancelled(Exception):pass


def priority():
    try:
        if os.name=="nt":
            import ctypes
            kernel=ctypes.windll.kernel32
            kernel.SetPriorityClass(kernel.GetCurrentProcess(),0x00004000)
        else:os.nice(10)
    except (OSError,AttributeError):pass


def control(folder,state):
    if (folder/"cancel").exists():raise Cancelled()
    if (folder/"pause").exists():
        if not state[0]:
            print("CACHE_STATE=paused",flush=True);state[0]=True
        while (folder/"pause").exists():
            if (folder/"cancel").exists():raise Cancelled()
            time.sleep(.10)
    if state[0]:
        print("CACHE_STATE=rendering",flush=True);state[0]=False


def encoder_command(job,reader,out,frames,fps,lossless_rgb=True):
    cmd=[job["ffmpeg"],"-hide_banner","-loglevel","error","-nostdin","-y",
         "-f","rawvideo","-pixel_format","rgba","-video_size",f"{reader.w}x{reader.h}",
         "-framerate",str(fps),"-i","pipe:0","-an","-frames:v",str(frames)]
    if reader.opaque and lossless_rgb:
        # Lossless RGB, not a low-res proxy and not another lossy YUV encode.
        cmd += ["-c:v","libx264rgb","-crf","0","-preset","ultrafast",
                "-pix_fmt","rgb24","-threads","1","-g",str(max(1,fps*2))]
    else:
        # FFV1 preserves alpha too (e.g. transparent background removals).
        cmd += ["-c:v","ffv1","-level","3","-coder","1","-context","0",
                "-pix_fmt","bgra","-threads","1","-g","1"]
    return cmd+["-f","matroska",str(out)]


def _validate_source(spec):
    path,_,_=resolved_clip(spec["clip"],strict=True)
    if list(_identity(path))!=spec["source_stamp"]:
        raise ValueError("Source media changed; render again.")


def render(job):
    spec=job["spec"];clip=spec["clip"];p=spec["profile"];fps=p["fps"]
    first=spec["first_frame"];frames=spec["frames"]
    directory=Path(job["directory"]);directory.mkdir(parents=True,exist_ok=True)
    folder=Path(job["control"])
    final,meta=paths(spec["key"],directory)
    token=str(job.get("token") or uuid.uuid4().hex)
    if len(token)!=32 or any(c not in "0123456789abcdef" for c in token):
        raise ValueError("Invalid render job token")
    partial=directory/(spec["key"]+".tmp."+token+".mkv")
    temp_meta=directory/(spec["key"]+".tmp."+token+".json")
    reader=encoder=None
    state=[False]
    budget=int(job["max_bytes"])
    # Same code and identical render profile as normal export. Use original
    # timeline timestamps so animated adjustments and non-frame-aligned cuts
    # are identical irrespective of prerender order.
    render_job={"ffmpeg":job["ffmpeg"],"ffprobe":job["ffprobe"],
                "options":p,"optical":p["optical"]}
    _validate_source(spec)
    try:
        if budget<=0:raise ValueError("Adjustment cache storage limit reached.")
        control(folder,state)
        with tempfile.TemporaryDirectory(prefix="videoeditor-cache-filter-") as filters:
            accel=NativeAdjustmentCache(job["ffmpeg"],filters)
            import subprocess
            encs=subprocess.run([job["ffmpeg"],"-hide_banner","-encoders"],capture_output=True,
                                text=True,timeout=12,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).stdout
            rgb_supported=" libx264rgb " in encs
            reader=FrameReader(render_job,clip,first*1000/fps,fps,spec["canvas"],
                               main=True,acceleration=accel)
            encoder=spawn(encoder_command(job,reader,partial,frames,fps,rgb_supported),
                          stdin=subprocess.PIPE)
            adjuster=FrameAdjuster();adjuster.reset(render_seed(clip))
            report_at=0.
            print(f"CACHE_PROGRESS=0/{frames}",flush=True)
            for i in range(frames):
                control(folder,state)
                frame=reader.next_image()
                # If an older FFmpeg rejected the native filter, FrameReader
                # restarts ungraded and the regular accurate renderer takes over.
                if reader.native_applied:im=frame
                else:
                    t=(first+i)*1000/fps
                    im=adjuster.image(frame,evaluate_group(clip,"adjustments",max(0,t-spec["start"])))
                bits=im.constBits()
                if hasattr(bits,"setsize"):bits.setsize(im.sizeInBytes())
                encoder.stdin.write(bits)
                now=time.monotonic()
                if now>=report_at or i+1==frames:
                    report_at=now+.35
                    print(f"CACHE_PROGRESS={i+1}/{frames}",flush=True)
                    if ((partial.exists() and partial.stat().st_size>budget)
                            or shutil.disk_usage(directory).free<MIN_FREE_BYTES):
                        raise ValueError("Adjustment cache storage limit reached.")
            control(folder,state)
            encoder.stdin.close()
            if wait(encoder)!=0:raise RuntimeError("Lossless cache encoding failed")
            encoder=None
            control(folder,state)
            _validate_source(spec)
            size=partial.stat().st_size
            if not size or size>budget or shutil.disk_usage(directory).free<MIN_FREE_BYTES:
                raise ValueError("Adjustment cache storage limit reached.")
            info={"version":CACHE_VERSION,"key":spec["key"],"width":reader.w,
                  "height":reader.h,"frames":frames,"fps":fps,
                  "opaque":reader.opaque,"bytes":size,"lossless":True}
            # Publish video followed by its metadata. A half-written entry
            # cannot pass lookup; no source media is ever written.
            temp_meta.write_text(json.dumps(info),encoding="utf-8")
            os.replace(partial,final)
            os.replace(temp_meta,meta)
            print("CACHE_READY="+spec["key"],flush=True)
            return 0
    except Cancelled:
        print("CACHE_CANCELLED",flush=True)
        return 130
    finally:
        if reader:reader.close()
        kill(encoder)
        for file in (partial,temp_meta):
            try:file.unlink(missing_ok=True)
            except OSError:pass


def main():
    priority()
    signal.signal(signal.SIGTERM,cancel)
    job=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:return render(job)
    except Exception as exc:
        print("CACHE_ERROR="+str(exc),flush=True)
        return 1
    finally:
        for proc in list(CHILDREN):kill(proc)

if __name__=="__main__":sys.exit(main())
