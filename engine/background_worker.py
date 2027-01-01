"""Standalone, cancellable background remover. No Qt or editor state required."""
import json
import math
import os
import signal
import subprocess
from time import monotonic
import sys
from fractions import Fraction
from pathlib import Path

# Use most cores but leave one free for the editor UI.
THREADS = str(max(2, (os.cpu_count() or 4) - 1))
os.environ.setdefault("OMP_NUM_THREADS", THREADS)
os.environ.setdefault("OPENBLAS_NUM_THREADS", THREADS)
os.environ.setdefault("MKL_NUM_THREADS", THREADS)
import numpy as np
from PIL import Image, ImageOps, ImageFilter
# Worker can be executed by a separate venv from the editor.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.bg_matte import (stroke_labels, exact_matte, clean_matte, apply_alpha,
                           opaque_matte, recovery_windows, merge_recovery)

RESAMPLE = Image.Resampling


def report(percent, message, **details):
    print("BG " + json.dumps({"progress": int(percent), "message": message, **details}), flush=True)


def accurate_matte(raw, sensitivity=60, feather=1):
    """Preserve confident thin outlines and soft edges, without deleting small parts.
    A narrow confidence ramp keeps solid foreground opaque and weak haze clear.
    """
    threshold=float(np.clip(128+(50-float(sensitivity))*1.8,64,192))
    alpha=np.clip((np.asarray(raw,dtype=np.float32)-(threshold-34))*255/68,0,255)
    matte=Image.fromarray(np.rint(alpha).astype(np.uint8),"L")
    if feather>0:
        matte=matte.filter(ImageFilter.GaussianBlur(min(5,float(feather))*.55))
    return np.asarray(matte).copy()



def fit(w, h, long_edge=1280, short_edge=720):
    bounds = (long_edge, short_edge) if w >= h else (short_edge, long_edge)
    scale = min(1., bounds[0]/w, bounds[1]/h)
    return max(2, int(w*scale)//2*2), max(2, int(h*scale)//2*2)


def probe(path, ffprobe, max_fps=30.):
    info = json.loads(subprocess.check_output([ffprobe, "-v", "error", "-show_streams", "-of", "json", path]))
    v = next(s for s in info["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic"))
    w,h = int(v["width"]), int(v["height"])
    rotation = next((x.get("rotation", 0) for x in v.get("side_data_list", []) if "rotation" in x), 0)
    if int(rotation) % 180:
        w,h=h,w
    try:
        fps = float(Fraction(v.get("avg_frame_rate", "30/1")))
    except (ValueError, ZeroDivisionError):
        fps = 30.
    return *fit(w,h), max(1., min(max_fps, fps or 30.))


def load_image(path):
    with Image.open(path) as source:
        return ImageOps.exif_transpose(source).convert("RGBA")


def sample(job):
    dest = job["output"]
    if job["image"]:
        image=load_image(job["source"])
        image.thumbnail((1280,1280), RESAMPLE.LANCZOS)
        image.save(dest)
    else:
        w,h,fps=probe(job["source"],job["ffprobe"])
        subprocess.run([job["ffmpeg"], "-hide_banner", "-loglevel", "error", "-y",
            "-ss", str(job["in"]/1000), "-i", job["source"], "-frames:v", "1",
            "-vf", f"scale={w}:{h},fps={fps:.6f},setsar=1",
            "-threads", "1", dest], check=True)


MODELS = ("u2net", "u2netp", "isnet-general-use", "isnet-anime", "u2net_human_seg")


def cv_module(required=False):
    try:
        import cv2
        cv2.setNumThreads(2)
        return cv2
    except ImportError as e:
        if required:
            raise RuntimeError("Smart selection needs OpenCV. Run the background requirements install command, or turn Smart off for exact brush mode.") from e
        return None


class TemporalMatte:
    """Conservative flow-aligned smoothing; reset on hard scene cuts."""
    def __init__(self):
        self.cv=cv_module()
        self.previous_gray=None
        self.previous_alpha=None

    def smooth(self, rgb, mask):
        h,w=mask.shape
        sw,sh=fit(w,h,320,180)
        gray=np.asarray(Image.fromarray(rgb,"RGB").convert("L").resize((sw,sh),RESAMPLE.BILINEAR))
        current=np.asarray(Image.fromarray(mask,"L").resize((sw,sh),RESAMPLE.BILINEAR))
        prev=self.previous_gray
        if prev is not None and prev.shape==gray.shape and np.mean(np.abs(gray.astype(np.int16)-prev.astype(np.int16)))<42:
            if self.cv is not None:
                cv=self.cv
                flow=cv.calcOpticalFlowFarneback(gray,prev,None,.5,2,15,2,5,1.1,0)
                gx,gy=np.meshgrid(np.arange(sw,dtype=np.float32),np.arange(sh,dtype=np.float32))
                mx,my=gx+flow[...,0],gy+flow[...,1]
                warped=cv.remap(self.previous_alpha,mx,my,cv.INTER_LINEAR,borderMode=cv.BORDER_CONSTANT,borderValue=0)
                oldgray=cv.remap(prev,mx,my,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
            else:
                warped=self.previous_alpha
                oldgray=prev
            stable=np.abs(gray.astype(np.int16)-oldgray.astype(np.int16))<18
            near=np.abs(current.astype(np.int16)-warped.astype(np.int16))<110
            # Do not leave a ghost when a new subject or background enters.
            weight=(stable & near).astype(np.float32)*.30
            delta=(warped.astype(np.float32)-current.astype(np.float32))*weight
            # Preserve fine detail: apply the low-resolution correction, not a downscaled mask.
            correction=np.asarray(Image.fromarray(delta,"F").resize((w,h),RESAMPLE.BILINEAR))
            mask=np.clip(np.rint(mask.astype(np.float32)+correction),0,255).astype(np.uint8)
        self.previous_gray=gray.copy()
        self.previous_alpha=np.asarray(Image.fromarray(mask,"L").resize((sw,sh),RESAMPLE.BILINEAR)).copy()
        return mask


class CorrectionTracker:
    """Propagate a signed first-frame brush correction, while AI re-segments
    every subsequent frame. Stop corrections at a cut or uncertain motion.
    """
    def __init__(self, rgb, original, corrected):
        self.cv=cv_module(required=True)
        self.w,self.h=fit(rgb.shape[1],rgb.shape[0],640,360)
        self.gx,self.gy=np.meshgrid(np.arange(self.w,dtype=np.float32),np.arange(self.h,dtype=np.float32))
        self.gray=self.to_gray(rgb)
        delta=corrected.astype(np.float32)-original.astype(np.float32)
        self.delta=self.cv.resize(delta,(self.w,self.h),interpolation=self.cv.INTER_AREA)
        self.active=True

    def to_gray(self,rgb):
        return self.cv.cvtColor(self.cv.resize(rgb,(self.w,self.h),interpolation=self.cv.INTER_AREA),self.cv.COLOR_RGB2GRAY)

    def apply(self,rgb,mask):
        if not self.active:
            return mask
        cv=self.cv
        gray=self.to_gray(rgb)
        if np.mean(np.abs(gray.astype(np.int16)-self.gray.astype(np.int16)))>45:
            self.active=False
            return mask
        flow=cv.calcOpticalFlowFarneback(gray,self.gray,None,.5,3,21,3,5,1.1,0)
        mx,my=self.gx+flow[...,0],self.gy+flow[...,1]
        prev=cv.remap(self.gray,mx,my,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
        warped=cv.remap(self.delta,mx,my,cv.INTER_LINEAR,borderMode=cv.BORDER_CONSTANT,borderValue=0)
        diff=np.abs(gray.astype(np.int16)-prev.astype(np.int16))
        confidence=np.clip((65.-diff)/35.,0,1).astype(np.float32)
        self.delta=warped*confidence
        self.gray=gray
        if np.max(np.abs(self.delta))<3:
            self.active=False
            return mask
        h,w=mask.shape
        full=cv.resize(self.delta,(w,h),interpolation=cv.INTER_LINEAR)
        return np.clip(np.rint(mask.astype(np.float32)+full),0,255).astype(np.uint8)


class AutoMask:
    def __init__(self, job=None):
        job=job or {}
        model=job.get("model","isnet-anime")
        if model not in MODELS:
            raise ValueError("Unknown AI model: "+str(model))
        report(0, "Loading "+model+" model (first use may download it)…", stage="loading")
        try:
            from rembg import new_session, remove
        except ImportError as e:
            raise RuntimeError("AI removal needs rembg[cpu]. Install with python -m pip install \"rembg[cpu]\" in your editor environment.") from e
        self.remove=remove
        try:
            self.session=new_session(model,providers=["CPUExecutionProvider"])
        except Exception as e:
            raise RuntimeError("Could not load "+model+". Check model download, CPU package and free RAM; try Fast (U2NetP). "+str(e)) from e
        self.sensitivity=job.get("sensitivity",60 if model=="isnet-anime" else 50)
        self.feather=job.get("feather",1)
        self.quality=job.get("mask_quality","accurate" if model=="isnet-anime" else "clean")
        self.is_image=bool(job.get("image",False))
        self.temporal=TemporalMatte() if not self.is_image and job.get("stabilize",True) else None
        self.first=True
        self.tracker=None
        # AI runs on every Nth changed frame; frames in between follow the motion.
        self.stride={"turbo":4,"clean":2,"soft":2}.get(self.quality,1)
        self.cv=cv_module()
        self.key_gray=self.key_mask=None
        # Accurate mode never assumes a near-identical grayscale frame has the
        # same subject. Only exactly identical RGB pixels may reuse a mask.
        self.exact_reuse=self.quality in ("accurate","recover")
        self.key_rgb=None
        self.age=0
        self.reference=self.load_mask(job.get("review_seed"))
        self.approved=self.load_mask(job.get("initial_mask"))
        self.strokes=load_image(job["mask"]) if self.reference is not None and job.get("mask") else None
        # Keep all reviewed foreground, but apply hand-drawn corrections only
        # if they are truly different from the original prediction.
        self.reviewed=self.reference is not None

    @staticmethod
    def load_mask(path):
        if path:
            with Image.open(path) as source:
                return source.convert("L")
        return None

    def predict(self, im):
        result=self.remove(im,session=self.session,only_mask=True)
        if not isinstance(result,Image.Image):
            raise RuntimeError("AI model returned an invalid mask.")
        return np.asarray(result.convert("L").resize(im.size,RESAMPLE.BILINEAR)).copy()

    def small(self, rgb):
        h,w=rgb.shape[:2]
        size=fit(w,h,480,270)
        return np.asarray(Image.fromarray(rgb,"RGB").convert("L").resize(size,RESAMPLE.BILINEAR)).copy()

    def reuse(self, gray):
        """Mask for this frame without running the AI, or None if the AI is needed."""
        if self.key_gray is None or self.key_gray.shape!=gray.shape:
            return None
        diff=np.abs(gray.astype(np.int16)-self.key_gray.astype(np.int16))
        # Held drawings / still shots: nothing moved, so the mask is unchanged.
        if np.mean(diff>12)<.002:
            return self.key_mask.copy()
        if self.cv is None or self.age>=self.stride-1 or diff.mean()>25:
            return None
        cv=self.cv
        flow=cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_FAST).calc(gray,self.key_gray,None)
        h,w=self.key_mask.shape
        sh,sw=gray.shape
        flow=cv.resize(flow,(w,h))
        gx,gy=np.meshgrid(np.arange(w,dtype=np.float32),np.arange(h,dtype=np.float32))
        self.age+=1
        return cv.remap(self.key_mask,gx+flow[...,0]*w/sw,gy+flow[...,1]*h/sh,
                        cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)

    def mask(self, rgb):
        gray=None if self.is_image else self.small(rgb)
        if not self.first and not self.is_image:
            if self.exact_reuse:
                fast=self.key_mask.copy() if self.key_rgb is not None and np.array_equal(rgb,self.key_rgb) else None
            else:
                fast=self.reuse(gray)
            if fast is not None:
                return self.tracker.apply(rgb,fast) if self.tracker is not None else fast
        im=Image.fromarray(rgb,"RGB")
        if self.first and self.reviewed:
            # Reuse the reviewed prediction, at output resolution, so the
            # first processed image/frame matches what the user approved.
            mask=np.asarray(self.reference.resize(im.size,RESAMPLE.BILINEAR)).copy()
        else:
            if self.first and self.is_image:
                report(0,"Checking complete frame…", stage="inference")
            raw=self.predict(im)
            if self.quality=="recover":
                tiles=[]
                for index,box in enumerate(recovery_windows(im.size),1):
                    if self.first and self.is_image:
                        report(0,"Recovering smaller subjects and missing parts • view "+str(index)+"/2",stage="inference")
                    tiles.append((box,self.predict(im.crop(box))))
                raw=merge_recovery(raw,tiles,self.sensitivity)
            if self.quality=="accurate":
                mask=accurate_matte(raw,self.sensitivity,self.feather)
            elif self.quality=="soft":
                mask=clean_matte(raw,self.sensitivity,self.feather)
            else:
                mask=opaque_matte(raw,self.sensitivity,self.feather)
        # An empty frame at the start of a video can be legitimate: the
        # character may enter later. Do not reject the entire clip for it.
        if self.first and self.is_image and mask.max()<12 and not self.reviewed:
            raise RuntimeError("AI found no foreground in the image. Try another model or Custom BG Remove.")
        if self.temporal:
            mask=self.temporal.smooth(rgb,mask)
            if self.quality!="soft":
                # Avoid gray remnants introduced by motion blending.
                mask=np.where(mask<20,0,np.where(mask>235,255,mask)).astype(np.uint8)
        self.key_gray,self.key_mask,self.age=gray,mask.copy(),0
        if self.exact_reuse and not self.is_image:
            self.key_rgb=rgb.copy()
        if self.first and self.reviewed:
            base=mask.copy()
            if self.approved is not None:
                mask=np.asarray(self.approved.resize(im.size,RESAMPLE.BILINEAR)).copy()
            elif self.strokes is not None:
                mask=exact_matte(self.strokes,im.size,True,Image.fromarray(base,"L"))
            if not self.is_image and np.any(np.abs(mask.astype(np.int16)-base.astype(np.int16))>12):
                self.tracker=CorrectionTracker(rgb,base,mask)
        elif self.tracker is not None:
            mask=self.tracker.apply(rgb,mask)
        self.first=False
        return mask


class BrushMask:
    def __init__(self, job):
        self.strokes=load_image(job["mask"])
        self.keep_base=bool(job.get("keep_base",True))
        self.smart=bool(job.get("smart",False))
        self.seed=self.load_mask(job.get("seed"))
        self.initial=self.load_mask(job.get("initial_mask"))
        self.feather=max(0,min(8,float(job.get("feather",1))))
        self.prev_gray=None
        self.prev_mask=None
        self.prev_alpha=None
        if self.smart:
            self.cv=cv_module(required=True)
        self.first=True
        _,red,green=stroke_labels(self.strokes,self.strokes.size)
        # Erase-only or keep-only painting is used exactly as drawn, then tracked.
        self.refine=self.seed is None and bool(green.any()) and (bool(red.any()) or not self.keep_base)

    @staticmethod
    def load_mask(path):
        if path:
            with Image.open(path) as source:
                return source.convert("L")
        return None

    def exact(self,w,h):
        return exact_matte(self.strokes,(w,h),self.keep_base,self.seed)

    def initial_labels(self, size):
        cv=self.cv
        sw,sh=size
        pixels,red,green=stroke_labels(self.strokes,size)
        # Only use the substantial cores of antialiased strokes as hard seeds.
        core=pixels[...,3]>=128
        red &= core
        green &= core
        if self.seed is not None:
            seed=np.asarray(self.seed.resize(size,RESAMPLE.BILINEAR))
            labels=np.where(seed>=128,cv.GC_PR_FGD,cv.GC_PR_BGD).astype(np.uint8)
        elif red.any() and green.any():
            dr=cv.distanceTransform((~red).astype(np.uint8),cv.DIST_L2,3)
            dg=cv.distanceTransform((~green).astype(np.uint8),cv.DIST_L2,3)
            labels=np.where(dg<dr,cv.GC_PR_FGD,cv.GC_PR_BGD).astype(np.uint8)
        elif red.any():
            labels=np.full((sh,sw),cv.GC_PR_FGD,np.uint8)
        elif green.any():
            labels=np.full((sh,sw),cv.GC_PR_BGD,np.uint8)
        else:
            raise ValueError("Draw foreground/background strokes or use AI Select Subject.")
        labels[red]=cv.GC_BGD
        labels[green]=cv.GC_FGD
        return labels

    def finish_mask(self, binary, w,h):
        cv=self.cv
        alpha=cv.resize(binary*255,(w,h),interpolation=cv.INTER_LINEAR)
        if self.feather:
            alpha=np.asarray(Image.fromarray(alpha,"L").filter(ImageFilter.GaussianBlur(self.feather))).copy()
        return alpha

    def mask(self,rgb):
        h,w=rgb.shape[:2]
        if not self.smart:
            if self.initial is not None:
                return np.asarray(self.initial.resize((w,h),RESAMPLE.BILINEAR)).copy()
            return self.exact(w,h)
        cv=self.cv
        sw,sh=fit(w,h,640,360)
        small=cv.resize(rgb,(sw,sh),interpolation=cv.INTER_AREA)
        gray=cv.cvtColor(small,cv.COLOR_RGB2GRAY)
        if self.first and self.initial is not None:
            # The mask the user approved in the dialog is authoritative.
            alpha=np.asarray(self.initial.resize((w,h),RESAMPLE.BILINEAR)).copy()
            binary=(np.asarray(self.initial.resize((sw,sh),RESAMPLE.BILINEAR))>=128).astype(np.uint8)
            self.prev_gray=gray
            self.prev_mask=binary
            self.prev_alpha=alpha
            self.first=False
            return alpha
        first=self.prev_mask is None
        warped=None
        if first and not self.refine:
            alpha=self.exact(w,h)
            self.prev_gray=gray
            self.prev_mask=(cv.resize(alpha,(sw,sh))>=128).astype(np.uint8)
            self.first=False
            return alpha
        if first:
            labels=self.initial_labels((sw,sh))
            iterations=3
        else:
            # Optical flow tracks between frames, with bounds and confidence checks.
            if np.mean(np.abs(gray.astype(np.int16)-self.prev_gray.astype(np.int16)))>45:
                labels=self.initial_labels((sw,sh))
                iterations=3
            else:
                flow=cv.calcOpticalFlowFarneback(gray,self.prev_gray,None,.5,3,21,3,5,1.1,0)
                gx,gy=np.meshgrid(np.arange(sw,dtype=np.float32),np.arange(sh,dtype=np.float32))
                warped=cv.remap(self.prev_mask,gx+flow[...,0],gy+flow[...,1],cv.INTER_NEAREST,
                               borderMode=cv.BORDER_REPLICATE)
                if not warped.any() or warped.all():
                    warped=self.prev_mask.copy()
                labels=np.where(warped>0,cv.GC_PR_FGD,cv.GC_PR_BGD).astype(np.uint8)
                kernel=np.ones((5,5),np.uint8)
                labels[cv.erode(warped,kernel)>0]=cv.GC_FGD
                labels[cv.erode(1-warped,kernel)>0]=cv.GC_BGD
                iterations=1
        if not first and not self.refine:
            binary=warped if warped is not None else self.prev_mask.copy()
        elif not np.any(labels & 1) or np.all(labels & 1):
            # Whole-frame mask is an exact user choice, but not a useful GrabCut initialization.
            if first:
                raise ValueError("Mark both the subject and background or turn off Smart refine.")
            binary=self.prev_mask.copy()
        else:
            bg=np.zeros((1,65),np.float64);fg=np.zeros((1,65),np.float64)
            try:
                cv.grabCut(small,labels,None,bg,fg,iterations,cv.GC_INIT_WITH_MASK)
                binary=(labels & 1).astype(np.uint8)
            except cv.error:
                if first:
                    raise RuntimeError("Smart selection could not separate the marks. Add a few Keep and Remove strokes or use exact brush mode.")
                binary=warped if warped is not None else self.prev_mask.copy()
            if not first and warped is not None:
                area=max(1,int(warped.sum()))
                # Prevent a bad refinement from suddenly erasing the whole subject
                # or expanding to the entire scene in one frame.
                if binary.sum()<.25*area or binary.sum()>min(sw*sh,.0+3*area):
                    binary=warped
            if first and (not binary.any() or binary.all()):
                raise RuntimeError("Smart selection could not separate subject and background. Add contrasting Keep and Remove marks, then Preview.")
        alpha=self.finish_mask(binary,w,h)
        if first:
            # Hard user strokes always override inference at the reference frame.
            alpha=exact_matte(self.strokes,(w,h),self.keep_base,Image.fromarray(alpha,"L"))
            binary=(np.asarray(Image.fromarray(alpha,"L").resize((sw,sh),RESAMPLE.BILINEAR))>=128).astype(np.uint8)
        self.prev_gray=gray
        self.prev_mask=binary
        self.prev_alpha=alpha
        self.first=False
        return alpha


def cutout(image,masker):
    rgb=np.array(image.convert("RGB"))
    alpha=masker.mask(rgb)
    return apply_alpha(image,alpha)


def backdrop(job, size):
    if job.get("background_image"):
        im=load_image(job["background_image"])
        color=Image.new("RGBA",size,job.get("background","#000000"))
        return Image.alpha_composite(color,ImageOps.fit(im,size,method=RESAMPLE.LANCZOS))
    return Image.new("RGBA",size,job.get("background","#000000"))


def composite(foreground, background):
    return Image.alpha_composite(background,foreground).convert("RGB")


def read_exact(stream, n):
    bytes_ = bytearray(n)
    view=memoryview(bytes_)
    total=0
    while total<n:
        got=stream.readinto(view[total:])
        if not got:
            break
        total+=got
    if total==0:
        return None
    if total!=n:
        raise RuntimeError("Decoder returned an incomplete frame.")
    return bytes_


def video(job, masker):
    transparent=bool(job.get("overlay"))
    w,h,fps=probe(job["source"],job["ffprobe"],max_fps=60.)
    start=job["in"]/1000
    duration=(job["out"]-job["in"])/1000
    total=max(1,math.ceil(duration*fps))
    fps_s=f"{fps:.6f}"
    ff=job["ffmpeg"]
    out=job["output"]
    background=None if transparent else backdrop(job,(w,h))
    decode=[ff,"-hide_banner","-loglevel","error","-threads","2","-ss",str(start),"-t",str(duration),
            "-i",job["source"],"-map","0:v:0","-an","-vf",f"scale={w}:{h},fps={fps_s},setsar=1",
            "-threads","1","-pix_fmt","rgb24","-f","rawvideo","pipe:1"]
    encode=[ff,"-hide_banner","-loglevel","error","-y","-f","rawvideo","-pixel_format","rgb24",
            "-video_size",f"{w}x{h}","-framerate",fps_s,"-i","pipe:0","-ss",str(start),"-t",str(duration),
            "-i",job["source"],"-map","0:v:0","-map","1:a?","-c:v","libx264","-preset","ultrafast",
            "-crf","18","-threads","2","-pix_fmt","yuv420p","-g",str(max(1,round(fps))),"-bf","0","-c:a","aac","-b:a","192k",
            "-t",str(duration),"-movflags","+faststart",out]
    if transparent:
        # RGBA input and lossless BGRA output keep the original soft matte.
        # Audio remains attached to the original overlay item, not the cache.
        encode=[ff,"-hide_banner","-loglevel","error","-y","-f","rawvideo","-pixel_format","rgba",
                "-video_size",f"{w}x{h}","-framerate",fps_s,"-i","pipe:0",
                "-an","-c:v","ffv1","-level","3","-g","1","-pix_fmt","bgra",
                "-threads","2","-t",str(duration),out]
    decoder=encoder=None
    frames=0; last=None
    start_processing=monotonic()
    last_report=start_processing
    found_subject=False
    report(0,f"Removing background • 0/{total} frames",stage="frames",frames=0,total_frames=total)
    try:
        decoder=subprocess.Popen(decode,stdout=subprocess.PIPE)
        encoder=subprocess.Popen(encode,stdin=subprocess.PIPE)
        while True:
            raw=read_exact(decoder.stdout,w*h*3)
            if raw is None:
                break
            source=Image.frombytes("RGB",(w,h),bytes(raw))
            mask=masker.mask(np.asarray(source))
            found_subject=found_subject or bool(mask.max()>=12)
            if frames==0 and job.get("first_mask"):
                Image.fromarray(mask,"L").save(job["first_mask"])
            fg=apply_alpha(source,mask)
            last=fg.tobytes() if transparent else composite(fg,background).tobytes()
            encoder.stdin.write(last)
            frames+=1
            now=monotonic()
            if frames==1 or now-last_report>=.35 or frames>=total:
                elapsed=max(.001,now-start_processing)
                rate=frames/elapsed
                remaining=max(0,total-frames)
                report(min(98,98*frames/total),f"Removing background • {frames}/{max(total,frames)} frames",
                       stage="frames",frames=frames,total_frames=max(total,frames),
                       processing_fps=round(rate,2),eta_seconds=round(remaining/rate) if frames>=3 else None)
                last_report=now
        if decoder.wait()!=0 or not frames:
            raise RuntimeError("Could not decode selected clip.")
        if isinstance(masker,AutoMask) and not found_subject and not masker.reviewed:
            raise RuntimeError("AI did not find foreground in this clip. Try Custom BG Remove or a different model.")
        # CFR rounding may give a short last frame. Keep timeline duration intact.
        while frames<total and last:
            encoder.stdin.write(last)
            frames+=1
        encoder.stdin.close()
        report(99,"Finishing video…",stage="finalizing",frames=frames,total_frames=frames)
        if encoder.wait()!=0:
            raise RuntimeError("Could not encode processed clip.")
    finally:
        for process in (decoder,encoder):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()


def still(job, masker):
    original=load_image(job["source"])
    report(0,"Removing image background…",stage="inference")
    mask=masker.mask(np.asarray(original.convert("RGB")))
    if job.get("first_mask"):
        Image.fromarray(mask,"L").save(job["first_mask"])
    fg=apply_alpha(original,mask)
    dest=job["output"]
    if job["overlay"]:
        fg.save(dest)
        return
    # Keep a true transparent PNG for the cutout. The main track uses a
    # compatible H.264 still-video cache with the selected replacement bg.
    fg.save(job["cutout"])
    report(98,"Preparing still clip…",stage="finalizing")
    w,h=fit(*fg.size)
    fg=fg.resize((w,h),RESAMPLE.LANCZOS)
    flattened=composite(fg,backdrop(job,(w,h)))
    flat=Path(dest).with_name("flattened.png")
    flattened.save(flat)
    try:
        subprocess.run([job["ffmpeg"],"-hide_banner","-loglevel","error","-y","-loop","1",
            "-framerate","30","-i",str(flat),"-t",str((job["out"]-job["in"])/1000),
            "-c:v","libx264","-preset","ultrafast","-crf","18","-threads","2",
            "-pix_fmt","yuv420p","-movflags","+faststart",dest],check=True)
    finally:
        flat.unlink(missing_ok=True)


def generate_proxy(job):
    if not job.get("preview_path") or (job.get("overlay") and job.get("image")):
        return
    report(99,"Preparing smooth playback preview…",stage="finalizing")
    ff=job["ffmpeg"]
    transparent=bool(job.get("overlay") and not job.get("image"))
    w,h,fps=probe(job["output"],job["ffprobe"],max_fps=60.)
    w,h=fit(w,h,640,360)
    if transparent:
        # Qt's ordinary H.264 decoder is reliable even on old Intel GPUs.
        # Pack the RGB and the alpha plane next to each other, then unpack
        # the pixels into a transparent QImage in the overlay preview.
        graph=(f"[0:v]split[c][a];[c]scale={w}:{h}:flags=bilinear,format=yuv420p[c1];"
               f"[a]alphaextract,scale={w}:{h}:flags=bilinear,format=yuv420p[a1];"
               "[c1][a1]hstack=inputs=2,setsar=1[v]")
        cmd=[ff,"-hide_banner","-loglevel","error","-y","-threads","2","-filter_complex_threads","1",
             "-i",job["output"],"-filter_complex",graph,"-map","[v]","-an",
             "-c:v","libx264","-preset","ultrafast","-crf","16","-pix_fmt","yuv420p",
             "-g",str(max(1,round(fps/2))),"-bf","0","-threads","2","-movflags","+faststart",job["preview_path"]]
        subprocess.run(cmd,check=True)
        return
    # Frequent IDR frames and no B-frames make seeks and clip switches cheap.
    # The full processed video remains the export source.
    cmd=[ff,"-hide_banner","-loglevel","error","-y","-threads","2","-i",job["output"],
         "-map","0:v:0","-map","0:a?","-vf",f"scale={w}:{h},setsar=1",
         "-c:v","libx264","-preset","ultrafast","-crf","20","-profile:v","baseline",
         "-pix_fmt","yuv420p","-g",str(max(1,round(fps/2))),"-bf","0","-threads","2",
         "-c:a","copy","-movflags","+faststart",job["preview_path"]]
    subprocess.run(cmd,check=True)


def main():
    job=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    action=job.get("action")
    if action=="sample":
        sample(job)
        report(100,"Brush preview ready")
        return
    if action in ("ai_preview","mask_preview"):
        source=load_image(job["source"])
        masker=AutoMask(dict(job,image=True)) if action=="ai_preview" else BrushMask(job)
        alpha=masker.mask(np.asarray(source.convert("RGB")))
        Image.fromarray(alpha,"L").save(job["output"])
        report(100,"Selection preview ready")
        return
    masker=AutoMask(job) if job["mode"]=="auto" else BrushMask(job)
    if job["image"]:
        still(job,masker)
    else:
        video(job,masker)
    generate_proxy(job)
    report(100,"Background removed")


if __name__=="__main__":
    def interrupt(*_):
        raise InterruptedError("Cancelled")
    signal.signal(signal.SIGTERM,interrupt)
    try:
        main()
    except Exception as error:
        print(str(error),file=sys.stderr,flush=True)
        sys.exit(1)
