"""Media routing and repair of projects created by older editor versions."""
from pathlib import Path

AUDIO_EXT={'.mp3','.wav','.aac','.m4a','.flac','.ogg','.opus','.wma','.aiff','.aif','.mka'}
IMAGE_EXT={'.png','.jpg','.jpeg','.webp','.bmp','.gif','.tif','.tiff','.ico'}
VIDEO_EXT={'.mp4','.mov','.mkv','.avi','.webm','.m4v','.mpeg','.mpg','.ts','.mts','.3gp'}

def media_kind(item):
    ext=Path(item.get('path','')).suffix.lower()
    if ext in AUDIO_EXT: return 'audio'
    if ext in IMAGE_EXT: return 'image'
    kind=item.get('media_type',item.get('type'))
    if kind in ('audio','image','video'): return kind
    return 'video' if ext in VIDEO_EXT else None

def normalize_media_tracks(project):
    """Relocate legacy audio clips without losing their timeline start, trim or ID."""
    from core.tracks import ensure_tracks,find_free_track
    from core.adjustments import DEFAULT_AUDIO
    media={m.get('path'):m for m in project.get('media',[])}
    for m in media.values():
        kind=media_kind(m)
        if kind: m['type']=kind
    ensure_tracks(project)
    clean=[];start=0
    for clip in project.get('clips',[]):
        length=max(0,int(clip['out'])-int(clip['in']))
        kind=media_kind(media.get(clip['path'],clip))
        if kind=='audio' and length:
            track=find_free_track(project,'audio',start,length)
            item={**clip,'type':'audio','media_type':'audio','track':track['id'],
                  'start':start,'duration':length,'source_in':int(clip['in']),
                  'audio':{**DEFAULT_AUDIO,**clip.get('audio',{})}}
            item.pop('in',None);item.pop('out',None)
            track['items'].append(item)
        else:
            if kind: clip['media_type']=kind
            clean.append(clip)
        start+=length
    project['clips']=clean
    # Old overlays may have the wrong media type, so correct the classification.
    for tr in list(project.get('tracks',[])):
        if tr.get('type')!='overlay': continue
        for item in list(tr.get('items',[])):
            kind=media_kind(media.get(item['path'],item))
            if kind=='audio':
                tr['items'].remove(item)
                track=find_free_track(project,'audio',item['start'],item['duration'])
                item.update(type='audio',media_type='audio',track=track['id'])
                track['items'].append(item)
            elif kind: item['media_type']=kind
    ensure_tracks(project)

def add_audio(project,media,start):
    if media_kind(media)!='audio':
        raise ValueError('Select an audio file.')
    from core.tracks import add_item
    from core.adjustments import DEFAULT_AUDIO
    return add_item(project,'audio',start,media['duration'],
                    name=media.get('name',Path(media['path']).name),path=media['path'],
                    media_type='audio',source_in=0,audio=DEFAULT_AUDIO.copy(),audio_track=0)
