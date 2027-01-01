import uuid
from copy import deepcopy

def clip_speed(clip):
    # Stills keep their visible duration; speed applies to moving footage.
    from core.media import media_kind
    if media_kind(clip) == "image": return 1.0
    try: return max(.25, min(4.0, float(clip.get("speed", 1.0))))
    except (ValueError, TypeError): return 1.0

def clip_duration(clip):
    return max(1, round((clip['out']-clip['in'])/clip_speed(clip)))

def main_duration(project):
    return sum(clip_duration(c) for c in project.get('clips',[]))

def duration(project):
    return max([main_duration(project)]+[
        int(i['start'])+int(i['duration'])
        for tr in project.get('tracks',[]) for i in tr.get('items',[])])

def locate(project,t):
    start=0
    for i,c in enumerate(project['clips']):
        end=start+clip_duration(c)
        if start<=t<end:
            return i,c,start
        start=end
    return None

def append_clip(project,media):
    from core.media import media_kind
    kind=media_kind(media)
    if kind not in ('video','image'):
        raise ValueError('Audio belongs on an audio track.')
    c=dict(id=uuid.uuid4().hex,path=media['path'],name=media['name'],media_type=kind,**{'in':0,'out':media['duration']})
    project['clips'].append(c)
    return c

def split(project,t):
    hit=locate(project,t)
    if not hit:return False
    i,c,start=hit
    cut=c['in']+round((t-start)*clip_speed(c))
    if min(cut-c['in'],c['out']-cut)<100:return False
    right=dict(deepcopy(c),id=uuid.uuid4().hex,**{'in':cut})
    right.pop('incoming_transition',None)
    c['out']=cut
    project['clips'].insert(i+1,right)
    return True
