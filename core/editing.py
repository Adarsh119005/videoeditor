import uuid
from copy import deepcopy

def duration(project):
    return sum(c['out']-c['in'] for c in project['clips'])

def locate(project,t):
    start=0
    for i,c in enumerate(project['clips']):
        end=start+c['out']-c['in']
        if start<=t<end or (i==len(project['clips'])-1 and t==end):
            return i,c,start
        start=end
    return None

def append_clip(project,media):
    project['clips'].append(dict(id=uuid.uuid4().hex,path=media['path'],name=media['name'],**{'in':0,'out':media['duration']}))

def split(project,t):
    hit=locate(project,t)
    if not hit:return False
    i,c,start=hit
    cut=c['in']+t-start
    if min(cut-c['in'],c['out']-cut)<100:return False
    right=dict(deepcopy(c),id=uuid.uuid4().hex,**{'in':cut})
    c['out']=cut
    project['clips'].insert(i+1,right)
    return True
