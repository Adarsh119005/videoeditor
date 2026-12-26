"""Bounded, native-frame-preserving DIS motion interpolation.

Fast presets use two low-resolution grayscale motion fields per adjacent
source pair. Original source frames are never resampled by this module.
Only generated in-between frames are warped. No model download required.
"""
import math
import os
import numpy as np

class FlowError(RuntimeError): pass

def backend():
    if os.environ.get("VIDEOEDITOR_DIS_FLOW","1")=="0":
        return None
    try:
        import cv2
        if not hasattr(cv2, "DISOpticalFlow_create"):
            return None
        return cv2
    except Exception:
        return None

def eligible(mode, fps, source_fps, speed, length, w, h, opaque=True):
    return (mode in ("fast","fastest",True) and fps==60 and opaque
            and 0<source_fps*speed<59.9 and length*source_fps>=3 and min(w,h)>=32)

class MotionStream:
    """Sample retimed CFR source on the requested output frame clock.

    read_source returns one complete RGBA byte buffer or None at EOF. Memory
    is bounded by two frames, motion maps, and a single generated frame.
    """
    def __init__(self, cv, read_source, width, height, source_rate, out_rate, mode):
        self.cv=cv
        self.read_source=read_source
        self.w,self.h=width,height
        self.rate=source_rate/out_rate
        self.mode=mode
        self.k=0
        self.left_index=0
        self.left=None
        self.right=None
        self.eof=False
        self.pair=None
        cv.setNumThreads(2)
        # Avoid GPU/CPU transfer overhead in OpenCV. GPU colour processing is
        # independent; DIS uses optimized native CPU vector instructions.
        try: cv.ocl.setUseOpenCL(False)
        except Exception: pass
        factor=min(1., (256 if mode=="fastest" else 384)/min(width,height))
        self.mw=max(16, round(width*factor));self.mh=max(16,round(height*factor))
        factor=min(1., (540 if mode=="fastest" else 1080)/min(width,height))
        self.ww=max(2,round(width*factor));self.wh=max(2,round(height*factor))
        self.dis=cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_ULTRAFAST if mode=="fastest" else cv.DISOPTICAL_FLOW_PRESET_FAST)
        self.grid_x=np.arange(self.ww,dtype=np.float32)[None,:]
        self.grid_y=np.arange(self.wh,dtype=np.float32)[:,None]

    def _get(self):
        if self.eof:return None
        data=self.read_source()
        if data is None:self.eof=True
        return data

    def _array(self, data):
        return np.frombuffer(data,dtype=np.uint8).reshape(self.h,self.w,4)

    def _prepare(self):
        cv=self.cv
        if self.right is None or self.left==self.right:
            self.pair=("same",)
            return
        a,b=self._array(self.left),self._array(self.right)
        ga=cv.cvtColor(cv.resize(a,(self.mw,self.mh),interpolation=cv.INTER_AREA),cv.COLOR_RGBA2GRAY)
        gb=cv.cvtColor(cv.resize(b,(self.mw,self.mh),interpolation=cv.INTER_AREA),cv.COLOR_RGBA2GRAY)
        # Scene cuts should not morph unrelated pictures. A large average
        # pixel change combined with histogram change is a conservative cut.
        diff=float(cv.mean(cv.absdiff(ga,gb))[0])
        ha=cv.calcHist([ga],[0],None,[32],[0,256])
        hb=cv.calcHist([gb],[0],None,[32],[0,256])
        cv.normalize(ha,ha,alpha=1,norm_type=cv.NORM_L1)
        cv.normalize(hb,hb,alpha=1,norm_type=cv.NORM_L1)
        if diff>40 and (diff>72 or cv.compareHist(ha,hb,cv.HISTCMP_BHATTACHARYYA)>.39):
            self.pair=("cut",)
            return
        forward=self.dis.calc(ga,gb,None)
        backward=self.dis.calc(gb,ga,None)
        if forward is None or backward is None or not np.isfinite(forward).all() or not np.isfinite(backward).all():
            raise FlowError("DIS returned invalid motion")
        # Retain only working-resolution frames/maps for this pair.
        if (self.ww,self.wh)!=(self.w,self.h):
            a=cv.resize(a,(self.ww,self.wh),interpolation=cv.INTER_AREA)
            b=cv.resize(b,(self.ww,self.wh),interpolation=cv.INTER_AREA)
        self.pair=("motion",a,b,forward,backward)

    def _warp(self,img,flow,fraction):
        cv=self.cv
        # Inverse sampling approximation from adjacent forward/backward
        # fields. Scale vector lengths as well as the field dimensions.
        maps=cv.resize(flow,(self.ww,self.wh),interpolation=cv.INTER_LINEAR)
        maps[:,:,0]*=-fraction*self.ww/self.mw
        maps[:,:,1]*=-fraction*self.wh/self.mh
        maps[:,:,0]+=self.grid_x
        maps[:,:,1]+=self.grid_y
        return cv.remap(img,maps,None,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)

    def next_bytes(self):
        try:
            if self.left is None:
                self.left=self._get()
                if self.left is None:return None
                self.right=self._get()
            position=self.k*self.rate
            self.k+=1
            index=int(math.floor(position+1e-7))
            t=max(0.,min(1.,position-index))
            while self.left_index<index and self.right is not None:
                self.left=self.right
                self.right=self._get()
                self.left_index+=1
                self.pair=None
            if self.right is None or t<1e-6:return self.left
            if t>1.-1e-6:return self.right
            if self.pair is None:self._prepare()
            kind=self.pair[0]
            if kind=="same":return self.left
            if kind=="cut":return self.left if t<.5 else self.right
            _,a,b,fwd,back=self.pair
            wa=self._warp(a,fwd,t)
            wb=self._warp(b,back,1.-t)
            image=self.cv.addWeighted(wa,1.-t,wb,t,0.)
            if (self.ww,self.wh)!=(self.w,self.h):
                image=self.cv.resize(image,(self.w,self.h),interpolation=self.cv.INTER_LINEAR)
            return image.tobytes()
        except FlowError:raise
        except Exception as exc:raise FlowError(str(exc)) from exc
