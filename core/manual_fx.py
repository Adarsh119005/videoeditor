"""Clip-local motion interpolation and deterministic visual effects.

All times are output-clock seconds.  Transitions use the outgoing end-frame
and the incoming moving clip, so no timeline/audio duration is removed.
The same FFmpeg filters are used for preview proxies and final rendering.
"""
from core.editing import clip_speed, clip_duration
from core.media import media_kind

MOTION_CHOICES=(('Original frames / repeat','off'),('Frame blending (fast)','blend'),('Better quality (optical flow)','flow'))
EFFECT_CHOICES=(('None','none'),('Shake','shake'),('Glitch / RGB split','glitch'),('Lens distortion','distortion'),('Pulse flash','flash'),('Monochrome','mono'))
TRANSITION_CHOICES=(('None / hard cut','none'),('Frame blend / dissolve','blend'),('Shake','shake'),('Glitch','glitch'),('Distortion','distortion'),('Flash dissolve','flash'))
MODES={v for _,v in MOTION_CHOICES}
EFFECTS={v for _,v in EFFECT_CHOICES}
TRANSITIONS={v for _,v in TRANSITION_CHOICES}

def slow_mode(clip):
    value=clip.get('slow_motion_mode','off')
    return value if value in MODES else 'off'

def effective_motion(clip, global_mode=False):
    if media_kind(clip)!='video':return False
    if 'slow_motion_mode' not in clip:return global_mode
    if clip_speed(clip)>=.999:return False
    return {'off':False,'blend':'blend','flow':'clip_flow'}[slow_mode(clip)]

def preview_motion(clip):
    return effective_motion(clip,False)

def effect(clip):
    v=clip.get('clip_effect','none')
    return v if media_kind(clip)=='video' and v in EFFECTS else 'none'

def transition(clip):
    v=clip.get('incoming_transition','none')
    return v if media_kind(clip)=='video' and v in TRANSITIONS else 'none'

def transition_ms(clip):
    try:v=int(clip.get('transition_ms',250))
    except (TypeError,ValueError,OverflowError):v=250
    return max(60,min(1000,v))

def intensity(clip):
    try:v=int(clip.get('effect_strength',55))
    except (TypeError,ValueError,OverflowError):v=55
    return max(0,min(100,v))

def transition_intensity(clip):
    try:v=int(clip.get('transition_strength',intensity(clip)))
    except (TypeError,ValueError,OverflowError):v=intensity(clip)
    return max(0,min(100,v))

def has_visual(clip):
    return effect(clip)!='none' or transition(clip)!='none'

def signature(clip):
    return (slow_mode(clip),'slow_motion_mode' in clip,effect(clip),transition(clip),transition_ms(clip),intensity(clip),transition_intensity(clip))

def duration_seconds(clip):
    return min(transition_ms(clip)/1000,clip_duration(clip)/1000*.5)

def motion_filter(mode,fps,preview=False):
    if mode=='blend':return f'minterpolate=fps={fps}:mi_mode=blend'
    if mode=='clip_flow':
        # Preview uses a low-resolution working image and smaller search;
        # final export uses the same native motion compensation at HQ.
        search=8 if preview else 16
        mc='obmc' if preview else 'aobmc'
        return (f'minterpolate=fps={fps}:mi_mode=mci:mc_mode={mc}:me_mode=bidir:'
                f'me=epzs:search_param={search}:vsbmc=0:scd=fdiff:scd_threshold=10')
    raise ValueError('Unknown local interpolation mode')

def styled_filters(kind,strength=55,until=None,offset=0.,preserve_alpha=False):
    """Cheap deterministic visual filters; no temporal filter on normal frames.
    Shake is rotational camera shake, glitch is intermittent RGB/chroma shift.
    """
    if kind not in ('shake','glitch','distortion','flash','mono') or strength<=0:return []
    k=strength/100
    clock=f'(t+{max(0.,float(offset)):.7f})'
    enable=f":enable='lt({clock},{until:.7f})'" if until is not None else ''
    envelope=f'max(0,1-{clock}/{max(.001,until):.7f})' if until is not None else '1'
    if kind=='mono':
        return [f"hue=s={1-k:.6f}{enable}"]
    if kind=='flash':
        return [f"eq=brightness='{.24*k:.6f}*pow(max(0,cos(20*{clock})),6)*{envelope}':eval=frame{enable}"]
    if kind=='shake':
        angle=f'{.055*k:.6f}*sin(34*{clock})*{envelope}'
        fill="black@0" if preserve_alpha else "black"
        return [f"rotate=a='{angle}':ow=iw:oh=ih:c={fill}{enable}"]
    if kind=='glitch':
        dx=max(1,round(16*k))
        gate=f'lt(mod({clock},0.20),0.12)'
        if until is not None:gate+=f'*lt({clock},{until:.7f})'
        return [f"chromashift=cbh={dx}:crh={-dx}:cbv={max(1,dx//3)}:crv={-max(1,dx//3)}:edge=smear:enable='{gate}'"]
    fill=":fc=black@0" if preserve_alpha else ""
    return [f"lenscorrection=k1={-.32*k:.6f}:k2={.12*k:.6f}:i=bilinear{fill}{enable}"]

def visual_graph(current,output,clip,previous=None,offset=0.,prefix='fx',preserve_alpha=False):
    """Return FFmpeg filter graph fragments, with named inputs in brackets.

    previous is an optional outgoing frame input. scale2ref makes its size
    match the incoming picture at the same render size. The frozen anchor is
    only visible during the short incoming transition, not the whole clip.
    """
    tr=transition(clip) if previous else 'none';d=duration_seconds(clip)
    parts=[]
    effects=[(effect(clip),None,intensity(clip))]
    if tr not in ('none','blend'):
        effects.append((tr,d,transition_intensity(clip)))
    for i,(kind,until,strength) in enumerate(effects):
        filters=styled_filters(kind,strength,until,offset,preserve_alpha)
        if not filters:continue
        label=f'{prefix}styled{i}'
        if preserve_alpha and kind=='glitch':
            # chromashift can zero or corrupt the alpha plane. Shift only
            # colour and then restore the untouched matte.
            parts.append(f'{current}format=yuva444p,split[{label}rgb][{label}mask]')
            parts.append(f'[{label}mask]alphaextract[{label}a]')
            parts.append(f'[{label}rgb]format=yuv444p,{",".join(filters)}[{label}c]')
            parts.append(f'[{label}c][{label}a]alphamerge[{label}]')
        else:
            parts.append(f'{current}{",".join(filters)}[{label}]')
        current=f'[{label}]'
    if tr!='none' and d>0:
        pix='yuva420p' if preserve_alpha else 'yuv420p'
        parts.append(f'{previous}trim=end_frame=1,setpts=PTS-STARTPTS,setsar=1,format={pix}[{prefix}anchor]')
        # Both inputs are YUV, same SAR and dimensions. Keep the outgoing
        # frame available via blend's frame-sync repeat-last behavior.
        parts.append(f'{current}format={pix}[{prefix}current]')
        parts.append(f'[{prefix}anchor][{prefix}current]scale2ref=w=iw:h=ih:flags=bilinear[{prefix}old][{prefix}new]')
        clock=f'(T+{max(0.,float(offset)):.7f})'
        alpha=f'clip({clock}/{d:.7f},0,1)'
        parts.append(f"[{prefix}new][{prefix}old]blend=all_expr='A*{alpha}+B*(1-{alpha})':shortest=0:repeatlast=1:enable='lt(t+{max(0.,float(offset)):.7f},{d:.7f})'{output}")
    else:
        parts.append(f'{current}null{output}')
    return parts
