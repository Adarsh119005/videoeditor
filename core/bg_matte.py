"""Shared CPU-only matte arithmetic for the brush preview and final render."""
import numpy as np
from PIL import Image, ImageFilter

RESAMPLE = Image.Resampling


def stroke_labels(strokes, size):
    pixels = np.asarray(strokes.convert("RGBA").resize(size, RESAMPLE.BILINEAR))
    red = (pixels[...,0] > pixels[...,1]) & (pixels[...,3] > 0)
    green = (pixels[...,1] > pixels[...,0]) & (pixels[...,3] > 0)
    return pixels, red, green


def exact_matte(strokes, size, keep_base=True, seed=None):
    pixels, red, green = stroke_labels(strokes, size)
    w,h=size
    if seed is None:
        alpha=np.full((h,w),255 if keep_base else 0,np.float32)
    else:
        alpha=np.asarray(seed.convert("L").resize(size,RESAMPLE.BILINEAR)).astype(np.float32)
    strength=pixels[...,3].astype(np.float32)/255.
    alpha[red] *= 1-strength[red]
    alpha[green] += (255-alpha[green])*strength[green]
    return np.clip(np.rint(alpha),0,255).astype(np.uint8)


def clean_matte(mask, sensitivity=50, feather=1.0):
    """Keep soft edges, suppress weak background haze and near-opaque holes."""
    midpoint=128+(50-max(0,min(100,float(sensitivity))))*1.55
    lo=max(0,midpoint-100)
    hi=min(255,midpoint+100)
    alpha=np.clip((np.asarray(mask,np.float32)-lo)*255/max(1,hi-lo),0,255)
    mat=Image.fromarray(np.rint(alpha).astype(np.uint8),"L")
    if feather>0:
        mat=mat.filter(ImageFilter.GaussianBlur(float(feather)))
    return np.asarray(mat).copy()


def apply_alpha(image, alpha):
    rgba=np.array(image.convert("RGBA"))
    rgba[...,3]=(rgba[...,3].astype(np.uint16)*np.asarray(alpha,np.uint16)//255).astype(np.uint8)
    return Image.fromarray(rgba,"RGBA")


def opaque_matte(mask, sensitivity=60, feather=1.0):
    """Opaque foreground interiors and transparent background, with narrow soft edge.

    This prevents a model's low confidence on solid clothing from becoming
    translucency. Keep multiple connected subjects; fill only tiny enclosed
    holes, never large holes or openings to the frame border.
    """
    raw=np.asarray(mask,dtype=np.uint8)
    threshold=int(np.clip(128+(50-float(sensitivity))*1.8,64,192))
    binary=raw>=threshold
    try:
        from scipy import ndimage as ndi
        structure=np.ones((3,3),bool)
        # A small local expansion restores weak edge pixels. Do not flood
        # across large low-confidence regions into the surrounding background.
        radius=max(1, min(4, round(min(raw.shape)/240)))
        near=ndi.binary_dilation(binary,structure,iterations=radius)
        binary |= near & (raw>=max(32,threshold-32))
        labels,n=ndi.label(binary,structure)
        if n:
            area=np.bincount(labels.ravel())
            min_area=max(4,round(raw.size*.00006))
            good=area>=min_area;good[0]=False
            binary=good[labels]
        filled=ndi.binary_fill_holes(binary)
        holes,n=ndi.label(filled & ~binary,structure)
        if n:
            area=np.bincount(holes.ravel())
            small=area<=max(6,round(raw.size*.00065));small[0]=False
            binary |= small[holes]
    except ImportError:
        pass
    result=Image.fromarray(binary.astype(np.uint8)*255,"L")
    if feather>0:
        result=result.filter(ImageFilter.GaussianBlur(min(5,float(feather))*.65))
    return np.asarray(result).copy()


def recovery_windows(size):
    """Two overlapping full-height views in landscape or full-width views in portrait.
    Each retains most of the scene context. A square frame gets horizontal views.
    """
    w,h=size
    if min(w,h)<32:
        return []
    if w>=h:
        span=max(2,round(w*.68))
        return [(0,0,span,h),(w-span,0,w,h)]
    span=max(2,round(h*.68))
    return [(0,0,w,span),(0,h-span,w,h)]


def merge_recovery(base, tiles, sensitivity=60):
    """Fuse confident crop detections (including separate people) with whole frame.

    Tiles carry original image coordinates. Crop-border confidence is tapered so
    model responses at artificial boundaries don't leave rectangular seams.
    Lower-confidence extensions are permitted only adjacent to a confident subject.
    """
    base=np.asarray(base,dtype=np.uint8)
    result=base.copy()
    h,w=base.shape
    floor=int(np.clip(128+(50-float(sensitivity))*1.8,64,192))
    for box,raw in tiles:
        x0,y0,x1,y1=box
        raw=np.asarray(raw,dtype=np.uint8)
        th,tw=y1-y0,x1-x0
        if raw.shape!=(th,tw):
            raw=np.asarray(Image.fromarray(raw,"L").resize((tw,th),RESAMPLE.BILINEAR))
        edge=max(2,round(min(th,tw)*.04))
        taper=np.ones((th,tw),np.float32)
        if x0>0:
            taper*=np.minimum(1,(np.arange(tw)+1)/edge)[None,:]
        if x1<w:
            taper*=np.minimum(1,(tw-np.arange(tw))/edge)[None,:]
        if y0>0:
            taper*=np.minimum(1,(np.arange(th)+1)/edge)[:,None]
        if y1<h:
            taper*=np.minimum(1,(th-np.arange(th))/edge)[:,None]
        confidence=(raw.astype(np.float32)*taper).astype(np.uint8)
        section=result[y0:y1,x0:x1]
        strong=confidence>=max(180,floor+45)
        # Strong independent detections can recover additional people; small
        # weak detections only extend an existing subject locally.
        try:
            from scipy import ndimage as ndi
            candidate=confidence>=max(42,floor-12)
            labels,n=ndi.label(candidate,np.ones((3,3),bool))
            if n:
                areas=np.bincount(labels.ravel())
                strong_counts=np.bincount(labels[strong],minlength=n+1)
                touched=np.bincount(labels[section>=floor],minlength=n+1)
                accepted=(touched>=max(3,round(base.size*.000015))) | (
                    (areas>=max(16,round(base.size*.00025))) &
                    (strong_counts>=np.maximum(8,areas*.14)))
                accepted[0]=False
                candidate=accepted[labels]
                confidence=np.where(candidate,confidence,0).astype(np.uint8)
            else:
                confidence=np.where(strong,confidence,0).astype(np.uint8)
        except ImportError:
            confidence=np.where(strong,confidence,0).astype(np.uint8)
        np.maximum(section,confidence,out=section)
    return result
