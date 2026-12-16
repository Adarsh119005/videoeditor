"""Layered FFmpeg export. All timeline times are milliseconds."""
import json
import subprocess
from pathlib import Path
from fractions import Fraction

IMAGES = {'.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff','.gif'}
SIZES = {'16:9':(1920,1080),'9:16':(1080,1920),'1:1':(1080,1080),'4:3':(1440,1080),'3:4':(1080,1440),'4:5':(1080,1350),'21:9':(2520,1080)}

def layers(project):
    return [(t['type'], i) for t in project.get('tracks',[]) for i in t.get('items',[])]

def duration_ms(project):
    return max([sum(c['out']-c['in'] for c in project.get('clips',[]))]+[i['start']+i['duration'] for _,i in layers(project)])

def validate(project):
    from core.adjustments import DEFAULT_VIDEO
    if duration_ms(project)<=0: raise ValueError('Timeline is empty.')
    for c in project.get('clips',[]):
        if c['out']<=c['in']: raise ValueError('Invalid clip duration.')
        if any(frames for g in c.get('keyframes',{}).values() for frames in g.values()): raise ValueError('Main video keyframes are not yet supported in export.')
        if any(c.get('adjustments',{}).values()) or c.get('speed',1)!=1 or any(v!=DEFAULT_VIDEO.get(k) for k,v in c.get('video',{}).items()): raise ValueError('Main video transforms, color adjustments and speed are not yet supported in export.')
    for kind,i in layers(project):
        if kind not in ('text','overlay','audio'): raise ValueError('Unsupported track: '+kind)
        if kind=='overlay' and i.get('media_type')!='image': raise ValueError('Video overlays are not yet supported in export.')
        if i['duration']<=0 or i['start']<0: raise ValueError('Invalid layer timing.')

def probe(path, executable):
    result=subprocess.run([executable,'-v','error','-show_streams','-of','json',str(path)],capture_output=True,text=True,check=True)
    return json.loads(result.stdout)['streams']

def overlay_size(project):
    w,h=SIZES.get(project.get('aspect_ratio'),(1920,1080))
    return max(2,round(w*540/h/2)*2),540

def motion_filter(optical):
    """CPU motion interpolation presets; old boolean True uses Fast."""
    if optical == 'quality':
        return 'minterpolate=fps=60:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1'
    return ('minterpolate=fps=60:mi_mode=mci:mc_mode=obmc:'
            'me_mode=bilat:me=epzs:search_param=12:vsbmc=0')


def build_command(project, output, ffmpeg, ffprobe, optical):
    validate(project)
    w,h=SIZES.get(project.get('aspect_ratio'),(1920,1080)); total=duration_ms(project)/1000
    args=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-y','-filter_complex_threads','2']; f=[]; labels=[]; n=0; cache={}
    def streams(path):
        if path not in cache: cache[path]=probe(path,ffprobe)
        return cache[path]
    def input_file(path,start,length,image=False):
        nonlocal n
        idx=n; n+=1
        args.extend((['-loop','1','-framerate','60'] if image else ['-ss',str(start)])+['-t',str(length),'-i',path]); return idx
    def silence(label,length): f.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={length}[{label}]')
    def audio_chain(src,label,length,settings):
        volume=max(0,float(settings.get('volume',100))/100)
        chain=f'{src}asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={volume},apad,atrim=duration={length}'
        for key,mode in [('fade_in','in'),('fade_out','out')]:
            d=min(length,max(0,float(settings.get(key,0))))
            if d: chain+=f',afade=t={mode}:st={0 if mode=="in" else length-d}:d={d}'
        f.append(chain+f'[{label}]')
    main=0
    for j,c in enumerate(project.get('clips',[])):
        path=c['path']; length=(c['out']-c['in'])/1000; main+=length; image=Path(path).suffix.lower() in IMAGES
        st=streams(path); video=next((s for s in st if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),None)
        if not video: raise ValueError('No video stream: '+path)
        idx=input_file(path,c['in']/1000,length,image)
        try: fps=float(Fraction(video.get('avg_frame_rate','0/1')))
        except (ValueError,ZeroDivisionError): fps=0
        use_flow=bool(optical) and not image and 0<fps<59.9
        # The expensive motion search operates before upscaling or adding black bars.
        # Shrink sources larger than the final canvas, but do not enlarge small sources.
        # In the optional fastest mode the working image is capped at 540p-equivalent.
        fit=f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1'
        if use_flow:
            work_w,work_h=w,h
            if optical == 'fastest':
                # Cap the 16:9/portrait/square canvas proportionally, preserving ratio.
                factor=min(1,540/min(w,h))
                work_w,work_h=max(2,int(w*factor)//2*2),max(2,int(h*factor)//2*2)
            work=(f"scale=w='min(iw,{work_w})':h='min(ih,{work_h})':"
                  "force_original_aspect_ratio=decrease:force_divisible_by=2,"
                  "setsar=1,format=yuv420p")
            chain=f'{work},tpad=stop_mode=clone:stop_duration=0.2,{motion_filter(optical)},fps=60,{fit}'
        else:
            # Existing 60 FPS duplication path for stills, 60+ FPS sources, and flow off.
            chain=f'{fit},tpad=stop_mode=clone:stop_duration=0.2,fps=60'
        f.append(f'[{idx}:{video["index"]}]setpts=PTS-STARTPTS,{chain},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={length},trim=duration={length},setpts=PTS-STARTPTS,format=yuv420p[v{j}]')
        if not image and not c.get('audio_extracted') and not c.get('muted') and any(s['codec_type']=='audio' for s in st): audio_chain(f'[{idx}:a:0]',f'a{j}',length,c.get('audio',{}))
        else: silence(f'a{j}',length)
        labels.append(f'[v{j}][a{j}]')
    if total-main>0.00001:
        j=len(labels); length=total-main
        f.append(f'color=c=black:s={w}x{h}:r=60:d={length},setsar=1[v{j}]'); silence(f'a{j}',length); labels.append(f'[v{j}][a{j}]')
    f.append(''.join(labels)+f'concat=n={len(labels)}:v=1:a=1[base][mainaudio]')
    mix=['[mainaudio]']
    for j,(kind,i) in enumerate(layers(project)):
        if kind!='audio' or i.get('muted'): continue
        path=i['path']; length=i['duration']/1000
        if not any(s['codec_type']=='audio' for s in streams(path)): raise ValueError('No audio stream: '+path)
        idx=input_file(path,i.get('source_in',0)/1000,length)
        audio_chain(f'[{idx}:a:0]',f'layer{j}',length,i.get('audio',i.get('style',{})))
        f.append(f'[layer{j}]adelay={int(i["start"])}:all=1[delay{j}]'); mix.append(f'[delay{j}]')
    f.append(''.join(mix)+f'amix=inputs={len(mix)}:duration=first:normalize=0,alimiter=limit=0.95:level=0:latency=1[a]')
    v='base'
    if any(k in ('text','overlay') for k,i in layers(project)):
        # Graphics are rendered by export_worker at the FINAL resolution (sharp vector text).
        args+=['-f','rawvideo','-pixel_format','rgba','-video_size',f'{w}x{h}','-framerate','60','-i','pipe:0']
        f.append(f'[{n}:v]format=rgba[graphics]'); f.append('[base][graphics]overlay=shortest=1:format=auto,format=yuv420p[v]'); v='v'
    return args+['-filter_complex',';'.join(f),'-map',f'[{v}]','-map','[a]','-t',str(total),'-c:v','libx264','-preset','ultrafast','-threads','2','-crf','23','-r','60','-c:a','aac','-b:a','192k','-movflags','+faststart','-progress','pipe:1','-nostats',str(output)]
