"""Unified anime analysis and beat-first encounter director.

Consumes TinyCLIP scores and cheap temporal motion; no network or new models.
All source ranges are in source seconds, all output cuts in integer frames.
"""
from bisect import bisect_right
import math
import numpy as np
from pathlib import Path
import json


def ranges(value, start, end, tc):
    result = []
    for item in (value or '').split(';'):
        if not item.strip():
            continue
        try:
            l, r = map(tc, item.strip().split('-'))
        except (ValueError, TypeError):
            raise ValueError('Source ranges must be START-END, separated by semicolons.')
        if not start <= l < r <= end:
            raise ValueError('Every source range must lie inside the marked start/end.')
        result.append((l, r))
    return result


def subtract(regions, excluded):
    for x, y in excluded:
        regions = [(l, r) for a, b in regions
                   for l, r in ((a, min(b, x)), (max(a, y), b)) if r-l > .01]
    return sorted(regions)


def phase_lengths(total, fps, entry, fight, ending):
    if any(not math.isfinite(x) or x < 0 for x in (entry, fight, ending)):
        raise ValueError('Phase durations must be finite and non-negative.')
    e, z = round(entry*fps), round(ending*fps)
    f = round(fight*fps) if fight else total-e-z
    if (e and e < round(.5*fps)) or min(f,z) < round(.5*fps) or e+f+z != total:
        raise ValueError('Entry + fight + ending must equal output duration; fight and ending need at least 0.5s. Entry 0 = off; Fight 0 = automatic remainder.')
    return e, f, z


def beat_grid(lo, hi, fps, beats, important=1):
    """Frame-exact cuts, minimizing OFF-beat boundaries before pacing cost.

    After 3 seconds, use actual observed music events whenever a 0.5–3s
    path exists. Quarter-second points are *fallbacks*, never called beats.
    The first and last output frames are fixed; they need not be music events.
    """
    beat={round(b*fps) for b in beats if math.isfinite(b)}
    minimum=max(1,min(round(.5*fps),hi-lo))
    if hi<=lo:return []
    fallback=set(range(lo+max(1,fps//4),hi,max(1,fps//4)))
    points=sorted({lo,hi}|{v for v in beat if lo<v<hi}|fallback)
    # Lexicographic objective: missed beats after 3s, then normal pacing.
    paths={(lo,0):(0,0.,None)}
    for i,x in enumerate(points[1:],1):
        for y in points[max(0,bisect_right(points,x-3*fps-1)):i]:
            d=x-y
            if d<minimum or d>3*fps:continue
            long=int(d>2.15*fps)
            for k in range(long,important+1):
                prev=paths.get((y,k-long))
                if prev is None:continue
                miss=int(bool(beat) and x!=hi and x>3*fps and x not in beat)
                extra=.70 if long else 0.
                # Target nearly two seconds, avoid tiny slivers.
                pacing=.70*abs(d/fps-1.85)+.17+extra
                if d<1.05*fps:pacing+=.60
                if x!=hi and x not in beat and beat:pacing+=.55
                val=(prev[0]+miss,prev[1]+pacing,(y,k-long))
                key=(x,k)
                if key not in paths or val[:2]<paths[key][:2]:paths[key]=val
    keys=[k for k in paths if k[0]==hi]
    if not keys:raise ValueError('Cannot create a cut grid for the selected phase lengths.')
    key=min(keys,key=lambda k:paths[k][:2]);out=[]
    while key[0]!=lo:
        prev=paths[key][2];out.append((prev[0],key[0]));key=prev
    return out[::-1]



def adaptive_grid(lo, hi, fps, beats, phase='fight', profile=(), final_hold=False):
    """Integer-frame, phase-sensitive music cuts; no fabricated beat events.
    Profile spans refer to a reviewed coarse fight plan, not source seconds.
    Fast slots prefer 0.5–1.5s, regular slots 1.5–2s, holds 2–3s.
    A short requested phase or sparse rhythm may require a shorter/longer slot.
    """
    if hi<=lo:return []
    beat={round(b*fps) for b in beats if math.isfinite(b)}
    step=max(1,round(fps*.25));minimum=min(hi-lo,max(1,round(.5*fps)))
    edges={v for v in (lo+minimum,hi-minimum,hi-2*fps,hi-3*fps) if lo<v<hi}
    points=sorted({lo,hi}|{v for v in beat if lo<v<hi}|edges
                  |set(range(lo+step,hi,step))|set(range(hi-step,lo,-step)))
    starts=[l for l,r,fast in profile]
    def fast_at(mid):
        k=bisect_right(starts,mid)-1
        return k>=0 and mid<profile[k][1] and profile[k][2]
    paths={lo:(0,0.,None)}
    for i,x in enumerate(points[1:],1):
        for y in points[max(0,bisect_right(points,x-3*fps-1)):i]:
            prev=paths.get(y)
            if prev is None:continue
            d=x-y;sec=d/fps
            if d<minimum or d>3*fps:continue
            last=final_hold and x==hi
            if last and hi-lo>=2*minimum:
                # Preserve enough runway for at least one combat slot.
                if y==lo or (hi-lo>=round(2.5*fps) and sec<2.):continue
            if last or phase in ('entry','ending'):
                target,lower,upper=2.45,2.,3.
            elif fast_at((y+x)/2):
                target,lower,upper=1.05,.5,1.5
            else:
                target,lower,upper=1.75,1.5,2.
            outside=max(0.,lower-sec,sec-upper)
            pace=(sec-target)**2+.22+2.8*outside**2
            # Prefer actual musical events after opening even if target
            # duration moves slightly. The forced section endpoint is handled
            # by its surrounding phase or the original reviewed grid.
            off=bool(beat) and x!=hi and x not in beat
            miss=int(off and x>3*fps)
            val=(prev[0]+miss,prev[1]+pace+(.55 if off else 0.),y)
            if x not in paths or val[:2]<paths[x][:2]:paths[x]=val
    if hi not in paths:
        return beat_grid(lo,hi,fps,beats,max(1,int((hi-lo)/fps/8)))
    out=[];x=hi
    while x!=lo:
        y=paths[x][2];out.append((y,x));x=y
    return out[::-1]


def intense_evidence(ev):
    """Strong motion/impact *with* compatible combat, never motion alone."""
    return (ev['balanced'] & ev['active'] & (ev['pose_penalty']<.40)
            & ((ev['priority']>=.53)&(ev['motion']>=.45)
               | (ev['priority']>=.43)&(ev['spectacle']>=.58)))


def refine_fight_pacing(res, combat, guides, t, ev, rank, valid, high,
                        wide, fps, beats, speed, cancel, scene_cuts):
    """Reuse the selected encounter: one bounded second pass, no new inference.
    Replan only genuine fast-action runs, requiring distinct source windows.
    Source order, exact output boundaries, guides, and final blow stay fixed.
    """
    hot=intense_evidence(ev)&valid
    if not hot.any():return res,0
    groups=[]
    for n,b in enumerate(res):
        if b['phase']!='fight':continue
        guide=next((i for i,(l,r) in enumerate(guides) if l-1e-7<=b['start'] and b['end']<=r+1e-7),-1)
        if not groups or groups[-1][-1][0]!=n-1 or groups[-1][-1][2]!=guide:
            groups.append([])
        groups[-1].append((n,b,guide))
    out=list(res);changed=0
    # Backwards makes list replacement safe for indices from the coarse plan.
    for group in reversed(groups):
        cancel()
        first,last=group[0][0],group[-1][0]
        old=[b for _,b,_ in group]
        # Deliberately alternate bursts and longer readable attacks. A dense
        # run of equally intense cues must not turn the whole edit into 1s cuts.
        scored=[]
        for i,b in enumerate(old):
            ids=(t>=b['start'])&(t<b['end'])&hot
            if ids.any():
                energy=.58*ev['priority'][ids]+.24*ev['motion'][ids]+.18*ev['spectacle'][ids]
                scored.append((float(energy.max()),i))
        if not scored:continue
        ranked=[i for _,i in sorted(scored,reverse=True)]
        lo,hi=old[0]['output_start'],old[-1]['output_end']
        oldgrid=[(b['output_start'],b['output_end']) for b in old]
        sl=res[first-1]['end'] if first else -math.inf
        sr=res[last+1]['start'] if last+1<len(res) else math.inf
        # A second source guide is always handled independently.
        guide=group[0][2]
        if guide>=0:
            sl=max(sl,guides[guide][0]);sr=min(sr,guides[guide][1])
        rs=[(max(l,sl),min(r,sr)) for l,r in combat if min(r,sr)>max(l,sl)]
        if not rs:continue
        picks=None
        # If the dense grid cannot be filled by *distinct* evidence, reduce
        # the burst budget instead of throwing away all adaptive editing.
        for budget in dict.fromkeys(max(1,math.ceil(len(old)*f)) for f in (.50,.30,.15)):
            cancel()
            burst=set(ranked[:budget])
            profile=[(b['output_start'],b['output_end'],i in burst) for i,b in enumerate(old)]
            grid=adaptive_grid(lo,hi,fps,beats,'fight',profile)
            if grid==oldgrid:continue
            modes=[bool(r-l<=1.5*fps and any(a<=(l+r)/2<b and fast for a,b,fast in profile))
                   for l,r in grid]
            if not any(modes):continue
            picks=select(t,rank,rs,grid,fps,wide,[],speed,cancel,.12,
                         required=valid,highlights=high,scene_cuts=scene_cuts,
                         centered=True,continuity=.004,slot_modes=modes,rapid_required=hot)
            if picks is not None:break
        if picks is None:continue
        beatset={round(b*fps) for b in beats}
        rows=[]
        for (l,r),(a,b,score),fast in zip(grid,picks,modes):
            ids=np.flatnonzero((t>=a)&(t<b)&valid)
            if not len(ids):break
            j=max(ids,key=lambda i:rank[i])
            fast=bool(r-l<=1.5*fps and hot[ids].any())
            if fast:
                j=max(ids[hot[ids]],key=lambda i:rank[i])
            level='strong' if ev['valid'][ids].any() else 'combat' if ev['balanced'][ids].any() else 'context'
            rows.append(dict(start=a,end=b,frames=r-l,phase='fight',role='attack',
                             evidence=level!='context',highlight=bool(high[ids].any()),
                             guided=old[0]['guided'],score=float(score),evidence_level=level,
                             beat_cut=bool(l and l in beatset),important=r-l>2*fps,
                             output_start=l,output_end=r,title_ready=False,
                             semantic_anchor=float(t[j]),pacing='intense' if fast else 'normal'))
        if len(rows)!=len(grid):continue
        # Do not sacrifice a well-supported action montage solely for more cuts.
        support=lambda seq:sum(b['frames'] for b in seq if b['evidence_level'] in ('strong','combat'))
        if support(rows)+round(.5*fps)<support(old):continue
        strong_frames=lambda seq:sum(b['frames'] for b in seq if b['evidence_level']=='strong')
        if strong_frames(rows)+round(.5*fps)<.82*strong_frames(old):continue
        if 'encounter' in old[0]:rows[0]['encounter']=old[0]['encounter']
        out[first:last+1]=rows
        changed+=sum(b['pacing']=='intense' for b in rows)
    return out,changed


def snap_phase_frame(at, lo, hi, fps, beats, max_shift=.80):
    """Move an automatic editorial boundary to a nearby observed beat."""
    candidates={round(b*fps) for b in beats if math.isfinite(b)}
    choices=[v for v in candidates if lo<=v<=hi and abs(v-at)<=max_shift*fps]
    return min(choices,key=lambda v:(abs(v-at),v)) if choices else at


def allowed_samples(t, excluded):
    avail=np.ones(len(t),bool)
    for l,r in excluded:avail&=~((t>=l)&(t<r))
    return avail


def signals(scores, motion, quality, labels, available=None, times=None, action_support=None):
    rel=np.asarray(scores,float)
    ix={k:i for i,k in enumerate(labels)}
    base=[i for k,i in ix.items() if k not in ('physical_contact','physical_exchange','physical_kick','physical_weapon','physical_throw','combat_magic','magic_only','charge_only','face_only','talk_only','fist_only','falling_opponent','victory_pose','combat_pair')]
    rel=rel/np.maximum(rel[:,base].max(axis=1,keepdims=True),1e-9)
    def c(*names):return rel[:,[ix[k] for k in names]].max(axis=1)
    avail=np.ones(len(rel),bool) if available is None else available
    if not avail.any():raise ValueError('All source samples are skipped.')
    m=np.asarray(motion,float)
    m=np.clip(m/max(.028,float(np.percentile(m[avail],85))),0,1)
    q=np.asarray(quality,float)
    arrival_only=c('arrival','arrival_context')
    reveal=c('entry','reveal_pose')
    solo=c('solo_aura','powerup','technique')
    wide=c('wide_subject','approach')
    battle=c('fight','exchange','contact','clash')
    direct=c('punch','kick','special_hit','strong_impact')
    impact=c('strong_impact','special_hit','impact')
    ordinary=c('ordinary_fight')
    pose=c('static_pose','reaction_closeup','training')
    bad=c('credits','titlecard','scenery','dialogue','training')
    payoff=c('finish','defeat','reaction')
    prior=np.r_[arrival_only[:1],arrival_only[:-1]]
    valid_prior=np.r_[False,avail[:-1]]
    rise=np.maximum(0,arrival_only-prior)*valid_prior
    entry=.51*arrival_only+.20*reveal+.12*wide+.08*q+.15*rise-.28*bad-.15*battle*m-.15*solo-.10*m
    attack=.51*direct+.20*impact+.12*battle+.14*m+.04*q-.24*ordinary-.28*pose-.16*bad-.13*solo
    finish=.65*payoff+.14*wide+.10*q-.27*bad-.15*m
    # Motion alone, reactions and generic fighting can never qualify a cut.
    evidence=(direct>=.67)&(direct>=.97*ordinary)&(direct>=.98*pose)&(direct>=1.02*bad)&(attack>=.25)&((m>=.10)|(impact>=.93))
    arrival=(arrival_only>=.68)&(arrival_only>=.97*pose)&(arrival_only>=.98*bad)&(arrival_only>=.86*solo)&(entry>=.25)
    if times is not None:
        # Temporal support makes weak single-frame labels less influential;
        # strong brief attacks remain eligible, including low-motion impact frames.
        ts=np.asarray(times,float)
        near_attack=temporal_support(ts,direct-.28*pose-.22*bad,avail)
        near_entry=temporal_support(ts,np.maximum(arrival_only,reveal)-.35*bad-.20*pose,avail)
        attack+=.12*np.clip(near_attack,0,1)
        entry+=.14*np.clip(near_entry,0,1)
        # A reveal may be quiet or standing, but must be supported by ordered
        # neighboring entrance evidence; motion alone never supplies either role.
        arrival|=(arrival_only>=.58)&(reveal>=.70)&(arrival_only>=.88*bad)&(arrival_only>=.79*solo)&(reveal>=.94*pose)&(near_entry>=.44)&(entry>=.30)
        evidence|=(direct>=.76)&(direct>=1.04*ordinary)&(direct>=1.04*pose)&(direct>=1.05*bad)&(near_attack>=.38)&(attack>=.31)&((m>=.045)|(impact>=.91))
    if action_support is not None:
        support=np.clip(np.asarray(action_support,float),0,1)
        # Supplement weak but real semantic contact cues. No negative veto:
        # a model trained on live-action clips may miss stylized anime attacks.
        compatible=(direct>=.60)&(direct>=.91*ordinary)&(direct>=.93*pose)&(direct>=bad)
        attack+=.20*support*compatible
        evidence|=compatible&(support>=.50)&(attack>=.32)&((m>=.07)|(impact>=.88))
    ending=(payoff>=.65)&(payoff>=.85*bad)&(finish>=.23)
    return (entry,attack,finish), (arrival&avail,evidence&avail,ending&avail), wide


def highlight_samples(scores, labels, direct):
    rel=np.asarray(scores,float)
    rel=rel/np.maximum(rel.max(axis=1,keepdims=True),1e-9)
    ix={k:i for i,k in enumerate(labels)}
    key=rel[:,[ix[k] for k in ('strong_impact','special_hit','punch','kick')]].max(axis=1)
    ordinary=rel[:,ix['ordinary_fight']]
    return direct&(key>=.88)&(key>=1.10*ordinary)


def _candidates(t, signal, regions, duration, speed, wide, title_slot, masks=None, required=None, highlights=None, scene_cuts=(), centered=False, dense_preference=False):
    length=duration*speed; options=[]
    for l,r in regions:
        if r-l+1e-7<length:continue
        # Dense source starts near sampled frames; retain exact range edges.
        local_times=t[(t>=l)&(t<r)]
        vals=np.unique(np.r_[l,r-length,np.clip(local_times,l,r-length)])
        if centered:
            vals=np.unique(np.r_[vals,np.clip(local_times-length*.45,l,r-length),np.clip(local_times-length*.65,l,r-length)])
        if len(scene_cuts):
            cs=np.asarray(scene_cuts,float)
            edges=cs[(cs>=l)&(cs<=r)]
            vals=np.unique(np.r_[vals,np.clip(edges,l,r-length),np.clip(edges-length,l,r-length)])
        for v in vals:
            a,b=np.searchsorted(t,[v,v+length])
            if b<=a:
                a=min(len(t)-1,int(np.searchsorted(t,v+length*.5)))
                b=a+1
            if required is not None:
                # Evidence must occur INSIDE the source cut, never in a nearby sample.
                if not np.any(required[a:b] & (t[a:b]>=v) & (t[a:b]<v+length)):continue
            local=signal[a:b]
            score=.70*float(local.mean())+.30*float(local.max())
            if centered and required is not None:
                inside=np.flatnonzero(required[a:b] & (t[a:b]>=v) & (t[a:b]<v+length))
                if len(inside):
                    nearest=float(np.min(np.abs(t[a:b][inside]-(v+length*.5))))
                    score-=.28*min(1.,nearest/max(.01,length*.5))
                    if dense_preference:
                        # Several fine samples of actual action are stronger
                        # evidence than one coarse frame surrounded by poses.
                        if b-a>=3:
                            density=len(inside)/(b-a)
                            score+=.70*density-.28*(1-density)
                        else:
                            score+=.10
            if highlights is not None and highlights[a:b].any():score+=1.0
            if len(scene_cuts):
                # Prefer cuts at true source-shot edges. Not a hard constraint:
                # anime often has shorter internal shots than the beat grid.
                inner=bisect_right(scene_cuts,v+length-.10)-bisect_right(scene_cuts,v+.10)
                score-=.65*max(0,inner)
            if title_slot:
                score+=(.05 if required is not None else .17)*float(wide[a:b].mean())
                if masks is not None:
                    verified=masks[a:b]
                    if len(verified):score+=(.12 if required is not None else 1.15)*float(verified.max())
            options.append((float(v),float(v+length),score))
    return sorted(options,key=lambda v:v[0])


def select(t, signal, regions, grid, fps, wide, title_ranges, speed, cancel, gap=0, masks=None, required=None, highlights=None, scene_cuts=(), centered=False, continuity=0., slot_modes=None, rapid_required=None):
    """Exact ordered non-overlap optimization over each slot's candidate starts."""
    layers=[];prev=[];prev_scores=np.array([]);option_cache={}
    for i,(lo,hi) in enumerate(grid):
        cancel()
        title=any(lo<r and hi>l for l,r in title_ranges)
        fast=bool(slot_modes is not None and slot_modes[i])
        cache_key=(hi-lo,title,i if any(isinstance(x,list) for x in (signal,required,highlights)) else -1,fast)
        if cache_key not in option_cache:
            req=rapid_required if fast else required[i] if isinstance(required,list) else required
            option_cache[cache_key]=_candidates(t,signal[i] if isinstance(signal,list) else signal,regions,(hi-lo)/fps,speed,wide,title,masks,req,highlights[i] if isinstance(highlights,list) else highlights,scene_cuts,centered,dense_preference=continuity>0)
        opts=option_cache[cache_key]
        if not opts:return None
        ranks=np.full(len(opts),-np.inf);back=np.full(len(opts),-1,int)
        if not i:ranks=np.array([x[2] for x in opts])
        else:
            # Source duration is constant per slot, so previous end order is sorted.
            ends=[x[1] for x in prev];bests=[];best=-1
            # Penalize long skipped time between action cuts (soft, never a
            # hard veto on flashbacks or explicit source ranges).
            adjusted=prev_scores+continuity*np.asarray(ends)
            for j,v in enumerate(adjusted):
                if best<0 or v>adjusted[best]:best=j
                bests.append(best)
            for j,(l,r,score) in enumerate(opts):
                k=bisect_right(ends,l-gap+1e-7)-1
                if k>=0:
                    k=bests[k];ranks[j]=adjusted[k]+score-continuity*l;back[j]=k
        if not np.isfinite(ranks).any():return None
        layers.append((opts,back));prev=opts;prev_scores=ranks
    j=int(np.argmax(prev_scores));result=[]
    for opts,back in reversed(layers):
        result.append(opts[j]);j=int(back[j])
    return result[::-1]


def timed_titles(value,total,fps,tc):
    result=[]
    for n,line in enumerate((value or '').splitlines(),1):
        if not line.strip():continue
        try:
            interval,word=line.split('|',1);lo,hi=map(tc,interval.strip().split('-'))
            l,r=round(lo*fps),round(hi*fps)
        except (ValueError,TypeError):
            raise ValueError(f'Timed text line {n}: use START-END | TEXT.')
        if not 0<=l<r<=total or not word.strip():
            raise ValueError(f'Timed text line {n}: empty text or range outside output duration.')
        result.append(dict(text=word.strip()[:80],start_frame=l,end_frame=r,
                           director_window=[l,r],fixed_time=True,auto_word=False))
    result.sort(key=lambda x:x['start_frame'])
    for i,v in enumerate(result):
        if i and v['start_frame']<result[i-1]['end_frame']:
            raise ValueError('Timed titles cannot overlap; use one title per output frame.')
        v['id']=i
    return result


def encounter_candidates(t, scores, motion, quality, labels, regions, lengths, fps, action_support=None):
    """Find connected combat clusters before ranking entry and payoff.
    Heuristic continuity, not character identity. Never bridge excluded ranges.
    """
    t=np.asarray(t,float)
    avail=np.zeros(len(t),bool)
    for l,r in regions:avail|=(t>=l)&(t<r)
    if not avail.any():return []
    sig,flags,_=signals(scores,motion,quality,labels,avail,t,action_support)
    rel=scores/np.maximum(scores.max(axis=1,keepdims=True),1e-9)
    ix={k:i for i,k in enumerate(labels)}
    def cue(*names):return rel[:,[ix[k] for k in names]].max(axis=1)
    battle=cue('fight','exchange','contact','clash','ordinary_fight')
    direct=cue('punch','kick','special_hit','strong_impact')
    nuisance=cue('credits','titlecard','scenery','dialogue','training')
    pose=cue('static_pose','reaction_closeup','solo_aura')
    setup=cue('arrival','arrival_context','entry','reveal_pose','approach','confrontation','powerup','technique','detail')
    payoff=cue('finish','defeat','reaction')
    mm=np.clip(motion/max(.028,float(np.percentile(motion[avail],85))),0,1)
    active=avail&((flags[1])|((battle>=.70)&(battle>=.95*nuisance)&(battle>=.91*pose)&((mm>=.10)|(direct>=.78))))
    strong=avail&(flags[1]|((direct>=.83)&(direct>=1.04*nuisance)&(direct>=.96*pose)&(battle>=.65)))
    e,f,z=[v/fps for v in lengths]
    step=float(np.median(np.diff(t))) if len(t)>1 else 1.
    gap=max(9.,min(22.,f*.8+6.))
    out=[]
    opening_rank=.65*setup+.20*quality-.45*nuisance-.15*mm
    end_rank=.65*payoff+.18*quality-.38*nuisance-.10*mm
    for left,right in regions:
        ids=np.flatnonzero(active&(t>=left)&(t<right))
        if not len(ids):continue
        groups=np.split(ids,np.flatnonzero(np.diff(t[ids])>gap)+1)
        for group in groups:
            hits=group[strong[group]]
            if not len(hits) or (len(group)<2 and f>=4):continue
            spans=[group] if t[group[-1]]-t[group[0]]<=180 else [
                group[(t[group]>=v)&(t[group]<v+150)] for v in np.arange(t[group[0]],t[group[-1]]+1,100)]
            for cluster in spans:
                if not len(cluster):continue
                h=cluster[strong[cluster]]
                if not len(h):continue
                first,last=float(t[cluster[0]]),float(t[cluster[-1]])
                combat_lo=max(left+e*.75,first-max(1.,step*.5))
                combat_hi=min(right-z*.75,last+max(1.2,step))
                need=f*.75
                if combat_hi-combat_lo<need:
                    delta=need-(combat_hi-combat_lo)
                    combat_lo=max(left+e*.75,combat_lo-delta*.4)
                    combat_hi=min(right-z*.75,max(combat_hi,combat_lo+need))
                    combat_lo=max(left+e*.75,min(combat_lo,combat_hi-need))
                if combat_hi-combat_lo+1e-6<need:continue
                entry_l=max(left,combat_lo-max(14.,min(45.,e*4)))
                end_r=min(right,combat_hi+max(9.,min(25.,z*4)))
                if combat_lo-entry_l<e*.70 or end_r-combat_hi<z*.70:continue
                before=np.flatnonzero(avail&(t>=entry_l)&(t<combat_lo))
                after=np.flatnonzero(avail&(t>=combat_hi)&(t<end_r))
                if not len(before) or not len(after):continue
                es=float(np.max(opening_rank[before]))
                zs=float(np.max(end_rank[after]))
                density=len(cluster)*max(.25,step)/max(2.,last-first+step)
                strength=float(np.mean(np.maximum(sig[1][h],0)))
                rank=1.25*min(1.,len(h)*step/max(3.,f*.45))+.58*strength+.45*min(1.,density)+.55*es+.44*zs
                out.append(dict(entry=[(entry_l,combat_lo)],fight=[(combat_lo,combat_hi)],ending=[(combat_hi,end_r)],
                    start=entry_l,end=end_r,first_action=first,last_action=last,rank=rank,
                    direct_samples=int(len(h)),entry_score=es,end_score=zs))
    return sorted(out,key=lambda x:-x['rank'])[:6]


def build(a,t,s,m,q,labels,start,end,total,beats,excluded,tc,cancel,scout=None,scene_cuts=(),action_support=None,_arc=None):
    fps=a.fps
    lengths=phase_lengths(total,fps,a.entry_seconds,a.fight_seconds,a.ending_seconds)
    entry=ranges(a.entry_range,start,end,tc)
    fight=ranges(a.fight_range,start,end,tc)
    fight2=ranges(a.fight_range_2,start,end,tc)
    ending=ranges(a.end_range,start,end,tc)
    for name,rs in [('Entry',entry),('Fight 1',fight),('Fight 2',fight2),('Ending',ending)]:
        if len(rs)>1:raise ValueError(name+' accepts one source range.')
        if rs and not subtract(rs,excluded):raise ValueError(name+' is fully inside a skipped source range.')
    guides=entry+fight+fight2+ending
    if any(guides[i][1]>guides[i+1][0] for i in range(len(guides)-1)):
        raise ValueError('Source order must be entry, fight 1, fight 2, ending (no overlap).')
    avail=allowed_samples(t,excluded)
    sig, flags, wide=signals(s,m,q,labels,avail,t,action_support)
    highlights=highlight_samples(s,labels,flags[1])
    sig=(sig[0]+.12*flags[0],sig[1]+.32*flags[1],sig[2]+.12*flags[2])
    # Beat grid completed before ranking source clips.
    f0,f1,f2=lengths;grids=[beat_grid(0,f0,fps,beats),beat_grid(f0,f0+f1,fps,beats,max(1,int(f1/fps/10))),beat_grid(f0+f1,total,fps,beats)]
    titles=timed_titles(a.timed_text,total,fps,tc)
    title_ranges=[(x['start_frame'],x['end_frame']) for x in titles]
    if not title_ranges and a.text_mode in ('behind','auto') and (a.auto_text or a.words.strip()):
        title_ranges=[grids[0][0],grids[2][-1]]
    reports=[]
    automatic=not (entry or fight or fight2 or ending) and a.hook!='start'
    if automatic and _arc is None:
        arcs=encounter_candidates(t,s,m,q,labels,subtract([(start,end)],excluded),lengths,fps,action_support)
        if not arcs:
            raise ValueError('No connected fight with enough entry, combat and ending context was detected. Try Detailed scan, a clearer source range or shorter duration.')
        last=None
        for arc in arcs:
            cancel()
            try:
                result,notes,titles=build(a,t,s,m,q,labels,start,end,total,beats,excluded,tc,cancel,scout,scene_cuts,action_support,_arc=arc)
                result[0]['encounter']={'start':arc['start'],'end':arc['end'],'action_start':arc['first_action'],'action_end':arc['last_action'],'opening_window':list(arc['entry'][0])}
                return result,[f"One encounter selected: {arc['start']:.2f}–{arc['end']:.2f}s; {arc['direct_samples']} strong combat samples. Same-character continuity is estimated, not verified."]+notes,titles
            except ValueError as exc:last=exc
        raise ValueError(f'No connected encounter fits all phase budgets: {last}')
    if _arc is not None:
        entry,fight,ending=_arc['entry'],_arc['fight'],_arc['ending']
        reports.append('Locked automatic entry, fight start, intense fight and payoff inside one encounter.')
    # Entry is searched independently from marked start. Early credible reveal
    # gets priority; strongest late combat cannot erase it.
    first_combat=(fight or fight2)
    entry_limit=min(end-(f1+f2)/fps*.55,first_combat[0][0] if first_combat else end,ending[0][0] if ending else end)
    if not entry and a.hook=='start':
        entry=[(start,min(entry_limit,start+max(7,f0/fps+1)))];reports.append('Opening guided by marked start.')
    if not entry:
        need=f0/fps*.75
        pool=np.flatnonzero(avail&flags[0]&(t<=entry_limit-need*.5))
        # Inspect all allowed openings, not just the first minute or the
        # strongest (possibly unrelated) fight in a long episode.
        allowed_regions=subtract([(start,entry_limit)],excluded)
        candidates=[]
        attack_mask=avail&flags[1]
        if first_combat:attack_mask&=(t>=first_combat[0][0])&(t<first_combat[0][1])
        attacks=t[attack_mask]
        for j in pool:
            anchor=float(t[j])
            region=next(((l,r) for l,r in allowed_regions if l<=anchor<r),None)
            if region is None:continue
            l,r=region
            if r-l<need:continue
            following=attacks[attacks>anchor+need]
            if not len(following):continue
            near=(np.abs(t-anchor)<=1.0)&avail&(t>=l)&(t<r)
            support=float(flags[0][near].mean())
            if not near.any():continue
            # Prefer a sustained entrance with later action, not an isolated pose.
            rank=.70*sig[0][j]+.30*float(sig[0][near].mean())+.10*support
            rank+=.12*max(0,1-(following[0]-anchor)/180)
            # Dense samples can include setup prior to an arrival; prefer
            # a window with enough chronological room for fight and payoff.
            rank+=.05*min(1.,(r-l)/max(need+2,7))
            candidates.append((rank,anchor,l,r))
        if candidates:
            best=max(x[0] for x in candidates)
            _,anchor,l,r=min((x for x in candidates if x[0]>=best-.065),key=lambda x:x[1])
            left=max(l,anchor-need*.55);right=min(r,left+max(need+2,7))
            left=max(l,min(left,right-need-.1));entry=[(left,right)]
            reports.append(f'Auto entrance candidate near {anchor:.2f}s; full allowed-range search, not verified identity.')
        else:
            raise ValueError('No reliable automatic entrance followed by attack evidence. Entry not silently replaced with unrelated footage. Set Entry source range or adjust marked range.')
    entry= subtract(entry,excluded)
    if not entry:raise ValueError('No usable entry footage.')
    entry_end=max(r for l,r in entry)
    # Ending independent from combat, but always chronologically after it.
    if not ending:
        lower=max(entry_end+(f1/fps)*.65,(fight2 or fight or [(0,0)])[-1][1])
        need=f2/fps*.75
        if not (fight or fight2):
            combat_ids=np.flatnonzero(avail&flags[1]&(t>=entry_end)&(t<=end-need-1))
            if len(combat_ids):
                # Payoff must come after independently scored combat, not
                # cut off the fight because a quiet reaction scores highly.
                lower=max(lower,float(np.quantile(t[combat_ids],.82)))
        pool=np.flatnonzero(avail&flags[2]&(t>=lower+need*.5)&(t<=end-need*.25))
        if len(pool):
            # Favor later aftermath, not early combat reactions.
            j=max(pool,key=lambda k:sig[2][k]+.23*(t[k]-start)/max(1,end-start))
            anchor=float(t[j]);l=max(lower,anchor-need*.55);r=min(end,l+max(need+1,5));l=max(lower,min(l,r-need))
            ending=[(l,r)];reports.append(f'Auto payoff shortlisted near {anchor:.2f}s.')
        else:
            ending=[(max(lower,end-max(5,need+1)),end)]
            reports.append('No reliable payoff label; final available source context used.')
    ending=subtract(ending,excluded)
    if not ending or min(l for l,r in ending)<entry_end-1e-6:raise ValueError('Not enough chronological room for an ending.')
    combat_regions=[r for r in fight+fight2] if fight or fight2 else [(entry_end,min(l for l,r in ending))]
    if any(l<entry_end or r>min(x[0] for x in ending) for l,r in combat_regions):
        raise ValueError('Fight source must be after the entry and before the ending.')
    combat_regions=subtract(combat_regions,excluded)
    if not combat_regions:raise ValueError('No usable combat range.')
    # Two guided fights each get their own output budget and cut grid.
    jobs=[('entry',entry,grids[0],0)]
    if fight and fight2:
        bound=f0+f1
        possible=[r for l,r in grids[1][:-1]]
        if not possible:raise ValueError('Fight output is too short for two source ranges.')
        split=min(possible,key=lambda x:abs(x-(f0+f1/2)))
        jobs.extend([('fight',subtract(fight,excluded),[(l,r) for l,r in grids[1] if r<=split],1),
                     ('fight',subtract(fight2,excluded),[(l,r) for l,r in grids[1] if l>=split],1)])
    else:jobs.append(('fight',combat_regions,grids[1],1))
    jobs.append(('end',ending,grids[2],2))
    result=[]
    for phase,regions,grid,k in jobs:
        cancel()
        mask_scores=None
        if scout and any(l<y and r>x for l,r in grid for x,y in title_ranges):
            mask_scores=scout(t,regions,sig[k],wide,phase)
        picked=None
        strategy=(1.,.85,.70,.58)
        gaps=(1.0,0.) if k==1 and sum(r-l for l,r in regions)>sum(r-l for l,r in grid)/fps*2 else (0.,)
        required=flags[1] if k==1 else None
        rank=sig[k]
        if k==1 and _arc is not None:
            rel=s/np.maximum(s.max(1,keepdims=True),1e-9)
            ix={v:i for i,v in enumerate(labels)}
            def c(*names):return rel[:,[ix[n] for n in names]].max(1)
            battle=c('fight','exchange','clash','contact','ordinary_fight')
            prep=c('confrontation','approach','powerup','technique','detail','reaction_closeup')
            bad=c('credits','titlecard','scenery','dialogue','training')
            direct=c('punch','kick','special_hit','strong_impact')
            broad=avail&(battle>=.70)&(battle>=.95*bad)&(direct>=.55)
            strong=flags[1]|(broad&(direct>=.83))
            context=avail&((prep>=.65)|(battle>=.66))&(np.maximum(prep,battle)>=.90*bad)
            common=.65*sig[1]+.30*battle+.16*prep-.24*bad
            rank=[common.copy() for _ in grid]
            rank[0]=.30*sig[1]+.35*battle+.75*prep-.40*bad-.24*direct
            f_lo,f_hi=regions[0][0],regions[-1][1]
            strong_here=np.flatnonzero(strong&(t>=f_lo)&(t<f_hi))
            if len(strong_here):
                first,last=t[strong_here[0]],t[strong_here[-1]]
                first_cue=context&(prep>=.65)&(t<first)&(t>=f_lo)
                late_cue=strong&(t>=max(first,last-max(6.,(last-first)*.30)))&(t<f_hi)
            else:first_cue=context;late_cue=strong
            required=[(strong if i>0 and i%2==1 else (strong|context)) for i in range(len(grid))]
            if len(grid)>1 and first_cue.any():required[0]=first_cue
            required[-1]=late_cue
            fallback=[strong|broad|context for _ in grid]
            if len(grid)>1 and first_cue.any():fallback[0]=first_cue
            fallback[-1]=late_cue
            relaxed=[strong|broad|context for _ in grid];relaxed[-1]=strong
            constraints=[required,fallback,relaxed]
        else:constraints=[required]
        for constraint in constraints:
            for speed in strategy:
                for gap in gaps:
                    picked=select(t,rank,regions,grid,fps,wide,title_ranges,speed,cancel,gap,mask_scores,constraint,([np.zeros(len(t),bool)]+[highlights]*(len(grid)-1) if _arc is not None and k==1 and len(grid)>1 else highlights if k==1 else None),scene_cuts)
                    if picked is not None:break
                if picked is not None:break
            if picked is not None:break
        if picked is None:raise ValueError(f'Not enough unique {phase} footage with required evidence for its requested output length. Expand its source range or reduce its duration; regular motion is not used as a fight substitute.')
        if speed<.999:reports.append(f'{phase.title()}: {speed:.2f}x fallback because unique 1x footage could not fit the required source/evidence and output budget.')
        for (l,r),(sl,sr,score) in zip(grid,picked):
            ids=(t>=sl)&(t<sr);valid=bool(flags[k][ids].any())
            guided=bool({'entry':a.entry_range,'fight':a.fight_range or a.fight_range_2,'end':a.end_range}[phase])
            role=('entry','attack','finish')[k] if valid else ('opening','sequence','reaction')[k]
            if _arc is not None and k==1 and not valid and ids.any():
                phase_cues={name:float(c(name)[ids].max()) for name in ('confrontation','approach','powerup')}
                name=max(phase_cues,key=phase_cues.get)
                if phase_cues[name]>=.65:role=name
            result.append(dict(start=sl,end=sr,frames=r-l,phase=phase,role=role,
                               evidence=valid,highlight=bool(k==1 and highlights[ids].any()),guided=guided,score=score,beat_cut=bool(l and l in {round(b*fps) for b in beats}),important=r-l>2*fps,
                               output_start=l,output_end=r,title_ready=bool(mask_scores is not None and mask_scores[ids].size and mask_scores[ids].max()>.25)))
    return result,reports,titles


# ---- Cinematic Analysis (existing implementation, consolidated) ----
def motion_features(frames):
    """Return localized change, likely cut/flash, and black-frame indicators.

    Input: N x H x W grayscale uint8. Suppress uniform lighting changes,
    scene cuts and letterbox borders; use block activity for small punches.
    """
    f=np.asarray(frames,dtype=np.float32)/255
    if len(f)<2:return np.empty(0),np.empty(0,dtype=bool)
    f=f[:,f.shape[1]//10:-f.shape[1]//10 or None,f.shape[2]//10:-f.shape[2]//10 or None]
    prev,cur=f[:-1],f[1:]
    d=cur-prev
    global_shift=np.median(d,axis=(1,2),keepdims=True)
    residual=np.abs(d-global_shift)
    coverage=(residual>.055).mean((1,2))
    magnitude=np.abs(d).mean((1,2))
    # Histograms distinguish hard edits from localized subject movement.
    hist=np.array([np.bincount(np.minimum(15,(x*16).astype(np.int32)).ravel(),minlength=16)/x.size for x in f])
    hist_diff=np.abs(np.diff(hist,axis=0)).sum(1)*.5
    black=(f.mean((1,2))<.025)&(f.std((1,2))<.045)
    reject=(np.abs(global_shift[:,0,0])>.12)|(magnitude>.32)|((magnitude>.13)&(hist_diff>.48))|((coverage>.88)&(magnitude>.14))|black[:-1]|black[1:]
    h,w=residual.shape[1:];h=h//4*4;w=w//4*4
    if min(h,w)>=4:
        blocks=residual[:,:h,:w].reshape(len(d),4,h//4,4,w//4).mean((2,4)).reshape(len(d),16)
        local=np.sort(blocks,axis=1)[:,-4:].mean(1)
    else:local=residual.mean((1,2))
    strength=np.clip(.55*residual.mean((1,2))+.45*local,0,.25)
    strength=np.where(reject|(coverage<.012),0.,strength)
    return strength,reject


def temporal_support(t, values, available, radius=1.6):
    """Neighbor support in real source time, including irregular dense samples."""
    t=np.asarray(t,float);values=np.asarray(values,float);available=np.asarray(available,bool)
    out=np.zeros(len(t))
    for i,at in enumerate(t):
        lo,hi=np.searchsorted(t,[at-radius,at+radius],side='left')
        ids=np.arange(lo,hi);ids=ids[available[ids]&(ids!=i)]
        if len(ids):out[i]=float(np.max(values[ids]))
    return out


def refinement_windows(t,scores,motion,labels,regions,rate,limit=12):
    """Balanced bounded shortlist: quiet reveals, attacks and payoff independently.
    The full coarse scan remains in the final evidence, including calm material.
    """
    t=np.asarray(t,float);s=np.asarray(scores,float);m=np.asarray(motion,float)
    if not len(t) or rate>=2:return []
    ix={k:i for i,k in enumerate(labels)}
    rel=s/np.maximum(s.max(1,keepdims=True),1e-9)
    def group(*names):return rel[:,[ix[k] for k in names]].max(1)
    bad=group('credits','titlecard','scenery','dialogue','training')
    pose=group('static_pose','reaction_closeup','ordinary_fight')
    punch=group('punch','kick','special_hit','strong_impact')
    entry=group('arrival','arrival_context','entry','reveal_pose')
    end=group('finish','defeat','reaction')
    ranks=[entry-.37*bad-.12*punch, punch-.30*pose-.28*bad+.18*np.clip(m/.10,0,1), end-.3*bad]
    candidates=[]
    for rank,quota in zip(ranks,(4,6,2)):
        picked=[]
        for j in sorted(range(len(t)),key=lambda k:-rank[k]):
            if rank[j]<.25:break
            at=float(t[j]);region=next(((l,r) for l,r in regions if l<=at<r),None)
            if region is None:continue
            l,r=region
            lo=max(l,at-1.5);hi=min(r,at+1.5)
            if hi-lo<.7 or any(abs(at-x)<5 for x in picked):continue
            if any(min(hi,y)-max(lo,x)>1.0 for x,y in candidates):continue
            picked.append(at);candidates.append((lo,hi))
            if len(picked)>=quota or len(candidates)>=limit:break
        if len(candidates)>=limit:break
    return sorted(candidates)


def action_anchor(t,scores,motion,labels,lo,hi,role,eligible=None):
    """Strongest sampled semantic cue, not an assertion of physical contact."""
    t=np.asarray(t);idx=np.flatnonzero((t>=lo)&(t<hi))
    if eligible is not None:idx=idx[np.asarray(eligible,bool)[idx]]
    if not len(idx):return (lo+hi)/2,'context'
    ix={k:i for i,k in enumerate(labels)}
    keys={'attack':('punch','kick','special_hit','strong_impact'),
          'entry':('arrival','arrival_context','entry','reveal_pose'),
          'finish':('finish','defeat','reaction')}.get(role)
    if not keys:return (lo+hi)/2,'context'
    p=np.asarray(scores)[idx][:,[ix[x] for x in keys]]
    rel=p/np.maximum(np.asarray(scores)[idx].max(1,keepdims=True),1e-9)
    v=rel.max(1)
    if role=='attack':v+=.16*np.clip(np.asarray(motion)[idx]/.10,0,1)
    # Avoid exact boundaries when similar evidence exists inside the shot.
    v-=.12*(np.abs(t[idx]-(lo+hi)/2)/max(.01,(hi-lo)/2))
    j=int(np.argmax(v));k=int(np.argmax(p[j]))
    return float(t[idx[j]]),keys[k]


def eased_ramp(length,duration,anchor,role='attack'):
    """Piecewise-linear inverse time map with smooth velocity shoulders.
    Durations sum exactly; every segment is between 0.5x and 1.6x.
    """
    if min(length,duration)<.65 or duration<1.1:return None
    avg=length/duration
    if not .53<avg<1.5:return None
    center=min(.76,max(.24,anchor/length))
    # More time near the event; gentle entries, stronger attack emphasis.
    width=.18 if role=='attack' else .23
    weights=[];edges=np.linspace(0,length,9)
    for l,r in zip(edges[:-1],edges[1:]):
        x=(l+r)/(2*length)
        weights.append(1+(.95 if role=='attack' else .60)*math.exp(-.5*((x-center)/width)**2))
    weights=np.array(weights)
    for mix in (1.,.75,.5,.25):
        w=1+(weights-1)*mix
        d=duration*w/w.sum()
        speeds=np.diff(edges)/d
        if speeds.min()>=.5 and speeds.max()<=1.6:
            d[-1]=duration-float(d[:-1].sum())
            return [(float(l),float(r),float(v)) for l,r,v in zip(edges[:-1],edges[1:],d)]
    return None


# ---- Anime Analysis (existing implementation, consolidated) ----
MODEL_DIR = Path.home() / '.videomate' / 'x3d'
SCENE_FPS = 8
COMBAT_LABELS = {'punching person (boxing)', 'drop kicking', 'wrestling',
                 'kickboxing', 'boxing', 'martial arts', 'headbutting'}

def scene_backend():
    try:
        from scenedetect.detectors import AdaptiveDetector
        return 'PySceneDetect AdaptiveDetector', AdaptiveDetector
    except Exception:
        return 'built-in RGB cut heuristic (install PySceneDetect for adaptive detection)', None

def model_identity():
    try:
        return [(p.name,p.stat().st_size,p.stat().st_mtime_ns) for p in
                (MODEL_DIR/'x3d_s.onnx',MODEL_DIR/'model.json')]
    except OSError:
        return None

def _dedup(values, separation=.32):
    out=[]
    for v in sorted(values):
        if not out or v-out[-1]>=separation:out.append(float(v))
    return out

def scan_scenes(info, regions, ffmpeg, base_ff, capture, cancel, check, progress):
    backend, detector=scene_backend()
    cuts=[];rate=SCENE_FPS;w,h=128,72
    for l,r in regions:
        # Bounded memory, including 1s overlap for adaptive cut context.
        for first in np.arange(l,r,30.):
            check(cancel)
            lo=max(l,float(first)-1.);hi=min(r,float(first)+31.)
            if hi-lo<.5:continue
            progress(f'Source scene scan {first:.0f}–{min(first+30,r):.0f}s • {rate} FPS',15)
            raw=capture(base_ff(ffmpeg)+['-ss',f'{lo:.6f}','-i',info['path'],'-t',f'{hi-lo:.6f}',
                    '-map','0:V:0','-an','-sn','-dn','-vf',f'fps={rate},scale={w}:{h}:flags=fast_bilinear',
                    '-pix_fmt','bgr24','-threads','1','-f','rawvideo','pipe:1'],
                    cancel,max(60.,(hi-lo)*3+20))
            n=len(raw)//(w*h*3)
            frames=np.frombuffer(raw[:n*w*h*3],np.uint8).reshape(n,h,w,3)
            if len(frames)<3:continue
            if detector:
                d=detector(adaptive_threshold=3.,min_scene_len=3,window_width=2,min_content_val=15.)
                idx=[]
                for j,frame in enumerate(frames):
                    if j%32==0:check(cancel)
                    idx.extend(d.process_frame(j,frame))
            else:
                # It's a fallback, not PySceneDetect: strong discontinuity
                # relative to surrounding frames, plus absolute threshold.
                img=frames[:,5:-5,8:-8].astype(np.int16)
                dif=np.abs(np.diff(img,axis=0)).mean((1,2,3))
                idx=[]
                for j,v in enumerate(dif):
                    neighborhood=np.r_[dif[max(0,j-2):j],dif[j+1:j+3]]
                    if v>=24 and v>=2.8*max(3.,float(neighborhood.mean()) if len(neighborhood) else 3.):
                        # avoid a single-frame flash that immediately returns
                        if 0<j+1<len(img)-1 and np.abs(img[j+2]-img[j]).mean()<min(12.,v*.35):continue
                        idx.append(j+1)
            for j in idx:
                at=lo+float(j)/rate
                if first<=at<min(first+30,r) and l+.15<at<r-.15:cuts.append(at)
    return _dedup(cuts),backend

def scene_segment(lo,hi,at,cuts):
    return (max([lo]+[c for c in cuts if lo<c<=at]),
            min([hi]+[c for c in cuts if at<c<hi]))

def shortlist(t, rank, regions, cuts, limit=12):
    selected=[]
    # Seek several distinct temporal windows; never cross a source cut.
    for j in np.argsort(-np.asarray(rank)):
        at=float(t[j]);score=float(rank[j])
        if not np.isfinite(score) or score<.24:break
        if any(abs(at-v[2])<2.6 for v in selected):continue
        region=next(((l,r) for l,r in regions if l<=at<r),None)
        if region is None:continue
        l,r=scene_segment(*region,at,cuts)
        if r-l<.7:continue
        lo=max(l,min(at-1.3,r-2.6));hi=min(r,lo+2.6)
        if any(min(hi,b)-max(lo,a)>.4 for a,b,_ in selected):continue
        selected.append((lo,hi,at))
        if len(selected)>=limit:break
    return sorted(selected)

class X3DVerifier:
    def __init__(self, directory=MODEL_DIR):
        import onnxruntime as ort
        directory=Path(directory)
        self.meta=json.loads((directory/'model.json').read_text(encoding='utf8'))
        if self.meta.get('format')!='mmaction2-x3d-s-v1':raise ValueError('Unsupported X3D model bundle; run setup again.')
        self.labels=[str(x).lower().strip() for x in self.meta['labels']]
        self.size=int(self.meta['size']);self.frames=int(self.meta['frames'])
        self.mean=np.asarray(self.meta['mean'],np.float32).reshape(1,3,1,1,1)
        self.std=np.asarray(self.meta['std'],np.float32).reshape(1,3,1,1,1)
        if len(self.labels)!=400 or self.size not in (160,182) or self.frames!=13 or np.any(self.std<=0):raise ValueError('Invalid X3D model metadata.')
        self.ids=np.array([i for i,x in enumerate(self.labels) if x in COMBAT_LABELS],int)
        if not len(self.ids):raise ValueError('X3D combat labels missing.')
        opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
        self.session=ort.InferenceSession(str(directory/'x3d_s.onnx'),sess_options=opts,providers=['CPUExecutionProvider'])
        self.name=self.session.get_inputs()[0].name
    def predict(self, frames):
        # Repeated sampling is confined to classifier input, never output video.
        indices=np.linspace(0,len(frames)-1,self.frames).round().astype(int)
        x=frames[indices].transpose(3,0,1,2)[None].astype(np.float32)
        x=(x-self.mean)/self.std
        logits=np.asarray(self.session.run(None,{self.name:x})[0],float).reshape(-1)
        if len(logits)!=len(self.labels) or not np.all(np.isfinite(logits)):raise ValueError('Unexpected X3D output.')
        p=np.exp(logits-logits.max());p/=p.sum()
        best=int(self.ids[np.argmax(p[self.ids])]);rank=int(np.sum(p>p[best]))+1
        prob=float(p[best])
        support=float(np.clip((prob-.035)/.28,0,1)) if rank<=5 else 0.
        return dict(label=self.labels[best],probability=prob,rank=rank,support=support)

def verify_action(info, windows, ffmpeg, base_ff, capture, cancel, check, progress):
    model=X3DVerifier()
    out=[]
    for i,(lo,hi,at) in enumerate(windows):
        check(cancel)
        progress(f'X3D action recheck {i+1}/{len(windows)} • {at:.2f}s',16)
        z=model.size
        raw=capture(base_ff(ffmpeg)+['-ss',f'{lo:.6f}','-i',info['path'],'-t',f'{hi-lo:.6f}',
            '-map','0:V:0','-an','-sn','-dn','-vf',f'fps=5,scale={z}:{z}:force_original_aspect_ratio=increase,crop={z}:{z}',
            '-pix_fmt','rgb24','-threads','1','-f','rawvideo','pipe:1'],cancel,35)
        n=len(raw)//(z*z*3)
        if n<3:continue
        result=model.predict(np.frombuffer(raw[:n*z*z*3],np.uint8).reshape(n,z,z,3))
        out.append(dict(start=lo,end=hi,anchor=at,**result))
    return out

def support_at(times,results):
    v=np.zeros(len(times),float)
    for row in results:
        mask=(times>=row['start'])&(times<row['end'])
        v[mask]=np.maximum(v[mask],float(row['support']))
    return v


# ---- Badass Entry (existing implementation, consolidated) ----
def reveal_windows(t, scores, motion, quality, names, available, start, end, limit=3):
    """Return one shortlist per minute, plus a soft early preference.

    Deliberately independent of the chosen combat encounter. A long marked
    selection must not discard a reveal because the eventual fight is far away.
    """
    t = np.asarray(t, dtype=float)
    scores = np.asarray(scores, dtype=float)
    m = np.asarray(motion, dtype=float)
    q = np.asarray(quality, dtype=float)
    available = np.asarray(available, dtype=bool)
    if not len(t):
        return []
    idx = {name: i for i, name in enumerate(names)}
    rel = scores / np.maximum(scores.max(axis=1, keepdims=True), 1e-8)
    def signal(*keys):
        return np.max(rel[:, [idx[k] for k in keys]], axis=1)
    entry = signal(*[k for k in ('entry','arrival','reveal_pose') if k in idx])
    pose = signal('solo_aura', 'approach', 'wide_subject')
    detail = signal('detail')
    bad = signal('credits', 'titlecard', 'scenery', 'dialogue')
    fight = signal('fight', 'exchange', 'contact', 'clash')
    # A weapon close-up is not an entrance by itself. No minimum motion.
    base = .56*entry + .18*pose + .09*detail + .12*q - .25*bad - .13*fight*m - .08*m
    eligible = available & (entry >= .63) & (entry >= .80*bad) & (q >= .12)
    base = np.where(eligible, base, 0.)
    step = float(np.median(np.diff(t))) if len(t)>1 else 1.
    radius = max(1, round(1.25/max(.1, step)))
    padded = np.pad(base, (radius,radius), mode='edge')
    mean = np.convolve(padded, np.ones(2*radius+1)/(2*radius+1), 'valid')
    strength = .58*base + .42*mean
    # Marked start is user intent, but not a hard cutoff: a far later
    # convincing reveal can beat a weak early pose.
    early = .13*np.exp(-np.maximum(0,t-start)/90.)
    rank = strength + early
    out = []
    for lo in np.arange(start,end,60.):
        hi=min(end,lo+60.)
        ids=np.flatnonzero(eligible & (t>=lo) & (t<hi) & (strength>=.24))
        retained=[]
        for j in sorted(ids, key=lambda j: -rank[j]):
            at=float(t[j])
            if any(abs(at-v['at'])<4. for v in retained):
                continue
            retained.append(dict(at=at, strength=float(strength[j]), rank=float(rank[j]),
                                 entry=float(entry[j]), nuisance=float(bad[j])))
            if len(retained)>=limit:break
        out.extend(retained)
    return sorted(out,key=lambda x:-x['rank'])


def connected_cloud_blocks(blocks,start,end,excluded,duration):
    """Lock cloud observations to one temporal combat cluster. Preferred AI
    IDs rank clusters but cannot authorize fallback across an entire episode."""
    choices=[]
    for left,right in subtract([(start,end)],excluded):
        all_b=[b for b in blocks if left<=b['start']<b['end']<=right]
        attacks=sorted([b for b in all_b if b.get('role')=='attack'],key=lambda b:b['start'])
        groups=[]
        for b in attacks:
            if not groups or b['start']-max(x['end'] for x in groups[-1])>22:
                groups.append([b])
            else:groups[-1].append(b)
        for g in groups:
            lo=max(left,g[0]['start']-min(45,max(12,duration*.65)))
            hi=min(right,max(b['end'] for b in g)+min(25,max(8,duration*.35)))
            if hi-lo<duration*.60:continue
            # Include complete setup and payoff clips intersecting the edge.
            edge=[b for b in all_b if b['start']<hi and b['end']>lo and b['end']-b['start']<=8]
            if edge:lo=max(left,min(lo,min(b['start'] for b in edge)));hi=min(right,max(hi,max(b['end'] for b in edge)))
            pool=[b for b in all_b if lo<=b['start']<b['end']<=hi]
            if not pool:continue
            first=g[0]['start'];last=max(b['end'] for b in g)
            pre=any(b.get('role') in ('entry','confrontation','approach','powerup') and b['start']<first for b in pool)
            post=any(b.get('role') in ('finish','reaction') and b['end']>last for b in pool)
            merit=sum(float(b.get('cinematic_score',.4))+.75*bool(b.get('preferred')) for b in g)
            rank=min(12.,merit)+2*pre+2*post
            choices.append((rank,lo,hi,pool))
    if not choices:raise ValueError('Cloud vision did not return a connected attack sequence with enough context. Try local AI, a shorter edit or a clearer source.')
    _,lo,hi,pool=max(choices,key=lambda x:x[0])
    return pool,lo,hi

# ----- Combat-first planner (same TinyCLIP, no new runtime or weights) -----
# The old "entry -> contextual shots -> payoff" path overvalued magic effects
# and could accept preparations for half the fight slots. This path requires
# contrastive combat evidence in every fight slot and detects the last sustained
# combat burst before choosing a final-hit candidate.
def combat_evidence(t, scores, motion, quality, labels, available=None, action_support=None):
    t=np.asarray(t,float);s=np.asarray(scores,float);m=np.asarray(motion,float)
    avail=np.ones(len(t),bool) if available is None else np.asarray(available,bool)
    if not avail.any():raise ValueError('All source samples are skipped.')
    ix={v:i for i,v in enumerate(labels)}
    log=np.log(np.maximum(s,1e-9))
    # Remove the per-image softmax denominator and per-prompt bias. Estimate
    # prompt baselines on an approximately uniform source-time grid, so dense
    # rechecks cannot skew the whole-episode calibration.
    centered=log-log.mean(1,keepdims=True)
    base=[]
    last=-np.inf
    for j in np.flatnonzero(avail):
        if t[j]-last>=1.85:
            base.append(j);last=t[j]
    if not base:base=list(np.flatnonzero(avail))
    centered=centered-np.median(centered[base],axis=0)
    def mx(names, raw=False):
        arr=log if raw else centered
        return arr[:,[ix[n] for n in names]].max(1)
    physical=('physical_contact','physical_exchange','physical_kick','physical_weapon','physical_throw',
              'combat_pair','punch','kick','contact','exchange','clash')
    noncombat=('magic_only','charge_only','face_only','talk_only','fist_only','dialogue','training',
               'scenery','credits','titlecard','reaction_closeup')
    magic=('combat_magic','special_hit')
    negative=mx(noncombat);negative_raw=mx(noncombat,True)
    p=mx(physical)-negative;pr=mx(physical,True)-negative_raw
    g=mx(magic)-negative;gr=mx(magic,True)-negative_raw
    impact=mx(('strong_impact','impact'))
    payoff=mx(('falling_opponent','victory_pose','defeat'))-negative
    payoff_raw=mx(('falling_opponent','victory_pose','defeat'),True)-negative_raw
    clip=lambda x:np.clip(x,0,1)
    pp=clip((.65*p+.35*pr+.8)/3.2)
    pp=.8*pp+.2*clip((mx(tuple(n for n in physical if n!='combat_pair'))-negative+.65)/3.2)
    gp=clip((.7*g+.3*gr+.7)/3.2)
    ip=clip((impact+.6)/3.2)
    mm=clip(m/max(.04,float(np.percentile(m[base],90))))
    credits=mx(('credits','titlecard','scenery'),True)>np.maximum(mx(physical,True),mx(magic,True))+.65
    valid=((pp>=.48)&(mm>=.35)&(pr>=-.30))|((gp>=.57)&(mm>=.48)&(gr>=.12)&(pp>=.19))
    # Auxiliary action recognition is optional, never enough without visual
    # compatibility and motion. Magic/flash-only is not a contact.
    if action_support is not None:
        aux=clip(np.asarray(action_support,float))
        valid|=(aux>=.55)&(pp>=.40)&(pr>=-.10)&(mm>=.35)
    valid&=avail&~credits
    rank=(.58*pp+.16*gp+.20*mm+.06*ip)*valid
    # Last-hit emphasis favors an actual physical / opposing-fighter cue instead
    # of a large magical flare after impact. Short, very clear contacts can win.
    final_rank=(.54*clip((pr+.3)/4.6)+.23*pp+.16*rank+.07*mm)*valid
    ending_rank=clip((.7*payoff+.3*payoff_raw+.6)/3.2)*(1-.55*mm)
    ending_rank[credits|~avail]=0.
    ending=(ending_rank>=.34)&(payoff_raw>=.4)&(mm<.65)&avail&~credits
    # Strong direct hits remain the first choice. Anime has held drawings,
    # motion smear, effects-obscured weapons and sword techniques; a single
    # static-image classifier must not veto the whole connected sequence.
    legacy=signals(s,motion,quality,labels,avail,t,action_support)[1][1]
    balanced=valid|(((pp>=.27)&(pr>=-.85)&((mm>=.15)|(pr>=.65)))|
                    ((gp>=.34)&(gr>=-.55)&((mm>=.15)|(gr>=.65))))
    # For short all-action clips, subtracting the source's own prompt median
    # can suppress all actions. Ground another rescue signal in absolute
    # visual compatibility, without allowing a pure motion-only candidate.
    balanced|=legacy&(np.maximum(pr,gr)>=-.15)&(mm>=.20)
    balanced&=avail&~credits
    # Context includes neighboring follow-through, dodges and sword swings
    # that were not recognized as physical contact. It must be close to a
    # supported action and still have some positive visual/motion evidence.
    anchors=t[balanced]
    nearby=np.zeros(len(t),bool)
    if len(anchors):
        pos=np.searchsorted(anchors,t)
        prev=anchors[np.maximum(0,pos-1)];nxt=anchors[np.minimum(len(anchors)-1,pos)]
        nearby=np.minimum(abs(t-prev),abs(t-nxt))<=2.4
    context=balanced|(nearby & legacy & ((pr>=-1.15)|(gr>=-.85)) &
                      ((mm>=.10)|(np.maximum(pr,gr)>=.10)))
    context&=avail&~credits
    # Rank weaker candidates below genuinely contrasted hits. Terminal
    # highlights are chosen among actual balanced candidates, never context.
    base_rank=.46*pp+.20*gp+.22*mm+.12*ip
    balanced_rank=np.where(balanced,.34*base_rank+.20+1.10*rank,0.)
    context_rank=np.where(context,np.where(balanced,balanced_rank,.18+.26*base_rank),0.)
    balanced_final=np.where(balanced,.46*clip((pr+.8)/3.4)+.23*pp+.16*gp+.15*mm+.85*final_rank,0.)
    # Raw fight-vs-pose margin is separate from episode-normalized labels:
    # a still face/charge/victory frame should not win just because it is
    # unusual in that episode. Motion is a supporting cue, never a fight label.
    opposed=mx(('physical_contact','physical_exchange','physical_kick','physical_weapon',
                'physical_throw','combat_pair','contact','exchange','clash','combat_magic','special_hit'),True)
    pose_raw=mx(('static_pose','face_only','talk_only','reaction_closeup','solo_aura',
                 'charge_only','victory_pose','falling_opponent','dialogue','training'),True)
    margin=opposed-pose_raw
    pose_penalty=clip((.65-margin)/2.)*(1-.60*mm)
    live=clip(.48*clip((margin+.6)/2.6)+.37*mm+.15*np.asarray(quality,float))
    impact_raw=mx(('strong_impact','special_hit','physical_contact','physical_kick','physical_throw','physical_weapon','combat_magic'),True)
    spectacle=clip((impact_raw-pose_raw+.5)/3.)*(.40+.60*mm)
    # Strong contact, active exchanges and actual magic attacks outrank
    # generic 'battle' labels, speeches and held character poses.
    action_priority=np.maximum(0.,.60*live+.40*spectacle-.58*pose_penalty)
    active=balanced & ((mm>=.30)&(margin>=-.75) | (margin>=.45)&(mm>=.15))
    strong=valid & active
    # Keep a brief visually compatible impact even if there is little
    # inter-frame movement (held impact drawings are common in anime).
    strong|=valid & (margin>=.85)&(spectacle>=.46)
    rank=np.where(strong,rank*(.70+.30*live)+.32*action_priority,0.)
    final_rank=np.where(strong,np.maximum(0.,final_rank+.38*spectacle+.14*live-.25*pose_penalty),0.)
    balanced_rank=np.where(balanced,np.maximum(0.,balanced_rank+.42*action_priority-.20*pose_penalty),0.)
    context_rank=np.where(context,np.where(balanced,balanced_rank,.14+.18*action_priority),0.)
    balanced_final=np.where(balanced,np.maximum(0.,balanced_final+.34*spectacle+.12*live-.28*pose_penalty),0.)
    return dict(rank=rank,valid=strong,final_rank=final_rank,ending_rank=ending_rank,
                ending=ending,physical=pp,magic=gp,motion=mm,credit=credits,
                balanced=balanced,balanced_rank=balanced_rank,balanced_final=balanced_final,
                context=context,context_rank=context_rank,priority=action_priority,
                active=active,spectacle=spectacle,pose_penalty=pose_penalty)


def combat_view(ev,tier):
    if tier=='strict':return ev
    # Arc selection only uses direct or balanced action; weaker context can
    # fill gaps inside that arc but cannot create a new encounter/final hit.
    return dict(ev,valid=ev['balanced'],rank=ev['balanced_rank'],final_rank=ev['balanced_final'])


class CombatPlanUnavailable(ValueError):
    pass


def combat_arcs(t, ev, regions, output_seconds):
    """Find sustained attack runs, joining pauses/flashbacks without filling
    them. An isolated late reaction does not become a new final blow."""
    t=np.asarray(t,float);valid=ev['valid'];rank=ev['rank']
    out=[]
    for left,right in regions:
        ids=np.flatnonzero(valid&(t>=left)&(t<right))
        if not len(ids):continue
        # Count distinct real-time seconds, not denser recheck samples.
        def events(g):
            return len(np.unique(np.floor(t[g]/2).astype(int)))
        groups=np.split(ids,np.flatnonzero(np.diff(t[ids])>18)+1)
        groups=[g for g in groups if events(g)>=2]
        if not groups:
            # A very short source can contain one actual strike. Do not invent
            # filler; fit checks below still require enough distinct footage.
            if right-left<=18 and len(ids):groups=[ids]
            else:continue
        chains=[]
        for group in groups:
            if chains and t[group[0]]-t[chains[-1][-1][-1]]<=100:
                chains[-1].append(group)
            else:chains.append([group])
        for chain in chains:
            # Keep the terminal sustained group even after a long middle
            # flashback; cap the backward search for unusually long sources.
            # A weak late reaction must not outrank the real episode climax
            # simply for occurring closer to the ending credits. Keep the
            # latest sustained group with competitive final-action evidence.
            maxima=[float(ev['final_rank'][g].max(initial=0.)) for g in chain]
            peak=max(maxima)
            terminal_i=max(i for i,v in enumerate(maxima) if v>=.72*peak)
            chain=chain[:terminal_i+1]
            terminal=chain[-1]
            last=float(t[terminal[-1]])
            if 'active' in ev:
                active_tail=terminal[ev['active'][terminal] & (ev['priority'][terminal]>=.35)]
                if len(active_tail):
                    last=float(t[active_tail[-1]])
                    terminal=terminal[t[terminal]<=last+.01]
            first=max(float(t[chain[0][0]])-2,left,last-600.)
            chosen=np.concatenate(chain);chosen=chosen[(t[chosen]>=first)&(t[chosen]<=last+.01)]
            if not len(chosen):continue
            bins=np.floor(t[chosen]/2).astype(int)
            peak=np.array([rank[chosen[bins==i]].max() for i in np.unique(bins)])
            # Terminal anchor belongs to the last intense run, not just the
            # strongest early burst. Prefer physical contact over an effect.
            tail=terminal[t[terminal]>=last-28.]
            if not len(tail):continue
            short=sorted(tail,key=lambda j:-ev['final_rank'][j])
            anchor=float(t[short[0]])
            # Measure coverage by distinct temporal events and intensity;
            # prefer the whole linked encounter over a very short setup.
            score=float(np.sort(peak)[-max(3,int(output_seconds/2)):].sum())
            score+=.17*min(events(chosen),max(8,output_seconds))
            score+=1.8*float(ev['final_rank'][short[0]])
            if 'priority' in ev:
                score+=.65*float(np.sort(ev['priority'][chosen])[-min(10,len(chosen)):].sum())
            # Compare actual supported events with span; all strong action
            # still remains eligible across long story gaps.
            score-=.0015*max(0.,last-first-90.)
            finish_lo=max(first,float(t[terminal[0]])-2,anchor-9)
            finish_hi=min(right,last+3.)
            out.append(dict(start=first,end=finish_hi,first_action=float(t[chosen[0]]),
                last_action=last,anchor=anchor,rank=score,terminal=(finish_lo,finish_hi),
                fight=[(first,finish_hi)],entry=[],ending=[(finish_lo,finish_hi)],
                direct_samples=events(chosen),entry_score=0.,end_score=float(ev['final_rank'][short[0]]),
                anchors=[float(t[j]) for j in short[:6]]))
    return sorted(out,key=lambda a:-a['rank'])[:8]


def combat_rechecks(t, ev, regions, arcs, rate, extra=False):
    """Bounded fine scan around real shortlisted moments, not the whole episode.
    Default: terminal contact + 4 action windows. Optional: 4 more action windows."""
    if rate>=2 or not arcs:return []
    arc=arcs[0];t=np.asarray(t,float)
    items=[]
    def add(center, radius):
        reg=next(((l,r) for l,r in regions if l<=center<r),None)
        if reg is None:return
        l,r=max(reg[0],center-radius),min(reg[1],center+radius)
        if r-l<.75 or any(min(r,y)-max(l,x)>.25 for x,y in items):return
        items.append((l,r))
    # One terminal window, plus a second candidate if distinct. Enough timing
    # context to locate the contact inside a 2s cut rather than at its edge.
    add(arc['anchor'],4.)
    if len(arc['anchors'])>1 and abs(arc['anchors'][1]-arc['anchor'])>=8:
        add(arc['anchors'][1],3.)
    ids=np.flatnonzero(ev['valid']&(t>=arc['start'])&(t<arc['end']))
    limit=10 if extra else 7
    # Cover the strongest distinct instants across the encounter, not the
    # same continuous glow/pose in a cluster of adjacent windows.
    for j in sorted(ids,key=lambda i:-(ev['rank'][i]+.55*ev.get('priority',ev['rank'])[i])):
        if len(items)>=limit:break
        add(float(t[j]),2.15)
    return sorted(items)


def build_combat(a,t,s,m,q,labels,start,end,total,beats,excluded,tc,cancel,
                 scout=None,scene_cuts=(),action_support=None):
    """Keep successful strict plans unchanged. Recover sparse anime evidence
    progressively, without changing requested duration or source restrictions.
    """
    ev=combat_evidence(t,s,m,q,labels,allowed_samples(t,excluded),action_support)
    last=None
    # Strict, balanced direct-action, and then connected context. Slowing
    # ordinary clips is a last resort and bounded to keep CPU flow manageable.
    for tier,speed in (('strict',1.),('balanced',1.),('context',1.),('context',.85)):
        cancel()
        try:
            return _build_combat(a,t,s,m,q,labels,start,end,total,beats,excluded,tc,cancel,
                 scout,scene_cuts,action_support,_ev=ev,tier=tier,fight_speed=speed)
        except CombatPlanUnavailable as exc:last=exc
    # Keep the original feasibility path for unusually sparse/short footage.
    for tier,speed in (('strict',1.),('balanced',1.),('context',1.),('context',.85)):
        cancel()
        try:
            return _build_combat(a,t,s,m,q,labels,start,end,total,beats,excluded,tc,cancel,
                 scout,scene_cuts,action_support,_ev=ev,tier=tier,fight_speed=speed,adaptive=False)
        except CombatPlanUnavailable as exc:last=exc
    raise ValueError('AI found too little usable combat footage for this length, even after the automatic combat-context recovery. Try Detailed scan or a shorter edit. Source restrictions were preserved.') from last


def _build_combat(a,t,s,m,q,labels,start,end,total,beats,excluded,tc,cancel,
                 scout=None,scene_cuts=(),action_support=None,_ev=None,tier='strict',fight_speed=1.,adaptive=True):
    """Frame-exact Fight -> final-hit candidate; never use footage outside
    allowed source ranges. The recovery tier prefers real impact evidence.
    """
    fps=a.fps;f0,f1,f2=phase_lengths(total,fps,a.entry_seconds,a.fight_seconds,a.ending_seconds)
    entry=ranges(a.entry_range,start,end,tc)
    fight=ranges(a.fight_range,start,end,tc);fight2=ranges(a.fight_range_2,start,end,tc)
    ending=ranges(a.end_range,start,end,tc)
    if any(len(x)>1 for x in (entry,fight,fight2,ending)):
        raise ValueError('Each source guide accepts one START-END range.')
    guides=(entry if f0 else [])+fight+fight2+ending
    if any(guides[i][1]>guides[i+1][0] for i in range(len(guides)-1)):
        raise ValueError('Source guides must be in chronological order without overlap.')
    avail=allowed_samples(t,excluded);regions=subtract([(start,end)],excluded)
    original=_ev if _ev is not None else combat_evidence(t,s,m,q,labels,avail,action_support)
    ev=combat_view(original,tier)
    strong=original['valid']
    pool_valid=original['context'] if tier=='context' else ev['valid']
    pool_rank=original['context_rank'] if tier=='context' else ev['rank']
    oldsig,oldflags,wide=signals(s,m,q,labels,avail,t,action_support)
    titles=timed_titles(a.timed_text,total,fps,tc)
    # Title masks must not steer combat selection toward static character poses.
    title_ranges=[(x['start_frame'],x['end_frame']) for x in titles]
    explicit=bool(fight or fight2 or ending or (f0 and entry))
    if explicit:
        combat_regions=subtract(fight+fight2 or [(max(start,entry[-1][1] if f0 and entry else start),
                       ending[0][0] if ending else end)],excluded)
        final_regions=subtract(ending or (fight2 or fight or combat_regions),excluded)
        arcs=combat_arcs(t,ev,final_regions,f1/fps)
        if not arcs:
            # An explicitly guided short final window can have one strong hit.
            ids=np.flatnonzero(ev['valid']&np.logical_or.reduce([(t>=l)&(t<r) for l,r in final_regions])) if final_regions else []
            if len(ids):
                j=max(ids,key=lambda i:ev['final_rank'][i]);at=float(t[j]);l,r=next((l,r) for l,r in final_regions if l<=at<r)
                arcs=[dict(start=l,end=r,first_action=at,last_action=at,anchor=at,rank=1.,terminal=(l,r),fight=[(l,r)],direct_samples=len(ids),anchors=[at])]
        for arc in arcs:
            arc['combat_regions']=combat_regions
            if combat_regions:
                # The final guide is often later than the manually selected
                # fight range; do not restrict the fight itself to that guide.
                arc['start']=min(l for l,r in combat_regions)
                allowed=np.zeros(len(t),bool)
                for l,r in combat_regions:allowed|=(t>=l)&(t<r)
                ids=np.flatnonzero(allowed&ev['valid'])
                if len(ids):arc['first_action']=float(t[ids[0]])
            if ending:arc['final_regions']=final_regions
    else:
        use_regions=regions
        arcs=combat_arcs(t,ev,use_regions,(f1+f2)/fps)
    if not arcs:raise CombatPlanUnavailable('No sustained combat with sufficient attack evidence.')
    beatset={round(b*fps) for b in beats}
    best_plan=None;best_value=-np.inf
    # Try more than the first feasible encounter/terminal anchor, but bound
    # the search to protect low-RAM CPUs. Every plan keeps source order.
    attempts=0
    for arc in arcs[:4]:
        cancel()
        for anchor in arc.get('anchors',[arc['anchor']])[:4]:
            cancel()
            attempts+=1
            if attempts>12:break
            # Reserve ending's first cut for the hit. Same/neighboring final
            # combat or aftermath is only used if positively supported.
            notes=[]
            if tier!='strict':
                notes.append('Automatic anime combat recovery: weaker sword/technique/follow-through cues are eligible inside a connected encounter; strong attacks remain preferred.')
                if fight_speed<1:notes.append(f'Limited available footage: recovery fight cuts play at {fight_speed:.2f}x to keep the requested output duration.')
            opening=[];eg=[]
            combat_start=max(arc['start'],entry[-1][1] if f0 and entry else start)
            e=f0
            if e:
                # Optional intro timing may shift less than a beat so the
                # first combat cut lands on music. Total duration is unchanged.
                e=snap_phase_frame(e,max(1,round(.5*fps)),total-f2-round(.5*fps),fps,beats)
                er=entry or [(max(start,combat_start-32.),combat_start)]
                er=subtract(er,excluded)
                if er:
                    eg=adaptive_grid(0,e,fps,beats,'entry') if adaptive else beat_grid(0,e,fps,beats)
                    # For user-specified range, respect their selected entry.
                    # Automatic entry is optional; require a credible cue.
                    opening=select(t,oldsig[0],er,eg,fps,wide,title_ranges,1.,cancel,
                                   required=None if entry else oldflags[0],scene_cuts=scene_cuts)
                    if opening is not None and opening:
                        combat_start=max(combat_start,opening[-1][1])
                if not opening:
                    if entry:raise ValueError('Not enough unique footage in the specified entry range.')
                    notes.append('No convincing entrance; its duration was reassigned to combat.')
                    e=0
            if not ending:
                # Automatic mode is a fight edit, not a recap. Keep the
                # final blow in the LAST musical slot; all earlier slots
                # remain combat, including the nominal ending budget.
                whole=adaptive_grid(e,total,fps,beats,final_hold=True) if adaptive else beat_grid(e,total,fps,beats,max(1,int((total-e)/fps/10)))
                if len(whole)<2:continue
                fg,zg=whole[:-1],whole[-1:]
            else:
                # Respect manually marked ending footage; shift the output
                # phase boundary only slightly to land on a genuine beat.
                phase_end=snap_phase_frame(total-f2,e+round(.5*fps),total-round(.5*fps),fps,beats)
                fg=adaptive_grid(e,phase_end,fps,beats) if adaptive else beat_grid(e,phase_end,fps,beats,max(1,int((phase_end-e)/fps/10)))
                zg=adaptive_grid(phase_end,total,fps,beats,'ending') if adaptive else beat_grid(phase_end,total,fps,beats)
            # Final hit must be inside the chosen output cut, preferably centered.
            zspeed=.75 if getattr(a,'effects','clean')=='pro' and getattr(a,'auto_director',False) else 1.
            zlen=(zg[0][1]-zg[0][0])/fps*zspeed
            actual_region=next(((l,r) for l,r in arc.get('final_regions',regions) if l<=anchor<r),None)
            if actual_region is None:continue
            al,ar=actual_region
            zl=max(al,anchor-zlen*.45)
            zr=zl+zlen
            if zr>ar:zr=ar;zl=zr-zlen
            if zl<al or not zl<=anchor<zr:continue
            # Keep enough room for fight slots before final blow. Use explicit
            # fight ranges if given, otherwise the linked sustained encounter.
            combat=subtract([(max(l,combat_start),min(r,zl)) for l,r in arc.get('combat_regions',arc['fight']) if min(r,zl)>max(l,combat_start)],excluded)
            if not combat:continue
            # Rank by strong combat evidence (not visual context; no alternating
            # pose slots). Score scale offsets the source-cut penalty: a short
            # genuine hit is more important than a perfectly still shot.
            # Motion + contact contrast; high-confidence attack cue inside
            # the clip matters more than a pose or an isolated reaction.
            rank=3.1*pool_rank+1.15*original['priority']+.32*original['motion']-.90*original['pose_penalty']
            valid=pool_valid
            high=strong&(original['priority']>=.53)&(original['rank']>=.65)
            # Two source guide ranges must both be utilized when there is room.
            jobs=[(combat,fg)]
            if fight and fight2:
                ends=[r for l,r in fg[:-1]]
                if not ends:continue
                cut=min(ends,key=lambda v:abs(v-(e+(total-f2-e)/2)))
                jobs=[(subtract([(max(combat_start,l),min(r,zl)) for l,r in fight if min(r,zl)>max(combat_start,l)],excluded),[(l,r) for l,r in fg if r<=cut]),
                      (subtract([(max(combat_start,l),min(r,zl)) for l,r in fight2 if min(r,zl)>max(combat_start,l)],excluded),[(l,r) for l,r in fg if l>=cut])]
            picked=[]
            for rs,grid in jobs:
                hit=None
                if rs:
                    # Do not enforce a two-second source gap: it discarded
                    # adjacent punches and chained strikes in the same fight.
                    hit=select(t,rank,rs,grid,fps,wide,[],fight_speed,cancel,0.,required=valid,
                               highlights=high,scene_cuts=scene_cuts,centered=True,continuity=.004)
                if hit is None:break
                picked.extend(hit)
            if len(picked)!=len(fg):continue
            tail=[]
            # The remaining ending budget must be real action or credible
            # aftermath; never use generic reaction/dialogue to fill it.
            if len(zg)>1:
                lower=max(zr,arc['last_action']+1.0)
                end_regions=subtract([(max(l,lower),min(r,zr+max(55.,f2/fps*3))) for l,r in arc.get('final_regions',regions) if min(r,zr+max(55.,f2/fps*3))>max(l,lower)],excluded)
                if end_regions:
                    tail=select(t,2.4*ev['ending_rank'],end_regions,zg[1:],fps,wide,[],1.,cancel,
                                required=ev['ending'],scene_cuts=scene_cuts,centered=True)
                if tail is None or len(tail)!=len(zg)-1:
                    # If there is no credible aftermath, allocate that ending
                    # slot to combat BEFORE the final blow, keeping it last.
                    # Rebuild with all ending budget treated as fight except
                    # the very last slot, whose exact hit is preserved.
                    zlen=(zg[-1][1]-zg[-1][0])/fps*zspeed
                    zl=max(al,anchor-zlen*.60);zr=zl+zlen
                    if zr>ar:zr=ar;zl=zr-zlen
                    if zl<al or not zl<=anchor<zr:continue
                    if fight and fight2:continue
                    fg=adaptive_grid(e,zg[-1][0],fps,beats) if adaptive else beat_grid(e,zg[-1][0],fps,beats,max(1,int((zg[-1][0]-e)/fps/10)))
                    combat=subtract([(max(l,combat_start),min(r,zl)) for l,r in arc.get('combat_regions',arc['fight']) if min(r,zl)>max(l,combat_start)],excluded)
                    picked=select(t,rank,combat,fg,fps,wide,[],fight_speed,cancel,0.,required=valid,highlights=high,scene_cuts=scene_cuts,centered=True,continuity=.004)
                    if picked is None:continue
                    zg=[zg[-1]];tail=[]
                    notes.append('No reliable victory shot; remaining ending time reassigned to combat before final blow.')
            res=[]
            def append(grid,rows,phase,role):
                for (l,r),(sl,sr,score) in zip(grid,rows):
                    level='other'
                    ids=np.flatnonzero((t>=sl)&(t<sr))
                    if role=='attack':
                        elig=ids[valid[ids]]
                        if not len(elig):raise RuntimeError('Combat cut lost its required evidence.')
                        j=max(elig,key=lambda i:pool_rank[i]);sem=float(t[j])
                        level='strong' if strong[elig].any() else 'combat' if original['balanced'][elig].any() else 'context'
                        proof=level!='context'
                    elif role=='entry':
                        elig=ids[oldflags[0][ids]]
                        sem=float(t[max(elig,key=lambda i:oldsig[0][i])]) if len(elig) else (sl+sr)/2
                        proof=bool(len(elig))
                    else:
                        elig=ids[(valid|ev['ending'])[ids]]
                        j=max(elig,key=lambda i:ev['ending_rank'][i]+ev['rank'][i]) if len(elig) else None
                        sem=float(t[j]) if j is not None else (sl+sr)/2;proof=j is not None
                    res.append(dict(start=sl,end=sr,frames=r-l,phase=phase,role=role,evidence=proof,
                                    highlight=bool(len(ids) and high[ids].any()),guided=explicit,score=float(score),evidence_level=level,
                                    beat_cut=bool(l and l in beatset),important=r-l>2*fps,
                                    output_start=l,output_end=r,title_ready=False,semantic_anchor=sem))
            if opening:append(eg,opening,'entry','entry')
            append(fg,picked,'fight','attack')
            j=int(np.argmin(abs(t-anchor)))
            l,r=zg[0]
            res.append(dict(start=zl,end=zr,frames=r-l,phase='end',role='attack',evidence=True,highlight=True,
                            guided=explicit,score=float(ev['final_rank'][j]+2.),beat_cut=bool(l and l in beatset),evidence_level='strong' if strong[j] else 'combat',
                            important=True,output_start=l,output_end=r,title_ready=False,
                            semantic_anchor=float(anchor),final_blow=True))
            if tail:append(zg[1:],tail,'end','finish')
            if sum(b['frames'] for b in res)!=total:raise RuntimeError('Combat plan lost frame budget.')
            if any(x['start']<y['end']-1e-7 for y,x in zip(res,res[1:])):raise RuntimeError('Combat plan overlapped source cuts.')
            res[0]['encounter']={'start':arc['start'],'end':arc['end'],'action_start':arc['first_action'],
                                 'action_end':arc['last_action'],'final_hit_candidate':float(anchor)}
            if tier=='strict':
                notes.insert(0,f"Initial combat selection: {len(picked)} attack-evidence cuts; final hit candidate near {anchor:.2f}s.")
            else:
                n=sum(b.get('evidence_level')=='strong' and b['phase']=='fight' for b in res)
                notes.insert(0,f"Recovered {len(picked)} connected combat cuts ({n} strong attack cuts); final-action candidate near {anchor:.2f}s. Labels are approximate.")
            # Compare complete candidate edits: prioritize real combat
            # duration, high-impact action and the final hit. Penalize the
            # off-beat cuts that cannot be avoided (after the opening).
            action_rows=[b for b in res if b['role']=='attack']
            direct_frames=sum(b['frames'] for b in action_rows if b['evidence_level'] in ('strong','combat'))
            strong_frames=sum(b['frames'] for b in action_rows if b['evidence_level']=='strong')
            missed=sum(b['output_start']>3*fps and not b['beat_cut'] for b in res[1:]) if beatset else 0
            delta=sum(max(0.,b['start']-prev['end']) for prev,b in zip(res,res[1:]))
            value=(sum(b['score']*b['frames']/fps for b in action_rows)
                   +1.35*strong_frames/fps+.55*direct_frames/fps
                   +2.5*float(ev['final_rank'][j])-.004*delta-12*missed)
            if value>best_value:
                best_value=value;best_plan=(res,notes,titles,combat,rank,valid,high)
            # Strong complete plans need not rescan all minor alternative
            # encounters once their top/nearby anchors have been compared.
            if attempts>=12:break
        if attempts>=12:break
    if best_plan is not None:
        res,notes,titles,combat,rank,valid,high=best_plan
        if adaptive:
            res,rapid=refine_fight_pacing(res,combat,fight+fight2,t,original,rank,valid,high,
                                        wide,fps,beats,fight_speed,cancel,scene_cuts)
            notes.append(f"Adaptive AMV pacing: {rapid} evidence-supported rapid combat slots, {sum(b['phase']=='fight' for b in res)} total fight slots; final action held longer where feasible. Sparse footage keeps supported cuts instead of forced duplicates.")
        else:
            notes.append('Adaptive timing fallback: insufficient distinct footage for preferred durations; retained the supported beat-first plan.')
        for b in res:
            b.setdefault('pacing','hold' if b['phase']!='fight' else 'normal')
        if sum(b['frames'] for b in res)!=total or any(x['start']<y['end']-1e-7 for y,x in zip(res,res[1:])):
            raise RuntimeError('Adaptive pacing violated source order or output budget.')
        if not ending:notes.append('Automatic ending: final blow occupies the last music-cut slot; preceding time is spent on combat, not a victory/reaction filler.')
        return res,notes,titles
    raise CombatPlanUnavailable('Not enough non-overlapping combat-evidence cuts for this output.')
