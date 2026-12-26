"""Export-only colour acceleration. Original preview and project data unchanged.

Static colour/contrast and sharpening can run in the native decoder. The
high-resolution LUT samples the same curves as widgets.preview_filter.
Complex spatial or animated adjustments use a cache-friendly tiled renderer.
"""
from pathlib import Path
import hashlib
import subprocess
import numpy as np

from core.adjustments import DEFAULT_ADJUSTMENTS
from core.keyframes import constant_group


def strengths(settings):
    def g(key,lo=-100.,hi=100.):
        return max(lo,min(hi,float(settings.get(key,0))))/100.
    return (g("temperature"),g("tint"),g("exposure"),g("contrast"),
            g("highlights"),g("brilliance"),g("saturation"),
            g("sharpen",0.,150.),g("clarity",0.),g("fade",0.),
            g("particles",0.),g("vignette"))


def gains(temp,tint,exp,contrast,sat,fade):
    sg=(1.+sat)**2 if sat<0 else 1.+1.85*sat
    cg=1.+1.65*contrast if contrast>=0 else .06+.94*(1.+contrast)**1.45
    return sg,cg,1.-fade*.55,fade*.30


def channel_curves(v,temp,tint,exp,cg):
    # Keep the same order and float32 precision as the preview renderer.
    v=v+np.asarray([temp*.20+tint*.09,-tint*.18,-temp*.20+tint*.09],dtype=np.float32)
    v*=2.**(exp*1.65)
    v=(v-.5)*cg+.5
    return np.clip(v,0.,1.)


def tone_rgb(rgb,highlights,brilliance,sat,sg):
    def lum():
        return rgb[...,0:1]*.2126+rgb[...,1:2]*.7152+rgb[...,2:3]*.0722
    if highlights:
        y=lum();rgb+=(y*y)*highlights*.48
    if brilliance:rgb+=(1.-lum())**2*brilliance*.36
    if sat:
        gray=lum()
        rgb*=sg
        gray*=1.-sg
        rgb+=gray
    np.clip(rgb,0.,1.,out=rgb)
    return rgb


def write_cube(path,settings,size=65):
    """R varies fastest, then G, B as required by the .cube format."""
    temp,tint,exp,contrast,highlights,brilliance,sat,_,_,fade,_,_=strengths(settings)
    sg,cg,fg,fl=gains(temp,tint,exp,contrast,sat,fade)
    v=np.linspace(0,1,size,dtype=np.float32)
    b,g,r=np.meshgrid(v,v,v,indexing="ij")
    rgb=np.stack((r,g,b),axis=-1).reshape(-1,3)
    rgb=channel_curves(rgb,temp,tint,exp,cg)
    tone_rgb(rgb,highlights,brilliance,sat,sg)
    # Fade is affine and commutes with the normalized sharpen kernel.
    if fade:
        rgb*=fg;rgb+=fl
    # FFmpeg's native interpolator evaluates this dense LUT in RGB.
    with open(path,"w",encoding="ascii",newline="\n") as out:
        out.write(f"LUT_3D_SIZE {size}\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n")
        np.savetxt(out,rgb,fmt="%.7f %.7f %.7f")


class NativeAdjustmentCache:
    """Small on-disk filter definitions, shared across identically edited clips."""
    def __init__(self,ffmpeg,directory,enabled=True,fast=False):
        self.directory=Path(directory)
        self.cache={}
        self.enabled=enabled
        self.fast=bool(fast)
        self.supports_lut=False
        self.supports_sharpen=False
        if enabled:
            try:
                p=subprocess.run([ffmpeg,"-hide_banner","-filters"],capture_output=True,
                                 text=True,timeout=12,
                                 creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                info=p.stdout
                self.supports_lut=p.returncode==0 and " lut3d " in info
                self.supports_sharpen=p.returncode==0 and " convolution " in info
            except (OSError,subprocess.SubprocessError):
                pass

    def filter_for(self,item,prefer_native=False):
        if not self.supports_lut:return None
        settings=constant_group(item,"adjustments")
        if settings is None:return None
        if settings.get("blur",0):return None
        if not any(settings.values()):return None
        if any(k not in DEFAULT_ADJUSTMENTS and v for k,v in settings.items()):return None
        temp,tint,exp,contrast,highlights,brilliance,sat,sharp,clarity,fade,particles,vignette=strengths(settings)
        if clarity or particles or vignette or (sharp and not self.supports_sharpen):
            return None
        # A 16-bit RGB LUT followed by convolution is expensive in a decoder
        # that must ship RGBA back to Python. Use the tiled CPU renderer
        # there, unless the whole timeline remains native.
        if sharp and any((highlights,brilliance,sat)) and not prefer_native:return None
        # Very steep colour-space clipping followed by a strong spatial
        # kernel can amplify dense LUT interpolation error. Preserve these
        # extreme combinations with the full-precision CPU renderer instead.
        sg,cg,_,_=gains(temp,tint,exp,contrast,sat,fade)
        slope=cg*2.**(exp*1.65)*max(1.,sg)*(1.+abs(highlights)*.96)*(1.+abs(brilliance)*.72)
        if any((highlights,brilliance,sat)) and slope*(1.+sharp*2.75)>14.:
            return None
        fast=self.fast and slope*(1.+sharp*2.75)<=9.
        key=(fast,)+tuple(strengths(settings))
        if key in self.cache:return self.cache[key]
        filters=[]
        # First convert in exactly the decoded RGB space used by the Qt path.
        if fast:
            # Native 8-bit planar RGB convolution is much faster on CPUs
            # with optimized SIMD. Keep the original cross sharpen kernel.
            # This avoids the 16-bit/alpha round trips in the old graph.
            filters.append("format=gbrp" if sharp else "format=rgb24")
        else:
            filters.append("format=rgba")
            if sharp:
                filters.append("format=gbrap16le")
        if any((temp,tint,exp,contrast,fade)) and not any((highlights,brilliance,sat)):
            _,cg,fg,fl=gains(temp,tint,exp,contrast,sat,fade)
            offsets=(temp*.20+tint*.09,-tint*.18,-temp*.20+tint*.09)
            # For each channel, clipping occurs before the fade, as in preview.
            expressions=[]
            for channel,offset in zip("rgb",offsets):
                e=f"clip(((val/maxval+({offset:.9g}))*{2.**(exp*1.65):.9g}-0.5)*{cg:.9g}+0.5,0,1)"
                e=f"({e}*{fg:.9g}+{fl:.9g})*maxval"
                expressions.append(f"{channel}='{e}'")
            filters.append("lutrgb="+":".join(expressions))
        elif any((temp,tint,exp,contrast,highlights,brilliance,sat,fade)):
            name="lut_"+hashlib.sha256(repr(key).encode()).hexdigest()[:16]+".cube"
            try:write_cube(self.directory/name,settings,33 if fast else 65)
            except (OSError,ValueError):
                self.cache[key]=None
                return None
            # Safe generated relative names, even when the Windows temporary
            # directory or user path contains spaces, drive letters or quotes.
            filters.append(f"lut3d=file={name}:interp=trilinear")
        if sharp:
            n=4096
            side=round(sharp*2.75/8.*n)
            center=n+4*side
            kernel=f"0 {-side} 0 {-side} {center} {-side} 0 {-side} 0"
            divisor=f"{1/n:.12f}"
            # GBR planar channels, not luma-only; alpha is identity.
            conv=":".join(f"{i}m='{kernel}':{i}rdiv={divisor}" for i in range(3))
            filters.append("convolution="+conv)
        if not fast:filters.append("format=rgba")
        result=",".join(filters)
        self.cache[key]=result
        return result


class TiledColourProcessor:
    """Same full-resolution equations, with small working sets and exact halos.

    Only clarity needs a full float RGB image. All other effects are done in
    strips; global vignette and grain maintain their original coordinates.
    """
    def __init__(self,reference,rows=48):
        self.reference=reference
        self.rows=rows
        self.rng=reference.rng
        self._lut_key=None
        self._lut=None
        self._vignette=None
        self._clarity_geometry=None
        self._base=None

    def _lookup(self,temp,tint,exp,contrast,cg):
        key=(temp,tint,exp,contrast)
        if key!=self._lut_key:
            v=np.arange(256,dtype=np.float32)[:,None]/255.
            self._lut=channel_curves(v,temp,tint,exp,cg)
            self._lut_key=key
        return self._lut

    @staticmethod
    def _tone(src,lut,neutral,highlights,brilliance,sat,sg,sharp):
        if neutral:
            rgb=np.moveaxis(src[...,:3],-1,0).astype(np.float32,order="C")
            rgb*=np.float32(1./255.)
        else:
            rgb=np.empty((3,)+src.shape[:2],dtype=np.float32)
            for c in range(3):rgb[c]=lut[src[...,c],c]
        rgb=np.moveaxis(rgb,0,-1)
        tone_rgb(rgb,highlights,brilliance,sat,sg)
        if sharp:
            detail=rgb*4.
            detail[1:]-=rgb[:-1];detail[:-1]-=rgb[1:]
            detail[:,1:]-=rgb[:,:-1];detail[:,:-1]-=rgb[:,1:]
            detail[0]-=rgb[0];detail[-1]-=rgb[-1]
            detail[:,0]-=rgb[:,0];detail[:,-1]-=rgb[:,-1]
            detail*=sharp*2.75/8.
            rgb+=detail
        return np.moveaxis(rgb,-1,0)

    def _coarse(self,base,h,w):
        k=min(8,h,w)
        if k<=1:
            # Rare degenerate frames: use the exact existing small-image math.
            return None
        ph,pw=(-h)%k,(-w)%k
        # Separable block mean, contiguous width reductions first. This
        # avoids an extra padded full-resolution allocation in common
        # 1080p footage (both dimensions divisible by eight).
        padded=np.pad(base,((0,0),(0,ph),(0,pw)),mode="edge") if ph or pw else base
        small=padded.reshape(3,h+ph,(w+pw)//k,k).mean(axis=3)
        small=small.reshape(3,(h+ph)//k,k,(w+pw)//k).mean(axis=2)
        small=np.moveaxis(small,0,-1)
        small=self.reference.blur(self.reference.blur(small))
        if self._clarity_geometry is None or self._clarity_geometry[0]!=(h,w,k):
            def indices(length,count):
                positions=np.clip((np.arange(length,dtype=np.float32)+.5)/k-.5,0.,count-1.)
                left=positions.astype(np.intp)
                return left,np.minimum(left+1,count-1),(positions-left).astype(np.float32)
            self._clarity_geometry=((h,w,k),indices(w,small.shape[1]),indices(h,small.shape[0]))
        _,(left,right,frac),(top,bottom,yfrac)=self._clarity_geometry
        rows=np.take(small,left,axis=1)
        other=np.take(small,right,axis=1)
        other-=rows;other*=frac[None,:,None];rows+=other
        return rows,top,bottom,yfrac

    def _finish(self,rgb,dest,y0,y1,fg,fl,fade,particles,vignette,mask):
        if fade:
            rgb*=fg;rgb+=fl
        if vignette:
            rgb*=1.-vignette*.88*mask[y0:y1][None,:,:]
        if particles:
            grain=self.rng.random((y1-y0,rgb.shape[2]),dtype=np.float32)-.5
            rgb+=grain[None,:,:]*particles*.28
        np.clip(rgb,0.,1.,out=rgb);rgb*=255.;np.rint(rgb,out=rgb)
        dest[y0:y1,:,:3]=np.moveaxis(rgb,0,-1).astype(np.uint8)

    def process(self,rgba,settings):
        h,w=rgba.shape[:2]
        temp,tint,exp,contrast,highlights,brilliance,sat,sharp,clarity,fade,particles,vignette=strengths(settings)
        if not any((highlights,brilliance,sat,sharp,clarity,particles,vignette)) or min(h,w)<=1:
            return self.reference.process(rgba,settings)
        sg,cg,fg,fl=gains(temp,tint,exp,contrast,sat,fade)
        lut=self._lookup(temp,tint,exp,contrast,cg)
        neutral=not any((temp,tint,exp,contrast))
        mask=None
        if vignette:
            if self._vignette is None or self._vignette.shape!=(h,w):
                x=np.linspace(-1.,1.,w,dtype=np.float32)[None,:]
                y=np.linspace(-1.,1.,h,dtype=np.float32)[:,None]
                self._vignette=np.clip((x*x+y*y-.10)/1.40,0.,1.)
            mask=self._vignette
        # A sharpen halo must be read before the previous strip is overwritten.
        # Keep the original final row rather than copying the whole input.
        halo=bool(sharp)
        prior=None
        base=None
        if clarity:
            if self._base is None or self._base.shape!=(3,h,w):
                self._base=np.empty((3,h,w),dtype=np.float32)
            base=self._base
        for y0 in range(0,h,self.rows):
            y1=min(h,y0+self.rows)
            lo=max(0,y0-int(halo));hi=min(h,y1+int(halo))
            strip=rgba[lo:hi]
            if prior is not None and base is None:
                strip=strip.copy();strip[0]=prior
            if halo and base is None and y1<h:
                prior=rgba[y1-1].copy()
            rgb=self._tone(strip,lut,neutral,highlights,brilliance,sat,sg,sharp)
            rgb=rgb[:,y0-lo:y1-lo]
            if base is not None:base[:,y0:y1]=rgb
            else:self._finish(rgb,rgba,y0,y1,fg,fl,fade,particles,vignette,mask)
        if base is not None:
            coarse=self._coarse(base,h,w)
            if coarse is None:
                return self.reference.process(rgba,settings)
            rows,top,bottom,frac=coarse
            for y0 in range(0,h,self.rows):
                y1=min(h,y0+self.rows)
                big=np.take(rows,top[y0:y1],axis=0)
                other=np.take(rows,bottom[y0:y1],axis=0)
                other-=big;other*=frac[y0:y1,None,None];big+=other
                rgb=base[:,y0:y1]
                rgb+=(rgb-np.moveaxis(big,-1,0))*clarity*1.45
                self._finish(rgb,rgba,y0,y1,fg,fl,fade,particles,vignette,mask)


class OpenCVColourProcessor:
    """Optional SIMD colour path using the project's existing OpenCV dependency.

    No approximated/quantized keyframe values. The same floating-point
    curves and replicated-edge sharpen kernel are evaluated on every
    distinct frame. A built-in pixel check disables incompatible builds.
    """
    def __init__(self,reference,cv):
        self.reference=reference
        self.cv=cv
        self.lut_key=None
        self.lut=None

    def supports(self,settings):
        # Spatial clarity, grain and vignette retain the tested tiled path.
        return not any(settings.get(k,0) for k in ("clarity","particles","vignette"))

    def process(self,rgba,settings):
        cv=self.cv
        temp,tint,exp,contrast,highlights,brilliance,sat,sharp,_,fade,_,_=strengths(settings)
        sg,cg,fg,fl=gains(temp,tint,exp,contrast,sat,fade)
        key=(temp,tint,exp,contrast)
        if self.lut_key!=key:
            self.lut=channel_curves(np.arange(256,dtype=np.float32)[:,None]/255.,temp,tint,exp,cg)
            self.lut_key=key
        # Independent channel curves, no neighborhood calculations:
        # one native lookup for all pixels, including unchanged alpha.
        if not any((highlights,brilliance,sat,sharp)):
            lookup=np.empty((1,256,4),dtype=np.uint8)
            lookup[0,:,:3]=np.rint(np.clip(self.lut*fg+fl,0.,1.)*255.).astype(np.uint8)
            lookup[0,:,3]=np.arange(256,dtype=np.uint8)
            rgba[:]=cv.LUT(rgba,lookup)
            return
        rgb_lut=self.lut.reshape(1,256,3)
        h,w=rgba.shape[:2]
        # Keep only strips and one original halo row resident: even 4K
        # sources don't create multiple huge float RGB buffers.
        prior=None
        a=sharp*2.75/8.
        kernel=np.array([[0,-a,0],[-a,1+4*a,-a],[0,-a,0]],np.float32)
        lum_weights=np.array([[.2126,.7152,.0722]],np.float32)
        sat_matrix=np.eye(3,dtype=np.float32)*sg+(1.-sg)*np.repeat(lum_weights,3,axis=0)
        for y0 in range(0,h,96):
            y1=min(h,y0+96);lo=max(0,y0-int(bool(sharp)));hi=min(h,y1+int(bool(sharp)))
            src=rgba[lo:hi]
            if prior is not None:
                src=src.copy();src[0]=prior
            if sharp and y1<h:prior=rgba[y1-1].copy()
            rgb=cv.LUT(cv.cvtColor(src,cv.COLOR_RGBA2RGB),rgb_lut)
            if highlights:
                lum=cv.transform(rgb,lum_weights).reshape(rgb.shape[:2]+(1,))
                rgb+=(lum*lum)*highlights*.48
            if brilliance:
                lum=cv.transform(rgb,lum_weights).reshape(rgb.shape[:2]+(1,))
                rgb+=(1.-lum)**2*brilliance*.36
            if sat:rgb=cv.transform(rgb,sat_matrix)
            np.clip(rgb,0.,1.,out=rgb)
            if sharp:rgb=cv.filter2D(rgb,-1,kernel,borderType=cv.BORDER_REPLICATE)
            rgb=rgb[y0-lo:y1-lo]
            if fade:rgb*=fg;rgb+=fl
            np.clip(rgb,0.,1.,out=rgb);rgb*=255.
            rgba[y0:y1,:,:3]=cv.convertScaleAbs(rgb)

def verified_opencv(reference):
    try:
        import cv2
        # Avoid oversubscribing a dual-core laptop alongside FFmpeg.
        cv2.setNumThreads(1)
        fast=OpenCVColourProcessor(reference,cv2)
        test=np.random.default_rng(42).integers(0,256,(101,63,4),dtype=np.uint8)
        for settings in ({"temperature":23,"exposure":27,"fade":15},
                         {"saturation":37,"contrast":22,"sharpen":70,"exposure":12},
                         {"brilliance":-55,"highlights":90,"temperature":-34,"tint":16,"saturation":-70,"sharpen":150,"fade":25}):
            expected=test.copy();actual=test.copy()
            TiledColourProcessor(reference).process(expected,settings)
            fast.process(actual,settings)
            if np.max(np.abs(expected.astype(np.int16)-actual.astype(np.int16)))>1:
                return None
        return fast
    except Exception:
        # Missing/older OpenCV is not an export failure.
        return None


class FrameAdjuster:
    """Shared cached/direct-export frame grading, with exact duplicate reuse."""
    def __init__(self, enable_gpu=False):
        from widgets.preview_filter import ColourProcessor
        self.reference=ColourProcessor()
        self.colour=TiledColourProcessor(self.reference)
        self.fast_colour=verified_opencv(self.reference)
        self.last_raw=self.last_settings=self.last_adjusted=None
        self.gpu=None
        self.gpu_surface=None
        self.gpu_verified=False
        self.gpu_slow=False
        if enable_gpu:
            from widgets.gpu_colour import GPUColour, create_surface
            self.gpu_surface=create_surface()
            if self.gpu_surface is not None:self.gpu=GPUColour(self.gpu_surface)

    def close(self):
        if self.gpu is not None:self.gpu.close()
        if self.gpu_surface is not None:
            self.gpu_surface.destroy()
            self.gpu_surface.deleteLater()
        self.gpu=self.gpu_surface=None

    def reset(self,seed):
        self.reference.rng=np.random.default_rng(seed)
        self.colour.rng=self.reference.rng
        self.last_raw=self.last_settings=self.last_adjusted=None

    def image(self,frame,settings):
        if not any(settings.values()):return frame
        reusable=not settings.get("particles",0)
        if reusable and frame is self.last_raw and settings==self.last_settings:
            return self.last_adjusted
        # Static grades still use the native FFmpeg pipeline when possible.
        # The GPU shader is useful for per-frame changing spatial/colour
        # effects, but not cheap LUT-only grades. Validate and compare once.
        gpu_result=None
        if (self.gpu is not None and not self.gpu_slow and
            any(settings.get(k,0) for k in ("sharpen","saturation","highlights","brilliance","vignette"))
            and self.gpu.supports(frame,settings)):
            from time import perf_counter
            from widgets.gpu_colour import matches_reference
            key=frame.cacheKey()
            gpu_result=self.gpu.render(frame,settings,key)
            if gpu_result is not None and not self.gpu_verified:
                # Measure a fresh upload/readback after shader warm-up.
                start=perf_counter()
                gpu_result=self.gpu.render(frame,settings,("probe",key))
                gpu_time=perf_counter()-start
                start=perf_counter()
                reference=self._cpu_image(frame,{**settings,"blur":0})
                cpu_time=perf_counter()-start
                if gpu_result is None or not matches_reference(gpu_result,reference) or gpu_time>cpu_time*1.10:
                    self.gpu_slow=True
                    self.gpu.close()
                    gpu_result=None
                else:
                    self.gpu_verified=True
                    print("EXPORT_GPU_COLOR=OpenGL GPU adjustments",flush=True)
        result=gpu_result if gpu_result is not None else self._cpu_image(frame,{**settings,"blur":0})
        if settings.get("blur",0):
            from widgets.media_blur import blur_image
            result=blur_image(result,settings["blur"])
        if reusable:
            self.last_raw,self.last_settings,self.last_adjusted=frame,dict(settings),result
        else:
            self.last_raw=self.last_settings=self.last_adjusted=None
        return result

    def _cpu_image(self,frame,settings):
        result=frame
        if any(v for k,v in settings.items() if k!="blur"):
            result=frame.copy()
            bits=result.bits()
            if hasattr(bits,"setsize"):bits.setsize(result.sizeInBytes())
            rgba=np.frombuffer(bits,dtype=np.uint8,count=result.sizeInBytes()).reshape(
                result.height(),result.bytesPerLine())[:,:result.width()*4].reshape(result.height(),result.width(),4)
            if self.fast_colour is not None and self.fast_colour.supports(settings):
                try:self.fast_colour.process(rgba,settings)
                except Exception:
                    # Retry with the original pixels if a later OpenCV
                    # call fails after processing one or more strips.
                    self.fast_colour=None
                    result=frame.copy()
                    bits=result.bits()
                    if hasattr(bits,"setsize"):bits.setsize(result.sizeInBytes())
                    rgba=np.frombuffer(bits,dtype=np.uint8,count=result.sizeInBytes()).reshape(
                        result.height(),result.bytesPerLine())[:,:result.width()*4].reshape(result.height(),result.width(),4)
                    self.colour.process(rgba,settings)
            else:self.colour.process(rgba,settings)
        return result
