"""Streaming AI upscaling for the separate Home tool.

The neural CPU child processes a frame at a time; the portable Vulkan tool
processes a bounded batch. No frame directory grows with video length.
"""
from __future__ import annotations

from fractions import Fraction
from collections import deque
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from engine.upscaler import Cancelled, NO_WINDOW, THREADS, content_size, target_size, ffmpeg_path

AI_MODES = {
    "ai_lite": "AI Lite · FSRCNN-small (Low RAM)",
    "ai_fast": "AI Fast · FSRCNN (CPU)",
    "ai_quality": "AI Quality · EDSR (CPU)",
    "ai_anime": "AI Anime · Real-ESRGAN (Vulkan)",
    "ai_general": "AI Realistic · Real-ESRGAN (Vulkan)",
}
NCNN_MODES = {"ai_anime", "ai_general"}
APP_AI = Path.home() / "VideoEditor" / "UpscaleAI"


def cpu_ai_python():
    venv = APP_AI / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(venv) if venv.is_file() else sys.executable


def default_ncnn():
    name = "realesrgan-ncnn-vulkan.exe" if os.name == "nt" else "realesrgan-ncnn-vulkan"
    for path in (APP_AI / name, Path(__file__).resolve().parents[1] / "tools" / name):
        if path.is_file():
            return str(path)
    return shutil.which(name) or ""


def ai_geometry(info, level, mode):
    """Choose learned 2x/3x/4x scale and cap intermediate size at 4K.
    Very large source frames may be pre-resized to bound RAM and runtime.
    """
    cw,ch = content_size(info,level)
    display_w,display_h=info.width*info.sar,info.height
    if info.rotation % 180:
        display_w,display_h=display_h,display_w
    required=max(cw/max(1,display_w),ch/max(1,display_h))
    if mode=="ai_lite":
        # 540p/960px maximum neural input, native 2x, then final FFmpeg resize.
        # This sacrifices source detail on higher-resolution input.
        ratio=min(1.0,540/min(display_w,display_h),960/max(display_w,display_h))
        return max(2,round(display_w*ratio/2)*2),max(2,round(display_h*ratio/2)*2),2
    factor=4 if mode=="ai_general" else max(2,min(4,math.ceil(required-1e-6)))
    # Keep actual source resolution unless needed to bound the native output.
    max_w,max_h=content_size(info,2160)
    ratio=min(1.0,max_w/max(1,display_w*factor),max_h/max(1,display_h*factor))
    iw=max(2,round(display_w*ratio/2)*2)
    ih=max(2,round(display_h*ratio/2)*2)
    return iw,ih,factor


def fps_ratio(fps):
    if not math.isfinite(fps) or fps <= 0 or fps > 240:
        raise ValueError("AI upscaling needs a readable source FPS (up to 240). Try Normal mode.")
    return str(Fraction(fps).limit_denominator(1001))


def read_frame(pipe, size):
    frame=pipe.read(size)
    if frame and len(frame)!=size:
        raise EOFError("Incomplete frame from decoder or AI model.")
    return frame


class AIUpscaler:
    def __init__(self):
        self.cancelled=threading.Event()
        self.lock=threading.Lock()
        self.children=[]

    def _check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def cancel(self):
        self.cancelled.set()
        with self.lock:
            for p in self.children:
                if p.poll() is None:
                    try: p.terminate()
                    except OSError: pass

    def _spawn(self,command,**kw):
        with self.lock:
            self._check()
            p=subprocess.Popen(command,creationflags=NO_WINDOW,**kw)
            self.children.append(p)
        return p

    def _close(self,p):
        if p is None: return
        if p.poll() is None:
            try: p.kill()
            except OSError: pass
            p.wait()
        for pipe in (p.stdin,p.stdout,p.stderr):
            if pipe is not None and not pipe.closed:
                try: pipe.close()
                except OSError: pass
        with self.lock:
            if p in self.children: self.children.remove(p)

    def _run_checked(self,command,log,timeout=None):
        p=self._spawn(command,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
        try:
            try: code=p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill();p.wait()
                raise RuntimeError("AI setup check timed out.")
            self._check()
            if code:
                raise RuntimeError("AI tool failed. "+self._log_tail(log))
        finally:
            self._close(p)

    @staticmethod
    def _log_tail(log):
        try:
            log.flush()
            log.seek(0,os.SEEK_END)
            log.seek(max(0,log.tell()-2500))
            return log.read().decode("utf-8","replace").strip()
        except Exception:
            return ""

    def _validate_cpu(self,log):
        python=cpu_ai_python()
        try:
            self._run_checked([python,"-c","import cv2; assert cv2.__version__.startswith('4.') and hasattr(cv2,'dnn_superres') and hasattr(cv2.dnn,'readNetFromTensorflow'), 'OpenCV 4.x with TensorFlow .pb support is required; found '+cv2.__version__; import numpy"],log,timeout=20)
        except Cancelled: raise
        except Exception as exc:
            raise RuntimeError("CPU AI runtime is missing or incompatible. OpenCV 5.1+ cannot load the TensorFlow .pb weights. Close the editor and run the updated Setup_AI_Upscaler.bat to install compatible OpenCV 4.x, then retry. "+str(exc)) from exc
        return python

    def _ncnn_batch(self,exe,model,factor,frames,work,iw,ih,cw,ch,ow,oh,log):
        from PIL import Image
        self._check()
        input_dir=work/"input"
        output_dir=work/"output"
        input_dir.mkdir(exist_ok=True);output_dir.mkdir(exist_ok=True)
        # Batch count is bounded, so even 4K outputs do not fill a disk.
        for d in (input_dir,output_dir):
            for file in d.iterdir(): file.unlink()
        for index,raw in enumerate(frames):
            self._check()
            Image.frombytes("RGB",(iw,ih),raw).save(input_dir/f"{index:05d}.png",compress_level=1)
        command=[str(exe),"-i",str(input_dir),"-o",str(output_dir),"-n",model,
                 "-m",str(exe.parent/"models"),"-s",str(factor),"-t","128","-j","1:1:1","-f","png"]
        self._run_checked(command,log)
        for index in range(len(frames)):
            self._check()
            file=output_dir/f"{index:05d}.png"
            if not file.is_file():
                raise RuntimeError("Real-ESRGAN did not produce all requested frames. Check its models and Vulkan GPU driver. "+self._log_tail(log))
            with Image.open(file) as original:
                if original.size != (iw*factor,ih*factor):
                    raise RuntimeError(f"AI model returned an unexpected size: {original.size}")
                image=original.convert("RGB")
                if image.size != (cw,ch):
                    image=image.resize((cw,ch),Image.Resampling.LANCZOS)
                if (cw,ch)!=(ow,oh):
                    canvas=Image.new("RGB",(ow,oh),"black")
                    canvas.paste(image,((ow-cw)//2,(oh-ch)//2))
                    image=canvas
                yield image.tobytes()

    def run(self,source,destination,info,level,mode,ncnn_path="",status=lambda _:None,progress=lambda *_:None):
        if mode not in AI_MODES:
            raise ValueError("Unknown AI mode.")
        source,destination=Path(source).resolve(),Path(destination).resolve()
        if source==destination or not source.is_file() or destination.suffix.lower()!=".mp4" or not destination.parent.is_dir():
            raise ValueError("Select a readable video and a different MP4 output in an existing folder.")
        self._check()
        ffmpeg=ffmpeg_path()
        fps=fps_ratio(info.fps)
        iw,ih,factor=ai_geometry(info,level,mode)
        cw,ch=content_size(info,level)
        ow,oh=target_size(info,level)
        fd,tempfile_name=tempfile.mkstemp(prefix=".upscale-ai-",suffix=".mp4",dir=destination.parent)
        os.close(fd)
        output=Path(tempfile_name)
        decoder=encoder=model_process=reader=None
        diagnostics=deque(maxlen=28)
        diagnostics_lock=threading.Lock()
        def model_diagnostics():
            with diagnostics_lock:
                return "\n".join(diagnostics)
        def consume_model_status(pipe):
            try:
                for line in iter(pipe.readline,b""):
                    message=line.decode("utf-8","replace").strip()
                    if message.startswith("AI STATUS: "):
                        status(message[len("AI STATUS: "):])
                    else:
                        with diagnostics_lock:diagnostics.append(message)
            except (ValueError,OSError):
                pass
        # CPU models return their native output, not 4K RGB buffers when
        # unnecessary. FFmpeg performs final scaling/padding in its pipeline.
        native_w,native_h=(ow,oh) if mode in NCNN_MODES else (iw*factor,ih*factor)
        try:
            with tempfile.TemporaryDirectory(prefix="video-upscale-ai-") as temp:
                work=Path(temp)
                with open(work/"decoder.log","w+b") as decoder_log, open(work/"encoder.log","w+b") as encoder_log, open(work/"model.log","w+b") as model_log:
                    try:
                        if mode in NCNN_MODES:
                            executable=Path(ncnn_path or default_ncnn()).expanduser().resolve()
                            if not executable.is_file() or not (executable.parent/"models").is_dir():
                                raise RuntimeError("Select the extracted official Real-ESRGAN ncnn Vulkan executable. Keep its models folder alongside it.")
                            import PIL
                            model = "realesr-animevideov3" if mode=="ai_anime" else "realesrgan-x4plus"
                            status(f"AI {model} · Vulkan · {factor}× native scaling")
                        else:
                            status("Checking CPU AI runtime…")
                            python=self._validate_cpu(model_log)
                            algorithm={"ai_lite":"fsrcnn_small","ai_fast":"fsrcnn","ai_quality":"edsr"}[mode]
                            status(f"Preparing {algorithm.upper()} {factor}× model…")
                            model_process=self._spawn([python,"-u",str(Path(__file__).with_name("ai_frame_worker.py")),
                                "--algorithm",algorithm,"--factor",str(factor),"--input-size",str(iw),str(ih),
                                "--content-size",str(native_w),str(native_h),"--output-size",str(native_w),str(native_h)],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                            reader=threading.Thread(target=consume_model_status,args=(model_process.stderr,),daemon=True)
                            reader.start()
                        # Frame streaming normalizes variable-rate footage to the
                        # detected average FPS while maintaining duration/audio.
                        decoder=self._spawn([ffmpeg,"-hide_banner","-loglevel","error","-nostdin",
                            "-threads","2","-i",str(source),"-map","0:V:0","-an","-sn","-dn",
                            "-filter_threads","2","-vf",f"fps={fps},scale={iw}:{ih}:flags=bicubic,setsar=1",
                            "-pix_fmt","rgb24","-c:v","rawvideo","-threads:v","1","-f","rawvideo","pipe:1"],
                            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=decoder_log)
                        encode_filter=[]
                        if mode not in NCNN_MODES:
                            vf=f"scale={cw}:{ch}:flags=bicubic,setsar=1"
                            if (cw,ch)!=(ow,oh):
                                vf+=f",pad={ow}:{oh}:(ow-iw)/2:(oh-ih)/2:color=black"
                            encode_filter=["-filter_threads","2","-vf",vf]
                        encoder=self._spawn([ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-y",
                            "-f","rawvideo","-pixel_format","rgb24","-video_size",f"{native_w}x{native_h}","-framerate",fps,
                            "-i","pipe:0","-i",str(source),"-map","0:v:0","-map","1:a?"]+encode_filter+[
                            "-c:v","libx264","-preset","ultrafast" if mode=="ai_lite" else "veryfast",
                            "-tune","zerolatency","-crf","20" if mode=="ai_lite" else "18","-threads","2",
                            "-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-movflags","+faststart",
                            "-f","mp4",str(output)],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=encoder_log)
                        frames=0
                        began=time.monotonic()
                        progress(0,0,"")
                        def write_output(raw):
                            nonlocal frames
                            self._check()
                            if len(raw)!=native_w*native_h*3:
                                raise RuntimeError("AI produced an invalid output frame.")
                            encoder.stdin.write(raw)
                            frames+=1
                            seconds=frames/float(Fraction(fps))
                            elapsed=max(0.01,time.monotonic()-began)
                            pct=min(99,int(seconds/info.duration*100)) if info.duration>0 else -1
                            progress(pct,seconds,f"{seconds/elapsed:.2f}x")
                            if frames==1: status(f"First frame completed · {AI_MODES[mode]}")
                        if mode in NCNN_MODES:
                            # Four input / output frames at a time, rather than
                            # extracting every video frame to the user's disk.
                            while True:
                                batch=[]
                                for _ in range(4):
                                    self._check()
                                    raw=read_frame(decoder.stdout,iw*ih*3)
                                    if not raw:break
                                    batch.append(raw)
                                if not batch:break
                                status(f"Vulkan processing frames {frames+1}–{frames+len(batch)}")
                                for result in self._ncnn_batch(executable,model,factor,batch,work,iw,ih,cw,ch,ow,oh,model_log):
                                    write_output(result)
                        else:
                            while True:
                                self._check()
                                raw=read_frame(decoder.stdout,iw*ih*3)
                                if not raw:break
                                model_process.stdin.write(raw)
                                model_process.stdin.flush()
                                result=read_frame(model_process.stdout,native_w*native_h*3)
                                if not result:
                                    if reader:reader.join(timeout=1)
                                    raise RuntimeError("Neural model stopped before returning a frame. "+model_diagnostics())
                                write_output(result)
                            model_process.stdin.close()
                            code=model_process.wait()
                            self._check()
                            if reader:reader.join(timeout=1)
                            if code:raise RuntimeError("Neural model failed. "+model_diagnostics())
                        code=decoder.wait()
                        self._check()
                        if code or frames==0:raise RuntimeError("Video decode failed. "+self._log_tail(decoder_log))
                        status("Finalizing MP4 and audio…")
                        encoder.stdin.close()
                        code=encoder.wait()
                        self._check()
                        if code or output.stat().st_size==0:raise RuntimeError("MP4 encoding failed. "+self._log_tail(encoder_log))
                    except (BrokenPipeError,EOFError,OSError) as exc:
                        self._check()
                        raise RuntimeError(f"AI pipeline stopped: {exc}\n{model_diagnostics()}\n{self._log_tail(model_log)}\n{self._log_tail(encoder_log)}\n{self._log_tail(decoder_log)}") from exc
                    finally:
                        for p in (decoder,encoder,model_process):self._close(p)
                        if reader:reader.join(timeout=1)
            self._check()
            os.replace(output,destination)
            progress(100,info.duration,"")
            return AI_MODES[mode]
        finally:
            output.unlink(missing_ok=True)
