"""Timeline render commands. Times are milliseconds; all output options are real."""
import json
import subprocess
from pathlib import Path
from fractions import Fraction
from core.background import resolved_clip,resolved_overlay
from core.editing import duration,main_duration,clip_duration,clip_speed
from core.media import media_kind,IMAGE_EXT
from core.tracks import main_clip_audio_muted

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
    return dict(resolution=res,fps=fps,codec=codec,format=fmt,bitrate=quality,
                audio_format=afmt,audio_bitrate=audio_bitrate,hq_scale=bool(opts.get('hq_scale',False)))

def output_size(project,options=None):
    o=normalized_options(options)
    w,h=SIZES.get(project.get('aspect_ratio'),tuple(project.get('resolution',[1920,1080])))
    if w<=0 or h<=0: w,h=1920,1080
    fac=o['resolution']/min(w,h)
    return max(2,round(w*fac/2)*2),max(2,round(h*fac/2)*2)

def overlay_size(project,options=None):
    w,h=output_size(project,options)
    factor=min(1,540/min(w,h))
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
            if not Path(i.get('path','')).is_file():raise ValueError('Overlay source is missing: '+i.get('name',''))
        if kind=='audio' and not i.get('muted') and not Path(i.get('path','')).is_file():raise ValueError('Audio source is missing: '+i.get('name',''))
        if i['duration']<=0 or i['start']<0:raise ValueError('Invalid layer timing.')

def probe(path,executable):
    r=subprocess.run([executable,'-v','error','-show_streams','-of','json',str(path)],
                     capture_output=True,text=True,check=True)
    return json.loads(r.stdout)['streams']

def motion_filter(optical):
    if optical=='quality':return 'minterpolate=fps=60:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1'
    return 'minterpolate=fps=60:mi_mode=mci:mc_mode=obmc:me_mode=bilat:me=epzs:search_param=12:vsbmc=0'

def needs_composite(project):
    from core.adjustments import DEFAULT_VIDEO
    for c in project.get('clips',[]):
        if media_kind(c)=='image':return True
        if any(c.get('adjustments',{}).values()):return True
        if any(v!=DEFAULT_VIDEO.get(k) for k,v in c.get('video',{}).items()):return True
        if any(frames for group,keys in c.get('keyframes',{}).items()
               if group in ('video','adjustments') for frames in keys.values()):return True
    return False

def video_chain(video,w,h,fps,speed,optical,source_length,image=False,scaler='bicubic'):
    try: source_fps=float(Fraction(video.get('avg_frame_rate','0/1')))
    except (ValueError,ZeroDivisionError):source_fps=0
    # Retiming precedes CFR sampling/interpolation, including slow motion.
    chain=f'setpts=(PTS-STARTPTS)/{speed:.8g}'
    if optical and fps==60 and not image and 0<source_fps*speed<59.9 and source_length*source_fps>=3:
        ww,hh=w,h
        if optical=='fastest':
            factor=min(1,540/min(w,h));ww,hh=max(2,int(w*factor)//2*2),max(2,int(h*factor)//2*2)
        # Minterpolate needs multiple frames and reasonable spatial dimensions.
        if min(int(video.get('width',0)),int(video.get('height',0)),ww,hh)>=32:
            work=(f"scale=w='min(iw,{ww})':h='min(ih,{hh})':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,format=yuv420p")
            chain+=f',{work},tpad=stop_mode=clone:stop_duration=0.25,{motion_filter(optical)}'
    return chain+f',tpad=stop_mode=clone:stop_duration=0.1,fps={fps}'

class Graph:
    def __init__(self,ffmpeg,ffprobe,fps,total):
        self.args=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-y','-filter_complex_threads','2']
        self.ffprobe=ffprobe;self.fps=fps;self.total=total;self.n=0;self.filters=[];self.cache={};self.mix=[]
    def streams(self,path):
        if path not in self.cache:self.cache[path]=probe(path,self.ffprobe)
        return self.cache[path]
    def input(self,path,start,length,image=False):
        i=self.n;self.n+=1
        self.args+=['-threads','2']+(['-loop','1','-framerate',str(self.fps)] if image else ['-ss',str(start)])+['-t',str(length),'-i',str(path)]
        return i
    def audio(self,path,start,length,offset,item,idx=None,required=False,speed=1.0,source_length=None):
        streams=[s for s in self.streams(path) if s['codec_type']=='audio']
        if not streams:
            if required:raise ValueError('No audio stream in '+str(path))
            return
        num=max(0,min(len(streams)-1,int(item.get('audio_track',0))))
        if idx is None:idx=self.input(path,start,source_length if source_length is not None else length*speed)
        label='mix'+str(len(self.mix))
        settings=item.get('audio',item.get('style',{}))
        volume=max(0,float(settings.get('volume',100))/100)
        chain=f'[{idx}:{streams[num]["index"]}]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
        # Keep atempo stages within their high-quality .5–2x range.
        tempo=float(speed)
        while tempo>2.0:
            chain+=',atempo=2.0';tempo/=2
        while tempo<.5:
            chain+=',atempo=0.5';tempo/=.5
        if abs(tempo-1)>1e-6:chain+=f',atempo={tempo:.8g}'
        chain+=f',volume={volume},apad,atrim=duration={length}'
        for key,mode in [('fade_in','in'),('fade_out','out')]:
            d=min(length,max(0,float(settings.get(key,0))))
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
                self.audio(i['path'],i.get('source_in',0)/1000,i['duration']/1000,i['start']/1000,i,required=kind=='audio',speed=clip_speed(i))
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
            g.audio(c['path'],c['in']/1000,length,start,c,speed=clip_speed(c),source_length=(c['out']-c['in'])/1000)
        start+=length
    g.layered_audio(project);g.finish_audio(require=True)
    fmt=o['audio_format'];kbps=str(o['audio_bitrate'])+'k'
    enc={'mp3':['-c:a','libmp3lame','-b:a',kbps],
         'wav':['-c:a','pcm_s16le'],
         'm4a':['-c:a','aac','-b:a',kbps,'-movflags','+faststart'],
         'flac':['-c:a','flac']}[fmt]
    return g.end()+['-map','[a]','-vn','-t',str(total),'-ar','48000','-ac','2']+enc+['-progress','pipe:1','-nostats',str(output)]

def build_command(project,output,ffmpeg,ffprobe,optical=False,options=None,composite=False):
    validate(project,video=True)
    o=normalized_options(options);w,h=output_size(project,o);fps=o['fps'];total=duration_ms(project)/1000
    g=Graph(ffmpeg,ffprobe,fps,total);vlabels=[];start=0
    scaler='lanczos' if o['hq_scale'] else 'bicubic'
    fit=f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags={scaler},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1'
    if composite:
        # The separate worker supplies the already-composited timeline.
        rw,rh=graphics_size(project,o)
        idx=g.n;g.n+=1
        g.args+=['-f','rawvideo','-pixel_format','rgba','-video_size',f'{rw}x{rh}',
                 '-framerate',str(fps),'-i','pipe:0']
        g.filters.append(f'[{idx}:v]scale={w}:{h}:flags={scaler},setsar=1,format=yuv420p[v]')
        v='v'
        for c in project.get('clips',[]):
            length=clip_duration(c)/1000
            if media_kind(c)!='image' and not main_clip_audio_muted(project,c):
                g.audio(c['path'],c['in']/1000,length,start,c,speed=clip_speed(c),
                        source_length=(c['out']-c['in'])/1000)
            start+=length
    else:
        if needs_composite(project):
            raise ValueError('Use the frame compositor for clips with visual effects.')
        for j,c in enumerate(project.get('clips',[])):
            path,mi,mo=resolved_clip(c,strict=True)
            length=clip_duration(c)/1000;source_length=(mo-mi)/1000;speed=clip_speed(c)
            image=Path(path).suffix.lower() in IMAGES
            st=g.streams(path)
            video=next((s for s in st if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),None)
            if not video:raise ValueError('No video stream: '+path)
            idx=g.input(path,mi/1000,source_length,image)
            chain=video_chain(video,w,h,fps,speed,optical,source_length,image,scaler)
            label=f'v{j}'
            # Each segment gets exactly its allotted CFR interval. Extend a short
            # decoder tail rather than create black flashes at transitions.
            g.filters.append(f'[{idx}:{video["index"]}]{chain},{fit},tpad=stop_mode=clone:stop_duration={length},trim=duration={length},setpts=PTS-STARTPTS,format=yuv420p[{label}]')
            vlabels.append(f'[{label}]')
            if media_kind(c)!='image' and not main_clip_audio_muted(project,c):
                same=path==c['path'] and mi==c['in']
                g.audio(c['path'],c['in']/1000,length,start,c,idx=idx if same else None,
                        speed=speed,source_length=(c['out']-c['in'])/1000)
            start+=length
        if total-start>0.000001 or not vlabels:
            j=len(vlabels);length=max(1/fps,total-start)
            g.filters.append(f'color=c=black:s={w}x{h}:r={fps}:d={length},setsar=1,format=yuv420p[v{j}]');vlabels.append(f'[v{j}]')
        g.filters.append(''.join(vlabels)+f'concat=n={len(vlabels)}:v=1:a=0[base]')
        v='base'
        if any(k in ('text','overlay') for k,i in layers(project)):
            rw,rh=graphics_size(project,o);idx=g.n;g.n+=1
            g.args+=['-f','rawvideo','-pixel_format','rgba','-video_size',f'{rw}x{rh}','-framerate',str(fps),'-i','pipe:0']
            g.filters.append(f'[{idx}:v]scale={w}:{h}:flags=bicubic,format=rgba[graphics]')
            g.filters.append('[base][graphics]overlay=shortest=0:eof_action=pass:format=auto,format=yuv420p[v]');v='v'
    g.layered_audio(project);g.finish_audio()
    rate=video_bitrate(project,o)
    enc=['-c:v',CODECS[o['codec']],'-preset','ultrafast','-threads','2','-b:v',f'{rate}k','-maxrate',f'{round(rate*1.4)}k','-bufsize',f'{rate*2}k',
         '-pix_fmt','yuv420p','-r',str(fps),'-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709',
         '-c:a','aac','-b:a',str(o['audio_bitrate'])+'k']
    if o['codec']=='h265':
        enc+=['-x265-params','pools=2:frame-threads=2']
        if o['format'] in ('mp4','mov'):enc+=['-tag:v','hvc1']
    if o['format'] in ('mp4','mov'):enc+=['-movflags','+faststart']
    return g.end()+['-map',f'[{v}]','-map','[a]','-t',str(total)]+enc+['-progress','pipe:1','-nostats',str(output)]
