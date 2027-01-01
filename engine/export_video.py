"""Timeline render commands. Times are milliseconds; all output options are real."""
import json
import sys
import subprocess
from pathlib import Path
from fractions import Fraction
from core.background import resolved_clip,resolved_overlay
from core.editing import duration,main_duration,clip_duration,clip_speed
from core.media import media_kind,IMAGE_EXT
from core.tracks import main_clip_audio_muted
from core.audio_mix import clip_gain,fade_lengths,main_audio_track
from core import manual_fx as mfx

IMAGES=IMAGE_EXT
SIZES={'16:9':(1920,1080),'9:16':(1080,1920),'1:1':(1080,1080),'4:3':(1440,1080),'3:4':(1080,1440),'4:5':(1080,1350),'21:9':(2520,1080)}
VIDEO_FORMATS={'mp4','mov','mkv'}
AUDIO_FORMATS={'mp3','wav','m4a','flac'}
CODECS={'h264':'libx264','h265':'libx265'}
RESOLUTIONS=(480,720,1080,1440,2160)
FPS_OPTIONS=(24,25,30,50,60)

def layers(project):
    return [(t['type'],i) for t in project.get('tracks',[]) for i in t.get('items',[])
            if not (t.get('hidden') and t['type'] in ('text','overlay'))
            and not (t.get('muted') and t['type']=='audio')]

def duration_ms(project):
    return duration(project)

def normalized_options(options=None):
    opts=dict(options or {})
    res=int(opts.get('resolution',1080));fps=int(opts.get('fps',60))
    codec=str(opts.get('codec','h264'));fmt=str(opts.get('format','mp4'))
    afmt=str(opts.get('audio_format','mp3'))
    if res not in RESOLUTIONS or fps not in FPS_OPTIONS or codec not in CODECS or fmt not in VIDEO_FORMATS or afmt not in AUDIO_FORMATS:
        raise ValueError('Unsupported export option.')
    quality=opts.get('bitrate','recommended')
    if quality not in ('compact','recommended','high'): raise ValueError('Unsupported bitrate preset.')
    audio_bitrate=int(opts.get('audio_bitrate',192))
    if audio_bitrate not in (128,192,256,320): raise ValueError('Unsupported audio bitrate.')
    encoder=opts.get("encoder","auto")
    if encoder not in ("auto","cpu"):raise ValueError("Unsupported encoder mode.")
    render_mode=opts.get("render_mode","fast")
    if render_mode not in ("fast","accurate"):raise ValueError("Unsupported render mode.")
    return dict(resolution=res,fps=fps,codec=codec,format=fmt,bitrate=quality,encoder=encoder,render_mode=render_mode,
                audio_format=afmt,audio_bitrate=audio_bitrate,hq_scale=bool(opts.get('hq_scale',False)))

def output_size(project,options=None):
    o=normalized_options(options)
    w,h=SIZES.get(project.get('aspect_ratio'),tuple(project.get('resolution',[1920,1080])))
    if w<=0 or h<=0: w,h=1920,1080
    fac=o['resolution']/min(w,h)
    return max(2,round(w*fac/2)*2),max(2,round(h*fac/2)*2)

def overlay_size(project,options=None):
    w,h=output_size(project,options)
    factor=min(1,360/min(w,h))
    return max(2,round(w*factor/2)*2),max(2,round(h*factor/2)*2)

def graphics_size(project,options=None):
    # Graphics are composed at up to 1080p, avoiding enormous 4K pipe frames.
    w,h=output_size(project,options);factor=min(1,1080/min(w,h))
    return max(2,round(w*factor/2)*2),max(2,round(h*factor/2)*2)

def video_bitrate(project,options=None):
    o=normalized_options(options);w,h=output_size(project,o)
    base=8000*(w*h/(1920*1080))*((o['fps']/30)**.55)
    base*=dict(compact=.60,recommended=1.,high=1.6)[o['bitrate']]
    if o['codec']=='h265': base*=.72
    return max(500,round(base))

def validate(project,video=True):
    if duration_ms(project)<=0:raise ValueError('Timeline is empty.')
    for c in project.get('clips',[]):
        if c['out']<=c['in']:raise ValueError('Invalid clip duration.')
        if media_kind(c)=='audio':raise ValueError('Audio is on the video track. Reopen the project to repair the timeline.')
        if not video: continue
        resolved_clip(c,strict=True)
        if not Path(c.get('path','')).is_file():
            raise ValueError('Main video source is missing: '+c.get('name',''))
    for kind,i in layers(project):
        if kind not in ('text','overlay','audio'):raise ValueError('Unsupported track: '+kind)
        if kind=='overlay' and video:
            if media_kind(i) not in ('video','image'):raise ValueError('Invalid overlay media.')
            if media_kind(i)=='image':resolved_overlay(i,strict=True)
            elif i.get('bg_removal'):
                from core.overlays import timing_clip
                resolved_clip(timing_clip(i),strict=True)
            if not Path(i.get('path','')).is_file():raise ValueError('Overlay source is missing: '+i.get('name',''))
        if kind=='audio' and not i.get('muted') and not Path(i.get('path','')).is_file():raise ValueError('Audio source is missing: '+i.get('name',''))
        if i['duration']<=0 or i['start']<0:raise ValueError('Invalid layer timing.')

def probe(path,executable):
    r=subprocess.run([executable,'-v','error','-show_streams','-of','json',str(path)],
                     capture_output=True,text=True,check=True)
    return json.loads(r.stdout)['streams']

def motion_filter(optical):
    if optical=='quality':return 'minterpolate=fps=60:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1'
    search=4 if optical=='fastest' else 8
    return f'minterpolate=fps=60:mi_mode=mci:mc_mode=obmc:me_mode=bilat:me=epzs:search_param={search}:vsbmc=0'

def needs_composite(project):
    from core.adjustments import DEFAULT_VIDEO
    from core.keyframes import constant_group
    for c in project.get('clips',[]):
        if media_kind(c)=='image':return True
        grade=constant_group(c,"adjustments");transform=constant_group(c,"video")
        if grade is None or any(grade.values()):return True
        if transform is None or any(v!=DEFAULT_VIDEO.get(k) for k,v in transform.items()):return True
    return False

def video_chain(video,w,h,fps,speed,optical,source_length,image=False,scaler='bicubic'):
    try: source_fps=float(Fraction(video.get('avg_frame_rate','0/1')))
    except (ValueError,ZeroDivisionError):source_fps=0
    # Retiming precedes CFR sampling/interpolation, including slow motion.
    chain=f'setpts=(PTS-STARTPTS)/{speed:.8g}'
    local=optical in ('blend','clip_flow')
    if optical and (local or fps==60) and not image and 0<source_fps*speed<fps-.1 and source_length*source_fps>=3:
        ww,hh=w,h
        if optical=='fastest':
            factor=min(1,540/min(w,h));ww,hh=max(2,int(w*factor)//2*2),max(2,int(h*factor)//2*2)
        elif optical=='clip_flow':
            factor=min(1,960/max(w,h));ww,hh=max(32,int(w*factor)//2*2),max(32,int(h*factor)//2*2)
        # Native-size original frames outside this slowed clip are untouched.
        if min(int(video.get('width',0)),int(video.get('height',0)),ww,hh)>=32:
            if optical!='blend':
                work=(f"scale=w='min(iw,{ww})':h='min(ih,{hh})':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,format=yuv420p")
                chain+=','+work
            else:chain+=',format=yuv420p'
            chain+=f',tpad=stop_mode=clone:stop_duration=0.3,{mfx.motion_filter(optical,fps) if local else motion_filter(optical)}'
    return chain+f',tpad=stop_mode=clone:stop_duration=0.1,fps={fps}'

def native_pan_zoom(item):
    """FFmpeg fast path for opaque, non-rotated pan/zoom only.

    Evaluate the same piecewise linear keyframe clock as the Qt renderer.
    Arbitrary rotation, opacity, nonfinite/out-of-range settings and more
    complicated geometry remain on the original compositor.
    """
    from core.keyframes import get_keyframes
    from core.adjustments import DEFAULT_VIDEO
    import math
    base=item.get("video",{})
    keys=item.get("keyframes",{}).get("video",{})
    if any(k not in DEFAULT_VIDEO for k in set(base)|set(keys)):return None
    def values(key):
        frames=get_keyframes(item,"video",key)
        return [float(f["value"]) for f in frames] if frames else [float(base.get(key,DEFAULT_VIDEO[key]))]
    if any(v!=0 for v in values("rotation")) or any(v!=100 for v in values("opacity")):return None
    # Dynamic scale makes FFmpeg reconfigure its resampler every frame;
    # benchmarks showed this can be slower than Qt's affine rasterizer.
    # Keep smoothly animated zoom with the compositor, but native fixed
    # zoom + animated pan avoids this reconfiguration.
    zoom_values=values("scale")
    if any(v!=zoom_values[0] for v in zoom_values[1:]):return None
    if any(not math.isfinite(v) or not lo<=v<=hi for key,lo,hi in
           (("scale",10,200),("x",-100,100),("y",-100,100)) for v in values(key)):return None
    if any(len(keys.get(k,[]))>48 for k in ("scale","x","y")):return None
    def expression(key):
        frames=get_keyframes(item,"video",key)
        vals=values(key)
        if not frames or all(v==vals[0] for v in vals):return f"{vals[0]:.12g}"
        times=[float(f["time"])/1000 for f in frames]
        if not all(math.isfinite(t) for t in times) or any(b<=a for a,b in zip(times,times[1:])):raise ValueError("Invalid keyframe times")
        expr=f"{vals[-1]:.12g}"
        for i in range(len(times)-2,-1,-1):
            t0,t1=times[i:i+2];v0,v1=vals[i:i+2]
            segment=f"({v0:.12g}+({v1-v0:.12g})*(t-({t0:.12g}))/({t1-t0:.12g}))"
            expr=f"if(lt(t,{t1:.12g}),{segment},{expr})"
        return f"if(lte(t,{times[0]:.12g}),{vals[0]:.12g},{expr})"
    try:return tuple(expression(k) for k in ("scale","x","y"))
    except (ValueError,TypeError,OverflowError):return None


class Graph:
    def __init__(self,ffmpeg,ffprobe,fps,total):
        from engine.export_encoder import cpu_threads
        self.args=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-y','-filter_complex_threads',str(cpu_threads())]
        self.ffprobe=ffprobe;self.fps=fps;self.total=total;self.n=0;self.filters=[];self.cache={};self.mix=[]
    def streams(self,path):
        if path not in self.cache:self.cache[path]=probe(path,self.ffprobe)
        return self.cache[path]
    def input(self,path,start,length,image=False,audio_only=False):
        i=self.n;self.n+=1
        self.args+=['-threads','2']+(['-vn','-sn','-dn'] if audio_only else [])+(['-loop','1','-framerate',str(self.fps)] if image else ['-ss',str(start)])+['-t',str(length),'-i',str(Path(path).resolve())]
        return i
    def audio(self,path,start,length,offset,item,idx=None,required=False,speed=1.0,source_length=None,track=None):
        streams=[s for s in self.streams(path) if s['codec_type']=='audio']
        if not streams:
            if required:raise ValueError('No audio stream in '+str(path))
            return
        num=max(0,min(len(streams)-1,int(item.get('audio_track',0))))
        if idx is None:idx=self.input(path,start,source_length if source_length is not None else length*speed,audio_only=True)
        label='mix'+str(len(self.mix))
        volume=clip_gain(item,track)
        chain=f'[{idx}:{streams[num]["index"]}]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
        # Keep atempo stages within their high-quality .5–2x range.
        tempo=float(speed)
        while tempo>2.0:
            chain+=',atempo=2.0';tempo/=2
        while tempo<.5:
            chain+=',atempo=0.5';tempo/=.5
        if abs(tempo-1)>1e-6:chain+=f',atempo={tempo:.8g}'
        chain+=f',volume={volume},apad,atrim=duration={length}'
        for d,mode in zip(fade_lengths(item,length),("in","out")):
            if d:chain+=f',afade=t={mode}:st={0 if mode=="in" else length-d}:d={d}'
        chain+=f',adelay={max(0,round(offset*1000))}:all=1'
        self.filters.append(chain+f'[{label}]');self.mix.append(f'[{label}]')
    def layered_audio(self,project):
        # Mute belongs to the actual track, even for older items missing a
        # stored track ID. It does not remove video overlays from the picture.
        for track in project.get('tracks',[]):
            kind=track.get('type')
            if track.get('muted') or (kind=='overlay' and track.get('hidden')):
                continue
            if kind not in ('audio','overlay'):
                continue
            for i in track.get('items',[]):
                if kind=='audio':
                    if i.get('muted'):continue
                elif media_kind(i)=='video':
                    if i.get('muted',True):continue
                else:continue
                self.audio(i['path'],i.get('source_in',0)/1000,i['duration']/1000,i['start']/1000,i,required=kind=='audio',speed=clip_speed(i),track=track)
    def finish_audio(self,require=False):
        if require and not self.mix:raise ValueError('There is no audible audio in this timeline.')
        self.filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={self.total}[silence]')
        labels=['[silence]']+self.mix
        self.filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.95:level=0:latency=1[a]')
    def end(self):return self.args+['-filter_complex',';'.join(self.filters)]

def build_audio_command(project,output,ffmpeg,ffprobe,options=None):
    validate(project,video=False);o=normalized_options(options);total=duration_ms(project)/1000
    g=Graph(ffmpeg,ffprobe,o['fps'],total);start=0
    for c in project.get('clips',[]):
        length=clip_duration(c)/1000
        # Audio-only export ignores visual BG/cache/filter settings, and uses
        # the original selected audio stream, trim and timeline offset.
        if media_kind(c)!='image' and not main_clip_audio_muted(project,c):
            g.audio(c['path'],c['in']/1000,length,start,c,speed=clip_speed(c),source_length=(c['out']-c['in'])/1000,track=main_audio_track(project))
        start+=length
    g.layered_audio(project);g.finish_audio(require=True)
    fmt=o['audio_format'];kbps=str(o['audio_bitrate'])+'k'
    enc={'mp3':['-c:a','libmp3lame','-b:a',kbps],
         'wav':['-c:a','pcm_s16le'],
         'm4a':['-c:a','aac','-b:a',kbps,'-movflags','+faststart'],
         'flac':['-c:a','flac']}[fmt]
    return g.end()+['-map','[a]','-vn','-t',str(total),'-ar','48000','-ac','2']+enc+['-progress','pipe:1','-nostats',str(output)]

def build_command(project,output,ffmpeg,ffprobe,optical=False,options=None,composite=False,
                  encoder=None,native_grades=None,native_transforms=None,video_only=False,graphics_manifest=None,duration_override_ms=None,previous_clip_context=None):
    validate(project,video=True)
    o=normalized_options(options);w,h=output_size(project,o);fps=o['fps'];total=(duration_ms(project) if duration_override_ms is None else duration_override_ms)/1000
    g=Graph(ffmpeg,ffprobe,fps,total);vlabels=[];start=0
    scaler='lanczos' if o['hq_scale'] else 'bicubic'
    rgb_format='rgb24' if o['render_mode']=='fast' else 'rgba'
    fit=f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags={scaler},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1'
    if composite:
        # The separate worker supplies the already-composited timeline.
        rw,rh=graphics_size(project,o)
        idx=g.n;g.n+=1
        g.args+=['-f','rawvideo','-pixel_format',('bgra' if sys.byteorder=='little' else 'argb'),'-video_size',f'{rw}x{rh}',
                 '-framerate',str(fps),'-i','pipe:0']
        output_format='nv12' if encoder and encoder.endswith('_qsv') else 'yuv420p'
        g.filters.append(f'[{idx}:v]scale={w}:{h}:flags={scaler},setsar=1,format={output_format}[v]')
        v='v'
        for c in project.get('clips',[]):
            length=clip_duration(c)/1000
            if not video_only and media_kind(c)!='image' and not main_clip_audio_muted(project,c):
                g.audio(c['path'],c['in']/1000,length,start,c,speed=clip_speed(c),
                        source_length=(c['out']-c['in'])/1000,track=main_audio_track(project))
            start+=length
    else:
        if needs_composite(project) and native_grades is None:
            raise ValueError('Use the frame compositor for clips with visual effects.')
        for j,c in enumerate(project.get('clips',[])):
            path,mi,mo=resolved_clip(c,strict=True)
            length=clip_duration(c)/1000;source_length=(mo-mi)/1000;speed=clip_speed(c)
            image=Path(path).suffix.lower() in IMAGES
            clip_optical=mfx.effective_motion(c,optical)
            previous=project['clips'][j-1] if j else previous_clip_context
            st=g.streams(path)
            video=next((s for s in st if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),None)
            if not video:raise ValueError('No video stream: '+path)
            idx=g.input(path,mi/1000,source_length,image)
            if native_grades is not None:
                rw,rh=graphics_size(project,o)
                vw,vh=int(video["width"]),int(video["height"])
                factor=min(1,rw/vw,rh/vh)
                dw,dh=max(2,round(vw*factor/2)*2),max(2,round(vh*factor/2)*2)
                chain=video_chain(video,dw,dh,fps,speed,clip_optical,source_length,image,scaler)
                scale=f'scale={dw}:{dh}:flags={scaler},setsar=1'
                grade=native_grades[j]
                if not clip_optical and chain.endswith(f",fps={fps}"):
                    chain=chain.rsplit(",",1)[0]+","+scale+(","+grade if grade else "")+f",fps={fps}"
                else:
                    chain+=","+scale+(","+grade if grade else "")
                # Native pan/zoom uses a black canvas, so a move/zoom-out
                # never smears pixels at the edges. Retain RGB until scaling.
                zoom,x,y=native_transforms[j] if native_transforms else ("100","0","0")
                if (zoom,x,y)!=("100","0","0") or (dw,dh)!=(rw,rh):
                    fit_factor=min(rw/dw,rh/dh)
                    fw,fh=dw*fit_factor,dh*fit_factor
                    # FFmpeg renders each frame from the same CFR timeline.
                    # Bicubic resampling and integer-pixel geometry can
                    # differ slightly from the Qt subpixel rasterizer.
                    chain+=f",format=rgba,scale=w='max(2,round({fw:.12g}*({zoom})/100))':h='max(2,round({fh:.12g}*({zoom})/100))':eval=init:flags={scaler},setsar=1"
                    g.filters.append(f'[{idx}:{video["index"]}]{chain}[scaled{j}]')
                    g.filters.append(f'color=c=black:s={rw}x{rh}:r={fps}:d={length+.3},format=rgba[canvas{j}]')
                    g.filters.append(f"[canvas{j}][scaled{j}]overlay=x='(W-w)/2+W*({x})/100':y='(H-h)/2+H*({y})/100':format=rgb:shortest=1[transformed{j}]")
                    source_label=f'[transformed{j}]'
                    chain='format=rgba'
                else:source_label=f'[{idx}:{video["index"]}]'
                chain+=f',format={rgb_format},tpad=stop_mode=clone:stop_duration=0.2'
                segment_fit='setsar=1'
            else:
                chain=video_chain(video,w,h,fps,speed,clip_optical,source_length,image,scaler)
                segment_fit=fit
                source_label=f'[{idx}:{video["index"]}]'
            label=f'v{j}'
            # Each segment gets exactly its allotted CFR interval. Extend a short
            # decoder tail rather than create black flashes at transitions.
            segment_format=rgb_format if native_grades is not None else 'yuv420p'
            formatted=f'{source_label}{chain},{segment_fit},tpad=stop_mode=clone:stop_duration={length},trim=duration={length},setpts=PTS-STARTPTS,format={segment_format}'
            if not image and mfx.has_visual(c):
                prev_label=None
                if previous is not None and mfx.transition(c)!='none':
                    pp,pi,po=resolved_clip(previous,strict=True)
                    still=media_kind(previous)=='image'
                    anchor=max(pi,po-45)
                    pn=g.input(pp,0 if still else anchor/1000,.12,still)
                    prev_label=f'[{pn}:V:0]'
                g.filters.append(formatted+f'[preFX{j}]')
                g.filters.extend(mfx.visual_graph(f'[preFX{j}]',f'[postFX{j}]',c,prev_label,prefix=f'fx{j}'))
                g.filters.append(f'[postFX{j}]format={segment_format}[{label}]')
            else:g.filters.append(formatted+f'[{label}]')
            vlabels.append(f'[{label}]')
            if not video_only and media_kind(c)!='image' and not main_clip_audio_muted(project,c):
                same=path==c['path'] and mi==c['in']
                g.audio(c['path'],c['in']/1000,length,start,c,idx=idx if same else None,
                        speed=speed,source_length=(c['out']-c['in'])/1000,track=main_audio_track(project))
            start+=length
        if total-start>0.000001 or not vlabels:
            j=len(vlabels);length=max(1/fps,total-start)
            bw,bh=graphics_size(project,o) if native_grades is not None else (w,h)
            bf=rgb_format if native_grades is not None else 'yuv420p'
            g.filters.append(f'color=c=black:s={bw}x{bh}:r={fps}:d={length},setsar=1,format={bf}[v{j}]');vlabels.append(f'[v{j}]')
        g.filters.append(''.join(vlabels)+f'concat=n={len(vlabels)}:v=1:a=0[base]')
        v='base'
        if graphics_manifest or any(k in ('text','overlay') for k,i in layers(project)):
            rw,rh=graphics_size(project,o);idx=g.n;g.n+=1
            if graphics_manifest:
                g.args+=['-threads','2','-f','concat','-safe','0','-i',str(Path(graphics_manifest).resolve())]
                g.filters.append(f'[{idx}:v]fps={fps}:start_time=0,format=rgba[graphicframes]')
                glabel='graphicframes'
            else:
                g.args+=['-f','rawvideo','-pixel_format','rgba','-video_size',f'{rw}x{rh}','-framerate',str(fps),'-i','pipe:0']
                glabel=f'{idx}:v' 
            if native_grades is not None:
                # Blend graphics at the same internal canvas size as the
                # original compositor, then upscale the finished frame.
                g.filters.append(f'[base][{glabel}]overlay=shortest=0:eof_action=pass:format=rgb[combined]')
                v='combined'
            else:
                g.filters.append(f'[{glabel}]scale={w}:{h}:flags=bicubic,format=rgba[graphics]')
                g.filters.append('[base][graphics]overlay=shortest=0:eof_action=pass:format=auto,format=yuv420p[v]');v='v'
        if native_grades is not None:
            g.filters.append(f'[{v}]scale={w}:{h}:flags={scaler},setsar=1,format=yuv420p[final]')
            v='final'
    if not video_only:
        g.layered_audio(project);g.finish_audio()
    rate=video_bitrate(project,o)
    from engine.export_encoder import encoder_args
    enc=encoder_args(o,rate,encoder)+['-r',str(fps),'-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709',
         '-c:a','aac','-b:a',str(o['audio_bitrate'])+'k']
    if o['codec']=='h265':
        if o['format'] in ('mp4','mov'):enc+=['-tag:v','hvc1']
    if o['format'] in ('mp4','mov'):
        enc+=['-video_track_timescale','90000']
        if not video_only:enc+=['-movflags','+faststart']
    maps=['-map',f'[{v}]']+(['-an'] if video_only else ['-map','[a]'])
    return g.end()+maps+['-t',str(total)]+enc+['-progress','pipe:1','-nostats',str(output)]


def build_batch_mux_command(project,manifest,output,ffmpeg,ffprobe,options=None):
    """Join already encoded video batches without rendering a second time;
    mix original audio once on its original global project clock."""
    o=normalized_options(options);total=duration_ms(project)/1000
    g=Graph(ffmpeg,ffprobe,o["fps"],total)
    g.args+=["-f","concat","-safe","0","-i",str(Path(manifest).resolve())]
    g.n=1
    start=0.
    for c in project.get("clips",[]):
        length=clip_duration(c)/1000
        if media_kind(c)!="image" and not main_clip_audio_muted(project,c):
            g.audio(c["path"],c["in"]/1000,length,start,c,speed=clip_speed(c),
                    source_length=(c["out"]-c["in"])/1000,track=main_audio_track(project))
        start+=length
    g.layered_audio(project);g.finish_audio()
    enc=["-c:v","copy","-c:a","aac","-b:a",str(o["audio_bitrate"])+"k"]
    if o["format"] in ("mp4","mov"):
        enc+=["-movflags","+faststart","-video_track_timescale","90000"]
        if o["codec"]=="h265":enc+=["-tag:v","hvc1"]
    return g.end()+["-map","0:v:0","-map","[a]","-t",str(total)]+enc+["-progress","pipe:1","-nostats",str(output)]
