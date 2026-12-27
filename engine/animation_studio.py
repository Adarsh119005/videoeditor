"""Offline Animation Studio — original procedural 2D storyboards and video.
No API, downloads, model weights, or music generation. Native Pillow / FFmpeg.
Story planning is keyword-based; the storyboard is editable before render.
"""
from __future__ import annotations
import bisect, json, math, os, re, shutil, subprocess, tempfile, threading, wave, random
from pathlib import Path
from dataclasses import dataclass
from functools import lru_cache
from time import monotonic
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

RESAMPLE=Image.Resampling if hasattr(Image,'Resampling') else Image
ACTIONS={'open':'Open door / reach','pickup':'Pick up object','hold':'Hold / inspect','drop':'Drop object','look':'Look / react','surprise':'Startle / surprise','laugh':'Laugh','cry':'Cry','faint':'Faint / collapse','sneak':'Sneak','hide':'Hide / crouch','climb':'Climb stairs','read':'Read a book','phone':'Use phone','drink':'Drink','eat':'Eat','idle':'Stand / idle','walk':'Walk','run':'Run','jump':'Jump','fight':'Fight / punch','chase':'Chase','talk':'Talk / narrate','think':'Think','sit':'Sit','sleep':'Sleep','fall':'Fall / stumble','meet':'Meet / reveal','point':'Point / explain','wave':'Wave / greet','celebrate':'Celebrate'}
EMOTIONS={'embarrassed':'Embarrassed','dizzy':'Dizzy','laughing':'Laughing','bored':'Bored','neutral':'Neutral','happy':'Happy','sad':'Sad','angry':'Angry','scared':'Scared','surprised':'Surprised','thinking':'Thinking'}
LOCATIONS={'kitchen':'Kitchen','hallway':'Hallway / doorway','stairs':'Staircase','shop':'Shop / café','forest':'Forest','night':'Night forest','city':'City','room':'Room','school':'Classroom','space':'Space','beach':'Beach','desert':'Desert','cave':'Cave','park':'Park / grassland','stage':'Studio / explainer','custom':'Custom image'}
CAMERAS={'close':'Face close-up','medium':'Medium shot','reaction':'Reaction zoom','auto':'Auto','wide':'Wide / static','push':'Push in','pull':'Pull out','pan':'Pan','follow':'Follow character','shake':'Impact shake'}
CHARACTERS={'boy':'Boy','girl':'Girl','man':'Man','woman':'Woman','monster':'Monster','robot':'Robot','friend':'Friend','detective':'Detective'}
STYLES={'story_cartoon':'Story Cartoon • expressive','stickman':'Stickman • Clean','stickman_cinematic':'Stickman • Cinematic action','cartoon':'2D Cartoon','anime':'Anime-inspired 2D','whiteboard':'Whiteboard / explainer'}
RATIOS={'16:9':(16,9),'9:16':(9,16),'1:1':(1,1),'4:5':(4,5)}
MAX_SCENES=240; MAX_SECONDS=600
PROPS={'none':'None','phone':'Phone','book':'Book','cup':'Cup / mug','box':'Box','ball':'Ball','flashlight':'Flashlight','bag':'Bag','key':'Key','food':'Food','toy':'Toy / gadget','umbrella':'Umbrella'}
PROP_STATES={'none':'None / hidden','held':'In hand','ground':'On floor'}
LIGHTING={'day':'Day / bright','night':'Night / dim'}
_WORDS={
 'forest':('forest','jungle','woods','जंगल','वन','jungal','jangal'),
 'night':('night','midnight','dark forest','रात','अंधेरा','रात्रि','raat','andhera'),
 'city':('city','street','town','road','शहर','सड़क','गली','shehar','sadak'),
 'room':('house','room','home','bedroom','घर','कमरा','ghar','kamra'),
 'school':('school','classroom','teacher','class','स्कूल','विद्यालय','कक्षा','अध्यापक'),
 'space':('space','universe','planet','galaxy','star','moon','ब्रह्मांड','अंतरिक्ष','ग्रह','चाँद','brahmand','antariksh'),
 'beach':('beach','sea','ocean','shore','समुद्र','किनारे','samundar'),
 'desert':('desert','sand dunes','रेगिस्तान','registan'),
 'cave':('cave','गुफा','gufa'),
 'park':('park','field','garden','grass','मैदान','बगीचा','खेत','bagicha','maidan'),
 'fight':('fight','fights','fighting','fought','punch','punches','attack','attacks','hit','hits','battle','kick','kicks','लड़ाई','लड़ा','लड़ा','हमला','मारा','मारने','मुक्का','ladai','ladhai','hamla','mara','maara'),
 'chase':('chase','chases','chased','chasing','pursue','पीछा','picha','peecha'),
 'run':('run','runs','ran','running','escape','escapes','fled','भाग','दौड़','bhaag','bhag','daud','doud'),
 'walk':('walk','walks','walking','walked','going','went','travel','approach','approaches','enter','enters','entered','entry','प्रवेश','अंदर','जाता','जाती','चलता','चलती','jata','jaata','jati','chalta','चल','गुजर','जा रहा','जाने','चला','chal','gaya','ja raha'),
 'jump':('jump','jumps','jumping','leap','jumped','कूद','छलांग','kood','kud'),
 'fall':('fall','falls','falling','fell','trip','stumble','गिर','gir'),
 'sleep':('sleep','sleeps','sleeping','slept','bed','सो गया','सो रही','सोने','नींद','soya','neend'),
 'sit':('sit','sits','sat','sitting','बैठ','baith'),
 'talk':('talk','talks','talking','speak','speaks','said','says','tell','tells','ask','asks','reply','replies','बोला','बोली','कहा','पूछ','बात','bat','bola','kaha','poocha'),
 'think':('think','thinks','thinking','wonder','wonders','thought','remember','सोच','याद','विचार','soch','yaad'),
 'meet':('met','meet','meets','appears','appeared','arrives','arrived','encounter','encounters','rival','opponent','विरोधी','दुश्मन','dushman','सामने','मिला','मिली','आया','प्रकट','samne','mila','aaya'),
 'point':('explain','explains','show','shows','point','points','बताया','समझाया','दिखाया','samjhaya','bataya','dikhaya'),
 'wave':('wave','waves','hello','greet','greets','नमस्ते','हाथ हिलाया','namaste'),
 'celebrate':('celebrate','celebrates','win','wins','won','victory','जीत','खुशी','jeet','khushi'),
 'happy':('happy','smile','laugh','joy','खुश','हँस','हंस','मुस्कुर','khush','hansa'),
 'sad':('sad','cry','cried','alone','दुख','रोने','रोया','उदास','udaas','dukhi'),
 'angry':('angry','rage','furious','गुस्सा','क्रोध','gussa'),
 'scared':('scared','fear','afraid','terrified','डर','भय','darr','dar gaya'),
 'surprised':('surprised','suddenly','shocked','अचानक','हैरान','चौंक','achanak','hairan'),
 'thinking':('think','thought','wonder','सोच','soch'),
 'boy':('boy','लड़का','लड़के','लड़का','ladka','ladke'),
 'girl':('girl','लड़की','लड़की','ladki'),
 'man':('man','father','आदमी','पिता','aadmi'),
 'woman':('woman','mother','महिला','माँ','मां','mahila'),
 'monster':('monster','demon','beast','राक्षस','दानव','rakshas','danav'),
 'robot':('robot','रोबोट'),
 'friend':('friend','friends','दोस्त','मित्र','dost'),
 'detective':('detective','जासूस','jasus'),
}
_WORDS.update({
 'kitchen':('kitchen','रसोई','rasoi','kitchen'),
 'hallway':('hallway','corridor','doorway','door','दरवाजा','दरवाज़ा','गलियारा','darwaza','darwaja'),
 'stairs':('stairs','staircase','steps','सीढ़ी','सीढ़ियां','सीढ़ियों','sidhi','seedhi','seedi'),
 'shop':('shop','store','cafe','market','दुकान','बाजार','दुकान','dukan','bazaar'),
 'day':('daytime','morning','sunrise','सुबह','दिन में','subah'),
 'open':('opens','opened','opening','open','unlock','unlocks','खोल','खोला','खोली','khol','khola','kholta'),
 'pickup':('picks up','picked up','pick up','grabs','grabbed','grab','lifts','lifted','collects','उठा','उठाया','पकड़','पकड़ा','uthaya','uthata','pakad'),
 'hold':('holds','holding','held','inspects','examines','examined','checks','check','takes a look','देखता','देखने','जांच','देखा','pakde','dekhta'),
 'drop':('drops','dropped','drop','lets go','गिरा दिया','गिरा देता','गिरा देती','गिराता','छोड़ दिया','chhod diya','gira diya'),
 'look':('notices','notices','noticed','looks','looks around','looks at','spots','sees','saw','observes','देखता','देखी','नजर','नज़र','dekha','dekh','nazar'),
 'surprise':('startled','startles','surprised','surprises','shocked','jumps in surprise','gasps','gasp','चकित','चौंक','हैरान','घबरा','chaunk','chonk','hairan','ghabra'),
 'laugh':('laughs','laughed','laughing','giggles','giggle','हंस','हँस','हँसी','हंसी','hans','hasta','hansa'),
 'cry':('cries','crying','cried','रोता','रोती','रोया','आंसू','aansu','roya','rota'),
 'faint':('faints','fainted','faint','passes out','collapses','बेहोश','चक्कर खाकर','behosh','behos'),
 'sneak':('sneaks','sneak','sneaking','tiptoe','tiptoes','चुपके','दबे पांव','chupke'),
 'hide':('hides','hidden','hide','छिप','छुप','chhup','chup gaya'),
 'climb':('climbs','climbing','climbed','climb','चढ़','चढ़','chadh','chada'),
 'read':('reads','reading','read','पढ़','पढ़','padhta','padhi','padh'),
 'phone':('phone','mobile','smartphone','फोन','मोबाइल','fon'),
 'drink':('drinks','drinking','sips','sip','पिया','पीता','पीती','पीने','piya','peeta'),
 'eat':('eats','eating','ate','खाता','खाती','खाया','खाने','khata','khaya'),
 'embarrassed':('embarrassed','ashamed','awkward','शर्मिंदा','शर्म','sharminda','sharm'),
 'dizzy':('dizzy','dizziness','चक्कर','chakkar'),
 'laughing':('laughing','laughs','giggles','हँस','हंस','hans'),
 'bored':('bored','boring','ऊब','bore'),
 'book':('book','notebook','किताब','पुस्तक','kitab'),
 'cup':('cup','mug','tea','coffee','कप','चाय','कॉफी','chai'),
 'box':('box','package','parcel','डिब्बा','डब्बा','dibba','dabba'),
 'ball':('ball','गेंद','gend'),
 'flashlight':('flashlight','torch','टॉर्च','torch'),
 'bag':('bag','backpack','बैग','झोला','basta'),
 'key':('key','keys','चाबी','chabi'),
 'food':('food','sandwich','burger','bread','snack','खाना','रोटी','सैंडविच','khana','roti'),
 'toy':('toy','gadget','खिलौना','khilona'),
 'umbrella':('umbrella','छाता','chhata')
})
STORY_ACTIONS=('faint','drop','pickup','open','hide','climb','sneak','drink','eat','read','laugh','cry','surprise','fight','chase','run','jump','fall','sleep','sit','wave','celebrate','walk','meet','point','think','look','hold','talk')
BASE_ACTIONS=('fight','chase','run','jump','fall','sleep','sit','wave','celebrate','meet','walk','point','talk','think')

def _has(text,key):
    t=text.casefold()
    return any((re.search(r'(?<![a-z])'+re.escape(v)+r'(?![a-z])',t) if v.isascii() and v.isalpha() else v in t) for v in _WORDS.get(key,()))

def _numwords(t):return max(1,len(re.findall(r'\S+',t)))
def _split_story(text):
    text=text.strip()
    if not text:raise ValueError('Write or paste a story first.')
    # Preserve story order. Split clauses only when a new event is introduced,
    # rather than cutting every conjunction or damaging Hindi sentences.
    parts=re.split(r'[।！？!?\n]+|(?<=\w)\.(?=\s|$)|;|\s+(?=then\b|suddenly\b|afterwards\b|फिर\s|तभी\s|अचानक\s|इसके बाद\s|phir\s|achanak\s)',text,flags=re.I)
    result=[]
    for part in parts:
        part=part.strip(' ,.;।\t')
        if not part:continue
        sub=re.split(r'\s+(?:and then|but then|और फिर|और तभी)\s+',part,flags=re.I)
        for clause in sub:
            clause=clause.strip()
            if clause:result.append(clause)
    if not result:raise ValueError('No usable story sentences.')
    expanded=[]
    for part in result:
        words=part.split()
        if len(words)>34:
            for start in range(0,len(words),28):expanded.append(' '.join(words[start:start+28]))
        else:expanded.append(part)
    if len(expanded)>MAX_SCENES:raise ValueError(f'Maximum {MAX_SCENES} scenes per render. Divide a long story into parts.')
    return expanded

def _target_length(scenes,duration):
    duration=float(duration)
    if not math.isfinite(duration):raise ValueError('Choose a valid target length.')
    target=round(duration*100)
    n=len(scenes);minimum=70;maximum=2000
    if target<n*minimum or target>MAX_SECONDS*100:
        raise ValueError('Choose a target duration up to 10 minutes, allowing at least 0.7 s per scene.')
    if target>n*maximum:
        raise ValueError(f'{n} scene(s) are too few for {duration:g} seconds without stretching static poses. Add at least {math.ceil(target/maximum)} sentences/events; 4–8 seconds per event is recommended.')
    weights=np.asarray([max(.01,ss['duration']) for ss in scenes],dtype=float);remaining=target-minimum*n
    extra=np.zeros(n,dtype=np.float64);active=np.ones(n,dtype=bool)
    for _ in range(n+1):
        if remaining<=0 or not active.any():break
        allocation=remaining*weights[active]/weights[active].sum()
        indices=np.flatnonzero(active);cap=maximum-minimum
        excess=allocation>cap
        if not excess.any():
            extra[indices]=allocation;remaining=0;break
        for j in indices[excess]:extra[j]=cap;active[j]=False;remaining-=cap
    cents=np.floor(extra).astype(int)+minimum
    deficit=target-int(cents.sum())
    for j in np.argsort(-(extra-np.floor(extra))):
        if deficit<=0:break
        if cents[j]<maximum:cents[j]+=1;deficit-=1
    if deficit:raise ValueError('Could not distribute target length. Add more story events.')
    for ss,c in zip(scenes,cents):ss['duration']=int(c)/100
    return scenes

def create_storyboard(text,style='story_cartoon',default_location='auto',hero='auto',other='auto',duration=0):
    if style not in STYLES:raise ValueError('Unsupported animation style.')
    parts=_split_story(text);scenes=[];storymode=style=='story_cartoon'
    location='room' if storymode else 'stage' if style in ('whiteboard','stickman','stickman_cinematic') else 'park'
    actor=hero if hero in CHARACTERS else 'boy';second=other if other in CHARACTERS else 'friend'
    encountered=False;night=False;carry='none';floor_prop='none'
    for i,part in enumerate(parts):
        if _has(part,'night'):night=True
        if _has(part,'day'):night=False
        previous_location=location
        if default_location in LOCATIONS:location=default_location
        else:
            locs=('kitchen','stairs','hallway','shop','space','cave','beach','desert','school','room','city','forest','park') if storymode else ('space','cave','beach','desert','school','room','city','forest','park')
            found=next((k for k in locs if _has(part,k)),None)
            if found:location=found
            if night and location in ('forest','park','night'):location='night'
            elif not night and location=='night':location='forest'
        if previous_location!=location:floor_prop='none'
        if hero=='auto' and i==0:actor=next((k for k in ('girl','woman','boy','man','detective','robot','monster') if _has(part,k)),actor)
        mentioned=False
        for k in ('monster','robot','friend'):
            if _has(part,k) and k!=actor:
                if other=='auto':second=k
                encountered=True;mentioned=True;break
        if _has(part,'meet') and any(w in part.casefold() for w in ('opponent','rival','दोस्त','दुश्मन','friend','stranger')):encountered=True;mentioned=True
        action=next((k for k in (STORY_ACTIONS if storymode else BASE_ACTIONS) if _has(part,k)),None)
        obj=next((k for k in PROPS if k!='none' and _has(part,k)),None)
        if storymode:
            if action in ('look','hold','meet',None) and obj=='phone' and any(w in part.casefold() for w in ('calls','call','text','scroll','uses','using','फोन','फोन किया','call kiya','message')):action='phone'
            if action=='meet' and obj and not mentioned:action='look'
            if action=='hold' and obj is None and carry=='none':action='look'
        if not action:action='point' if style=='whiteboard' or location=='space' else 'talk'
        if action in ('fight','chase','meet'):encountered=True
        emotion=next((k for k in ('dizzy','embarrassed','scared','angry','sad','laughing','happy','surprised','bored','thinking') if _has(part,k)),None)
        if not emotion:emotion={'fight':'angry','chase':'scared','celebrate':'happy','meet':'surprised','think':'thinking','surprise':'surprised','laugh':'laughing','cry':'sad','faint':'dizzy','drop':'surprised','look':'thinking'}.get(action,'neutral')
        if storymode:camera={'fight':'shake','run':'follow','chase':'follow','walk':'pan','meet':'wide','look':'close','surprise':'reaction','laugh':'reaction','cry':'close','think':'medium','talk':'medium','read':'medium','phone':'medium','hold':'medium','pickup':'wide','climb':'follow','drop':'wide','faint':'wide'}.get(action,'wide')
        else:camera={'fight':'shake','run':'follow','chase':'follow','walk':'pan','meet':'pull','think':'push','talk':'push','point':'wide','celebrate':'pull'}.get(action,'wide')
        actors=2 if (action in ('fight','chase','meet') or encountered and (mentioned or bool(re.search(r'\b(they|both|together)\b|दोनों|साथ में',part,re.I)))) else 1
        if not storymode:actors=2 if (action in ('fight','chase','meet') or encountered and action in ('run','talk','walk','celebrate','fall')) else 1
        secs=round(max(2.2,min(12.,1.1+_numwords(part)/2.5)),2)
        if style in ('stickman','stickman_cinematic','story_cartoon'):
            if action=='celebrate' and not _has(part,'friend'):actors=1
            secs=max(secs,{'fight':4.8,'run':2.8,'chase':3.2,'meet':2.6,'celebrate':2.6,'pickup':3.0,'surprise':2.8,'drop':2.8,'faint':3.0,'open':2.8,'laugh':2.6}.get(action,2.2))
        prop='none';state='none'
        if storymode:
            if action in ('pickup','hold','read','drink','eat','phone'):
                prop=obj or (carry if carry!='none' else floor_prop if floor_prop!='none' else {'read':'book','phone':'phone','drink':'cup','eat':'food','pickup':'box','hold':'box'}[action])
                if action=='pickup':state='ground';floor_prop='none'
                else:state='held'
                carry=prop
            elif action=='drop':
                prop=obj or (carry if carry!='none' else 'box');state='held';carry='none';floor_prop=prop
            elif carry!='none':
                prop=obj or carry;state='held'
                if action=='faint':carry='none';floor_prop=prop
            elif obj or floor_prop!='none':
                prop=obj or floor_prop;state='ground';floor_prop=prop
            if action=='open' and obj=='box':
                prop='box';state='held';carry='box'
        scenes.append({'text':part,'location':location,'action':action,'emotion':emotion,'camera':camera,'hero':actor,'other':second,'actors':actors,'duration':secs,'prop':prop,'prop_state':state,'lighting':'night' if night else 'day'})
    if duration:return _target_length(scenes,duration)
    if sum(ss['duration'] for ss in scenes)>MAX_SECONDS:raise ValueError('Story exceeds 10 minutes at automatic timing. Select a target length or split it into parts.')
    return scenes

def canvas_size(ratio,resolution):
    if ratio not in RATIOS or int(resolution) not in (720,1080,2160):raise ValueError('Choose 720p, 1080p or 4K and a supported aspect ratio.')
    x,y=RATIOS[ratio];scale=int(resolution)/min(x,y)
    return (round(x*scale/2)*2,round(y*scale/2)*2)

def render_size(w,h,native=False):
    if native:return w,h
    scale=min(1.,1080/min(w,h))
    return (max(2,round(w*scale/2)*2),max(2,round(h*scale/2)*2))

def _hex(h):return tuple(bytes.fromhex(h.lstrip('#')))
def _mix(a,b,f):return tuple(round(x+(y-x)*f) for x,y in zip(a,b))
def _ease(x):x=max(0.,min(1.,x));return x*x*(3-2*x)
def _safe_float(value,lo,hi):
    v=float(value)
    if not math.isfinite(v) or not lo<=v<=hi:raise ValueError(f'Value must be between {lo} and {hi}.')
    return v
@lru_cache(maxsize=64)
def _font(size,hi=False,bold=True):
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    choices=([win/'NirmalaB.ttf',win/'Nirmala.ttf',win/'mangal.ttf',Path('/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf'),Path('/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf')] if hi else [win/'arialbd.ttf',win/'segoeuib.ttf',win/'arial.ttf',Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')])
    for path in choices:
        if path.is_file():
            try:return ImageFont.truetype(str(path),size)
            except OSError:pass
    try:return ImageFont.truetype('DejaVuSans.ttf',size)
    except OSError:return ImageFont.load_default()
def _rounded(draw,xy,r,fill,outline=None,width=1):
    x0,y0,x1,y1=xy
    if x1<x0 or y1<y0:return
    draw.rounded_rectangle((round(x0),round(y0),round(x1),round(y1)),radius=max(1,round(r)),fill=fill,outline=outline,width=max(1,int(width)))
def _circle(draw,c,r,fill,outline=None,width=1):
    x,y=c;draw.ellipse((x-r,y-r,x+r,y+r),fill=fill,outline=outline,width=max(1,int(width)))
def _line(draw,points,width,fill):
    draw.line(points,fill=fill,width=max(1,round(width)),joint='curve')
    for p in (points[0],points[-1]):_circle(draw,p,max(1,width/2),fill)
def _poly(draw,pts,fill,outline=None,width=1):
    draw.polygon(pts,fill=fill)
    if outline:draw.line(list(pts)+[pts[0]],fill=outline,width=max(1,round(width)),joint='curve')

def _load_sprite(file,maxsize=1500):
    if not file:return None
    p=Path(file)
    if not p.is_file():raise ValueError('Image file missing: '+p.name)
    with Image.open(p) as im:
        im=ImageOps.exif_transpose(im).convert('RGBA');im.thumbnail((maxsize,maxsize),RESAMPLE.LANCZOS)
        return im.copy()

class SceneRenderer:
    """A deterministic 2D illustration renderer; one frame at a time."""
    def __init__(self,scene,w,h,style='cartoon',background='',hero_image='',other_image='',captions=True,smooth=True):
        self.scene=dict(scene);self.w=int(w);self.h=int(h);self.style=style;self.captions=captions
        self.hero=_load_sprite(hero_image);self.other=_load_sprite(other_image)
        self.custom=_load_sprite(background)
        self.s=min(w,h);self.ground=h*.76 if captions else h*.86
        self.fig=min(h*.54,w*.72);self._caption_cache=None;self.pro=None
        if style=='story_cartoon' and self.hero is None and self.other is None:
            if __package__:
                from .story_cartoon import StoryCartoon
            else:
                from story_cartoon import StoryCartoon
            factor=min(1.5,1440/min(self.w,self.h)) if smooth else 1.0
            factor=max(1.,factor)
            self.pro=StoryCartoon(scene,round(self.w*factor),round(self.h*factor),self.custom)
            self.bg=self.pro.bg
        elif style in ('stickman','stickman_cinematic') and self.hero is None and self.other is None:
            if __package__:
                from .stickman_pro import ProStickman
            else:
                from stickman_pro import ProStickman
            self.pro=ProStickman(scene,self.w,self.h,style=='stickman_cinematic',self.custom)
            self.bg=self.pro.bg
        else:
            # Imported character art uses the original whole-image renderer.
            if style=='stickman_cinematic':self.style='stickman'
            if style=='story_cartoon':self.style='cartoon'
            self.bg=self._background()
    def _background(self):
        w,h=self.w,self.h;s=min(w,h);loc=self.scene.get('location','park')
        if self.custom is not None and loc=='custom':
            return ImageOps.fit(self.custom.convert('RGB'),(w,h),method=RESAMPLE.LANCZOS)
        if self.style=='whiteboard':
            im=Image.new('RGB',(w,h),(250,247,239));d=ImageDraw.Draw(im)
            for x in range(0,w,max(20,round(s*.065))):d.line((x,0,x,h),fill=(235,232,222),width=1)
            for y in range(0,h,max(20,round(s*.065))):d.line((0,y,w,y),fill=(235,232,222),width=1)
            d.line((w*.06,h*.78,w*.94,h*.78),fill=(171,179,174),width=max(2,round(s*.003)));return im
        palettes={
         'forest':('#24495D','#A7D0B0','#446A58','#244C43'),
         'night':('#10172F','#334D66','#1D3442','#131F32'),
         'city':('#24334E','#D3B1A1','#67778B','#2D3B51'),
         'room':('#F6DCC1','#C9987A','#A77A5D','#976C55'),
         'school':('#DADFE4','#F5DCC2','#9CAAB0','#B5A592'),
         'space':('#100F30','#253967','#191F44','#11182C'),
         'beach':('#4FA9C5','#F5D7B5','#4E9BA9','#E5B786'),
         'desert':('#D4836B','#F7DEB1','#BA8057','#C59B69'),
         'cave':('#141E31','#53616B','#394654','#222C3B'),
         'park':('#62A6C4','#E3E7B2','#6F9A70','#436C55'),
         'stage':('#263348','#667587','#45536B','#283444'),
         'custom':('#263348','#667587','#45536B','#283444')
        }
        top,bottom,far,ground=map(_hex,palettes.get(loc,palettes['park']))
        im=Image.new('RGB',(w,h));d=ImageDraw.Draw(im)
        for y in range(h):d.line((0,y,w,y),fill=_mix(top,bottom,y/max(1,h-1)))
        rng=random.Random(902+sum(ord(c) for c in loc));u=max(1,round(s*.003));horizon=h*.62
        if loc in ('forest','night','park','desert','beach'):
            sun=(w*.77,h*.18);_circle(d,sun,s*.07,(230,229,197) if loc=='night' else (255,229,171))
            for j in range(3):
                pts=[(-1,h*.76)]
                for n in range(11):pts.append((w*n/10,horizon+s*(.06*j+rng.uniform(-.15,.02))))
                pts.extend([(w,h*.82),(-1,h*.82)])
                _poly(d,pts,_mix(far,ground,j*.23))
            d.rectangle((0,h*.69,w,h),fill=ground)
            if loc in ('forest','night','park'):
                # Far conifers, irregular foreground trunks and canopies.
                for j in range(14):
                    x=(j/13)*w+rng.uniform(-s*.025,s*.025);base=h*.70;th=rng.uniform(.15,.30)*h
                    col=_mix(far,ground,.55)
                    _poly(d,[(x,base-th),(x-th*.31,base),(x+th*.31,base)],col)
                for j in range(6):
                    x=w*j/5+rng.uniform(-s*.03,s*.03)
                    if .22*w<x<.78*w and loc=='park':continue
                    rr=s*rng.uniform(.045,.075);th=h*rng.uniform(.26,.43);base=h*.72
                    _rounded(d,(x-rr*.2,base-th,x+rr*.2,base+h*.02),rr*.22,_mix(ground,(43,43,52),.35))
                    for k in range(3):_circle(d,(x+rr*(k-1)*.66,base-th+rr*.15*(k%2)),rr*(1+.07*k),_mix(far,ground,.60))
                for _ in range(24):
                    x=rng.random()*w;y=h*(.73+rng.random()*.27);hh=s*rng.uniform(.008,.025)
                    d.line((x,y,x-hh*.3,y-hh),fill=_mix(ground,far,.35),width=u)
                # A path draws the eye into the stage.
                _poly(d,[(w*.43,h*.69),(w*.57,h*.69),(w*.95,h),(w*.05,h)],_mix(ground,bottom,.30))
            elif loc=='beach':
                d.rectangle((0,h*.50,w,h*.70),fill=(65,152,173))
                for n in range(5):
                    y=h*(.54+n*.035);d.line((0,y,w,y),fill=(151,209,209),width=u)
                d.rectangle((0,h*.70,w,h),fill=(220,178,124))
            else:
                for k in range(6):_circle(d,(w*k/5,h*.80),s*.12,_mix(ground,far,.3))
        elif loc=='city':
            for j in range(12):
                bw=w/10;xx=j*w/11-w*.015;bh=h*rng.uniform(.15,.48);col=_mix(far,top,rng.random()*.55)
                d.rectangle((xx,h*.70-bh,xx+bw,h*.72),fill=col)
                for yy in range(round(h*.70-bh+s*.02),round(h*.66),max(9,round(s*.05))):
                    for xxx in range(round(xx+s*.012),round(xx+bw-s*.01),max(7,round(s*.035))):
                        if rng.random()>.45:d.rectangle((xxx,yy,xxx+s*.014,yy+s*.023),fill=(229,203,147))
            d.rectangle((0,h*.70,w,h),fill=ground)
            d.line((0,h*.88,w,h*.88),fill=(214,191,139),width=max(1,round(s*.005)))
        elif loc in ('room','school'):
            d.rectangle((0,h*.72,w,h),fill=ground)
            for j in range(6):d.line((w*.5+(j-2.5)*w*.12,h*.72,w*.5+(j-2.5)*w*.28,h),fill=_mix(ground,top,.2),width=u)
            if loc=='room':
                _rounded(d,(w*.10,h*.15,w*.41,h*.47),s*.018,(86,126,148),outline=(87,72,68),width=u*2)
                d.line((w*.255,h*.15,w*.255,h*.47),fill=(239,226,202),width=u*2);d.line((w*.10,h*.31,w*.41,h*.31),fill=(239,226,202),width=u*2)
                _rounded(d,(w*.63,h*.46,w*.91,h*.71),s*.03,(136,85,65));_rounded(d,(w*.62,h*.44,w*.92,h*.54),s*.02,(207,160,122))
            else:
                _rounded(d,(w*.12,h*.12,w*.88,h*.49),s*.02,(45,85,71),outline=(111,79,53),width=u*3)
                for j in range(4):d.line((w*.24,h*(.21+j*.05),w*(.62-.05*(j%2)),h*(.21+j*.05)),fill=(177,209,169),width=u)
        elif loc=='space':
            for _ in range(70):
                x=rng.random()*w;y=rng.random()*h*.73;rr=rng.uniform(.001,.004)*s;_circle(d,(x,y),rr,(180,194,222))
            _circle(d,(w*.72,h*.24),s*.15,(107,155,202));_circle(d,(w*.69,h*.22),s*.118,(80,125,179))
            _poly(d,[(0,h*.81),(w*.25,h*.66),(w*.48,h*.75),(w*.72,h*.68),(w,h*.80),(w,h),(0,h)],ground)
            _circle(d,(w*.19,h*.12),s*.035,(241,207,132))
        elif loc=='cave':
            _poly(d,[(0,0),(w,0),(w,h*.64),(w*.84,h*.42),(w*.69,h*.16),(w*.34,h*.14),(w*.10,h*.44),(0,h*.70)],(22,31,46))
            for j in range(7):
                x=w*j/6;_poly(d,[(x-s*.045,0),(x+s*.05,0),(x,h*rng.uniform(.06,.25))],far)
            d.rectangle((0,h*.75,w,h),fill=ground)
        else:
            _circle(d,(w*.5,h*.36),s*.25,_mix(top,bottom,.6))
            _rounded(d,(w*.08,h*.13,w*.92,h*.72),s*.03,_mix(top,bottom,.43))
            d.rectangle((0,h*.75,w,h),fill=ground)
        return im
    def _profile(self,kind,secondary):
        people={
         'boy':((242,184,133),(48,100,179),(44,37,49)),
         'girl':((238,178,130),(158,76,124),(60,37,45)),
         'man':((218,157,111),(51,116,125),(35,34,45)),
         'woman':((232,174,132),(190,99,74),(53,37,47)),
         'friend':((188,130,96),(77,145,103),(38,37,45)),
         'monster':((98,155,132),(78,81,113),(40,37,58)),
         'robot':((183,200,209),(114,151,175),(49,70,87)),
         'detective':((231,178,127),(135,101,66),(43,43,51))}
        return people.get(kind,people['friend' if secondary else 'boy'])
    def _actor(self,im,x,ground,p,seconds,action,emotion,kind,secondary=False,face=1,voice=0.):
        d=ImageDraw.Draw(im);s=self.fig/145*(.96 if secondary else 1.);skin,shirt,hair=self._profile(kind,secondary);dark=(35,36,49);pants=(48,58,78)
        if kind=='monster':s*=1.08;shirt=(94,75,126)
        t=seconds;phase=2*math.pi*t*(2.7 if action in ('run','chase') else 1.45)
        gait=action in ('walk','run','chase');stride=25 if action in ('run','chase') else 17
        bob=(abs(math.sin(phase))*4 if gait else math.sin(t*3)*.8)
        lift=0.;lean=0.;crouch=0.
        if action=='jump':lift=math.sin(math.pi*_ease(p))*38;crouch=4
        if action in ('run','chase'):lean=10
        elif action=='walk':lean=3
        elif action=='fight':lean=7+7*max(0,math.sin(t*6));crouch=4
        elif action in ('sit','sleep'):crouch=25
        elif action=='fall':crouch=18*_ease(p);lean=30*_ease(p)
        # Sprite is a whole image; rig limb animation only works on built-ins.
        sprite=self.other if secondary else self.hero
        if sprite:
            target=(max(1,round(self.fig*.9)),max(1,round(self.fig*1.03)))
            img=ImageOps.contain(sprite,target,RESAMPLE.BILINEAR)
            angle=-face*(lean*.45+math.sin(phase)*3 if gait else lean*.2)
            img=img.rotate(angle,resample=RESAMPLE.BICUBIC,expand=True)
            _circle(d,(x,ground+2),self.fig*.11,(36,44,49))
            im.paste(img,(round(x-img.width/2),round(ground-img.height-(lift+bob)*s)),img);return
        shadow_w=self.fig*(.19 if action not in ('jump',) else .14)
        d.ellipse((x-shadow_w,ground-s*2,x+shadow_w,ground+s*4),fill=(41,49,56) if self.style!='whiteboard' else (209,208,200))
        gy=ground-(lift+bob)*s
        hip=(0,-45+crouch);shoulder=(lean,-89+crouch)
        def pt(a):return (x+face*a[0]*s,gy+a[1]*s)
        if action in ('sit','sleep'):legs=[((-11,20),(-30,38)),((17,15),(23,39))]
        elif gait:
            a=math.sin(phase);b=-a
            legs=[((a*stride*.65,-23),(a*stride,0-max(0,-a)*12)),((b*stride*.65,-23),(b*stride,0-max(0,-b)*12))]
        elif action=='jump':legs=[((-18,-16),(-10,-3)),((19,-16),(30,-8))]
        else:legs=[((-13,-23+crouch*.2),(-15,0)),((13,-23+crouch*.2),(17,0))]
        if action in ('sit','sleep'):legs=[((-20,-16),(20,0)),((17,-15),(38,0))]
        stick=self.style in ('stickman','whiteboard')
        if stick:
            line=(36,43,54) if self.style=='whiteboard' or self.scene.get('location') not in ('night','space','cave') else (235,239,237)
            skin=(250,244,226) if self.style=='whiteboard' else (248,230,194)
            for knee,foot in legs:_line(d,[pt(hip),pt(knee),pt(foot)],max(2,3.4*s),line)
            _line(d,[pt(hip),pt(shoulder)],4.5*s,line)
        else:
            line=dark
            for knee,foot in legs:
                _line(d,[pt(hip),pt(knee),pt(foot)],14*s,dark);_line(d,[pt(hip),pt(knee),pt(foot)],10*s,pants)
                f=pt(foot);_rounded(d,(f[0]-8*s,f[1]-4*s,f[0]+12*s,f[1]+4*s),s*3,(36,37,49))
            sx,sy=shoulder;hx,hy=hip
            _poly(d,[pt((sx-16,sy)),pt((sx+16,sy)),pt((hx+12,hy+4)),pt((hx-12,hy+4))],shirt,dark,2.3*s)
            _line(d,[pt((sx-8,sy+6)),pt((hx-6,hy-4))],2*s,_mix(shirt,(255,255,255),.3))
        # Shoulder to elbow to hand. Opposite arm swing and anticipation pose.
        arm_swing=math.sin(phase)*20 if gait else 0.
        if action=='fight':
            punch=max(0.,math.sin(t*6.6));front=((lean+13+punch*11,-80+crouch),(lean+20+punch*25,-80+crouch+math.sin(t*6.6)*4))
            back=((lean-15,-73+crouch),(lean+2,-72+crouch))
            if secondary:front=((lean+10,-76+crouch),(lean+20,-62+crouch))
        elif action in ('point','wave'):
            front=((lean+16,-77+crouch),(lean+34,-89+crouch+(math.sin(t*8)*7 if action=='wave' else 0)))
            back=((lean-13,-69+crouch),(lean-7,-52+crouch))
        elif action in ('talk','meet','celebrate'):
            front=((lean+15,-72+crouch),(lean+26,-80+crouch+7*math.sin(t*4)))
            back=((lean-15,-70+crouch),(lean-23,-79+crouch if action=='celebrate' else -55+crouch))
        elif action=='think':
            front=((lean+14,-70+crouch),(lean+5,-101+crouch));back=((lean-15,-73+crouch),(lean-4,-55+crouch))
        elif action=='sleep':front=((lean+8,-74+crouch),(lean+17,-71+crouch));back=((lean-8,-73+crouch),(lean-14,-69+crouch))
        elif action=='jump':front=((lean+18,-101),(lean+28,-114));back=((lean-18,-101),(lean-28,-114))
        else:front=((lean+arm_swing*.55,-70+crouch),(lean+arm_swing,-51+crouch));back=((lean-arm_swing*.55,-70+crouch),(lean-arm_swing,-51+crouch))
        for arm in (back,front):
            points=[pt(shoulder),pt(arm[0]),pt(arm[1])]
            if stick:_line(d,points,3.6*s,line)
            else:
                _line(d,points,10*s,dark);_line(d,points,7*s,skin)
                _line(d,points[:2],9*s,shirt);_circle(d,points[-1],4.5*s,skin,dark,s)
        # Head is independently animated, with real eyes, eyebrows & mouths.
        hx,hy=pt((lean,-114+crouch));r=22*s if self.style!='anime' else 20*s
        if not stick:_line(d,[pt(shoulder),(hx,hy+r*.70)],8*s,skin)
        if kind=='monster' and not stick:
            for side in (-1,1):_poly(d,[(hx+side*r*.5,hy-r*.65),(hx+side*r*1.04,hy-r*1.5),(hx+side*r*.95,hy-r*.25)],(229,214,177),dark,1.4*s)
        _circle(d,(hx,hy),r,skin,line,max(1,round(s*(2.7 if stick else 1.7))))
        if not stick and kind not in ('robot','monster'):
            # Hair cap and a few pointed locks (original cartoon design).
            d.pieslice((hx-r,hy-r,hx+r,hy+r*.55),180,360,fill=hair)
            for side in (-1,0,1):
                _poly(d,[(hx+side*r*.48-r*.35,hy-r*.52),(hx+side*r*.48,hy+r*.02),(hx+side*r*.48+r*.27,hy-r*.55)],hair)
            if kind in ('girl','woman'):_circle(d,(hx-face*r*.93,hy-r*.18),r*.34,hair)
        if kind=='robot' and not stick:
            _rounded(d,(hx-r*.84,hy-r*.48,hx+r*.84,hy+r*.4),r*.22,(65,86,113))
        eye_y=hy+r*.06;eye_dx=r*.38;blink=(t%3.2>3.03) or action=='sleep'
        for k in (-1,1):
            ex=hx+k*eye_dx+face*r*.08
            if blink:_line(d,[(ex-r*.13,eye_y),(ex+r*.13,eye_y)],max(1,s*1.3),dark)
            else:
                ey=r*(.19 if emotion in ('scared','surprised') else .13);d.ellipse((ex-r*.14,eye_y-ey,ex+r*.14,eye_y+ey),fill=(255,253,243))
                _circle(d,(ex+face*r*.05,eye_y),r*.075,(37,35,48))
            brow_y=eye_y-r*.28
            tilt=(.09*r*k if emotion=='angry' else -.08*r*k if emotion in ('sad','scared') else 0)
            _line(d,[(ex-r*.16,brow_y-tilt),(ex+r*.16,brow_y+tilt)],max(1,1.3*s),dark)
        mx=hx+face*r*.08;my=hy+r*.44
        mouth=max(float(voice),.25*abs(math.sin(t*10)) if action=='talk' else 0.)
        if mouth>.12 and action!='sleep':
            d.ellipse((mx-r*.16,my-r*.09,mx+r*.16,my+r*(.06+.25*min(1,mouth))),fill=(61,33,49))
        elif emotion in ('scared','surprised'):_circle(d,(mx,my),r*.11,(61,33,49))
        elif emotion in ('happy','neutral'):
            d.arc((mx-r*.18,my-r*.14,mx+r*.18,my+r*.14),0,180,fill=dark,width=max(1,round(1.5*s)))
        else:d.arc((mx-r*.17,my,mx+r*.17,my+r*.19),180,360,fill=dark,width=max(1,round(1.5*s)))
    def _caption(self,im,p):
        text=str(self.scene.get('text','')).strip()
        if not self.captions or not text:return im
        w,h=self.w,self.h;s=self.s
        if self._caption_cache is None:
            font=_font(max(15,round(s*.036)),bool(re.search('[\u0900-\u097f]',text)))
            words=text.split();lines=[];line='';draw=ImageDraw.Draw(im);limit=w*.83
            for word in words:
                candidate=(line+' '+word).strip()
                if line and draw.textlength(candidate,font=font)>limit:lines.append(line);line=word
                else:line=candidate
            if line:lines.append(line)
            if len(lines)>3:lines=lines[:3];lines[-1]=lines[-1].rstrip()+'…'
            label='\n'.join(lines);bbox=draw.multiline_textbbox((0,0),label,font=font,spacing=round(s*.009),align='center')
            self._caption_cache=(font,label,bbox)
        font,label,bbox=self._caption_cache
        tw=bbox[2]-bbox[0];th=bbox[3]-bbox[1];pad=s*.018
        y=h*.93-th-(1-_ease(min(1,p*9)))*s*.028
        overlay=Image.new('RGBA',im.size);d=ImageDraw.Draw(overlay)
        _rounded(d,(w*.5-tw*.5-pad,y-pad,w*.5+tw*.5+pad,y+th+pad),s*.016,(18,24,35,218))
        d.multiline_text((w*.5-tw*.5-bbox[0],y-bbox[1]),label,font=font,fill=(250,247,238,255),spacing=round(s*.009),align='center')
        return Image.alpha_composite(im.convert('RGBA'),overlay).convert('RGB')
    def frame(self,seconds,voice=0.):
        sc=self.scene;dur=max(.1,float(sc['duration']));p=max(0.,min(1.,seconds/dur));w,h=self.w,self.h
        action=sc.get('action','idle');emotion=sc.get('emotion','neutral');actors=int(sc.get('actors',1))
        if self.pro is not None:
            frame=self.pro.frame(seconds,voice)
            if frame.size!=(self.w,self.h):frame=frame.resize((self.w,self.h),RESAMPLE.LANCZOS)
            return self._caption(frame,p)
        action={'open':'point','pickup':'sit','hold':'point','drop':'fall','look':'think','surprise':'jump','laugh':'celebrate','cry':'talk','faint':'fall','sneak':'walk','hide':'sit','climb':'walk','read':'think','phone':'talk','drink':'talk','eat':'talk'}.get(action,action)
        im=self.bg.copy()
        x=w*.48;other_x=w*.76;face=1
        if action=='walk':x=w*(.19+.56*_ease(p))
        elif action in ('run','chase'):x=w*(.18+.60*_ease(p));other_x=max(w*.08,x-w*.24)
        elif action=='meet':x=w*(.26+.16*_ease(p));other_x=w*(.84-.13*_ease(p))
        elif action=='fight':x=w*(.32+.055*math.sin(seconds*5));other_x=w*(.70+.03*math.sin(seconds*5))
        elif actors==2:x=w*.31;other_x=w*.72
        # Fit each actor into the available horizontal area on portrait video.
        if actors==2:
            prev=self.fig;self.fig=min(self.fig,w*.46)
            second_action='run' if action in ('run','chase') else 'fight' if action=='fight' else 'walk' if action=='meet' else 'idle'
            self._actor(im,other_x,self.ground,p,seconds+.13,second_action,'angry' if action in ('fight','chase') else 'neutral',sc.get('other','friend'),True,face=1 if action in ('run','chase') else -1,voice=0.)
            self._actor(im,x,self.ground,p,seconds,action,emotion,sc.get('hero','boy'),False,face=face,voice=voice)
            self.fig=prev
        else:self._actor(im,x,self.ground,p,seconds,action,emotion,sc.get('hero','boy'),False,face=face,voice=voice)
        if action=='fight' and math.sin(seconds*6.6)>.80:
            d=ImageDraw.Draw(im);cx=(x+other_x)/2;cy=self.ground-self.fig*.55;r=self.s*.038
            for k in range(8):
                a=k*math.pi/4;d.line((cx+math.cos(a)*r*.6,cy+math.sin(a)*r*.6,cx+math.cos(a)*r*1.4,cy+math.sin(a)*r*1.4),fill=(255,218,112),width=max(2,round(self.s*.004)))
        camera=sc.get('camera','auto')
        if camera=='auto':camera={'fight':'shake','walk':'pan','run':'follow','talk':'push','meet':'pull'}.get(action,'wide')
        z=1.;cx=w*.5;cy=h*.5
        if camera=='push':z=1+.11*_ease(p)
        elif camera=='pull':z=1.12-.12*_ease(p)
        elif camera=='pan':z=1.08;cx=w*(.47+.06*p)
        elif camera=='follow':z=1.10;cx=w*.5+(x-w*.5)*.22
        elif camera=='shake':z=1.055;cx+=w*.008*math.sin(seconds*20)*max(0,math.sin(seconds*6.6));cy+=h*.004*math.cos(seconds*18)
        if z>1.001:
            cw=w/z;ch=h/z;left=max(0,min(w-cw,cx-cw/2));top=max(0,min(h-ch,cy-ch/2))
            im=im.crop((round(left),round(top),round(left+cw),round(top+ch))).resize((w,h),RESAMPLE.BILINEAR)
        return self._caption(im,p)

class Cancelled(Exception):pass
class CancelToken:
    def __init__(self):self.event=threading.Event();self.lock=threading.Lock();self.child=None
    def check(self):
        if self.event.is_set():raise Cancelled('Animation cancelled.')
    def stop(self):
        self.event.set()
        with self.lock:
            if self.child and self.child.poll() is None:
                try:self.child.kill()
                except OSError:pass
    def attach(self,p):
        with self.lock:
            self.child=p
            if self.event.is_set():
                try:p.kill()
                except OSError:pass
    def detach(self,p):
        with self.lock:
            if self.child is p:self.child=None

FLAGS=getattr(subprocess,'CREATE_NO_WINDOW',0)
def _ff(ffmpeg):return [ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-y','-threads','2','-filter_threads','1','-filter_complex_threads','1']
def _exec(cmd,token,log,env=None):
    token.check()
    with open(log,'wb') as f:
        p=subprocess.Popen([str(x) for x in cmd],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=f,creationflags=FLAGS,env=env)
        token.attach(p)
        try:
            while p.poll() is None:token.check();token.event.wait(.08)
            token.check()
            if p.returncode:raise RuntimeError(Path(log).read_text(errors='replace')[-1700:] or 'Media command failed.')
        finally:
            if p.poll() is None:p.kill()
            try:p.wait(timeout=2)
            except subprocess.TimeoutExpired:pass
            token.detach(p)

def _audio_decode(ffmpeg,path,out,token,log):
    _exec(_ff(ffmpeg)+['-i',str(path),'-map','0:a:0','-vn','-ac','1','-ar','16000','-c:a','pcm_s16le',str(out)],token,log)
def _wav_samples(path):
    with wave.open(str(path),'rb') as f:
        if f.getsampwidth()!=2 or f.getnchannels()!=1 or f.getframerate()!=16000:raise ValueError('Unexpected narration audio format.')
        if f.getnframes()>16000*MAX_SECONDS:raise ValueError('Narration exceeds 10 minutes. Split it into multiple videos.')
        return np.frombuffer(f.readframes(f.getnframes()),dtype='<i2').astype(np.float32)/32768.
def _write_wav(path,samples):
    with wave.open(str(path),'wb') as f:
        f.setnchannels(1);f.setsampwidth(2);f.setframerate(16000);f.writeframes(np.clip(samples*32767,-32768,32767).astype('<i2').tobytes())

def _tts_local(text,out,language,token,log):
    """Installed OS voices only. No network or paid TTS service."""
    textfile=Path(out).with_suffix('.txt');textfile.write_text(text,encoding='utf-8')
    hi=language=='hi' or (language=='auto' and bool(re.search('[\u0900-\u097f]',text)))
    if os.name=='nt':
        exe=shutil.which('powershell.exe') or shutil.which('powershell')
        if not exe:raise RuntimeError('Windows PowerShell/System.Speech is unavailable. Choose imported narration.')
        env=os.environ.copy();env.update(ANIM_TTS_TEXT=str(textfile),ANIM_TTS_OUT=str(out),ANIM_TTS_LANG='hi' if hi else 'en')
        script="""$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; try { $lang=$env:ANIM_TTS_LANG; $voice=$s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq $lang } | Select-Object -First 1; if (-not $voice) { throw ('No enabled offline '+$lang+' voice. Install a Windows voice or import a narration file.') }; $s.SelectVoice($voice.VoiceInfo.Name); $s.SetOutputToWaveFile($env:ANIM_TTS_OUT); $s.Speak([IO.File]::ReadAllText($env:ANIM_TTS_TEXT,[Text.Encoding]::UTF8)) } finally { $s.Dispose() }"""
        _exec([exe,'-NoProfile','-NonInteractive','-Command',script],token,log,env=env)
    else:
        exe=shutil.which('espeak-ng') or shutil.which('espeak')
        if not exe:raise RuntimeError('No offline TTS voice engine installed. Use Import narration, or install espeak-ng.')
        _exec([exe,'-v','hi' if hi else 'en','-s','145','-f',str(textfile),'-w',str(out)],token,log)

def _frame_counts(seconds,fps):
    counts=[];prev=0;elapsed=0.
    for sec in seconds:
        elapsed+=float(sec);end=max(prev+1,round(elapsed*fps));counts.append(end-prev);prev=end
    return counts

def prepare_voice(scenes,settings,ffmpeg,folder,token,progress):
    mode=settings.get('voice_mode','none');fps=int(settings['fps']);folder=Path(folder);log=folder/'voice.log'
    wav=folder/'narration.wav';samples=None
    if mode=='import':
        src=Path(settings.get('voice_path',''))
        if not src.is_file():raise ValueError('Choose a narration audio file.')
        progress('Reading narration and finding speech pauses…',2)
        decoded=folder/'decoded.wav';_audio_decode(ffmpeg,src,decoded,token,log);samples=_wav_samples(decoded)
        if len(samples)<800:raise ValueError('Narration is too short.')
        # Distribute the imported recording by sentence weights and move
        # boundaries toward quieter gaps, without deleting any narration.
        duration=len(samples)/16000
        if settings.get('match_voice',True):
            if duration<len(scenes)*.35:raise ValueError('Narration is too short for this many scenes.')
            weight=np.asarray([_numwords(s['text']) for s in scenes],dtype=float);weight/=weight.sum()
            nominal=np.r_[0,np.cumsum(weight)*duration];bound=[0.]
            for i in range(1,len(scenes)):
                lo=bound[-1]+.35;hi=duration-.35*(len(scenes)-i);at=max(lo,min(hi,float(nominal[i])))
                a=max(lo,at-.38);b=min(hi,at+.38);choices=np.arange(a,b+.001,.04)
                def energy(t):
                    k=round(t*16000);win=samples[max(0,k-640):k+640]
                    return float(np.mean(win*win))+.001*abs(t-at) if len(win) else 0.
                bound.append(float(min(choices,key=energy)) if len(choices) else at)
            bound.append(duration)
            counts=_frame_counts(np.diff(bound),fps)
        else:counts=_frame_counts([s['duration'] for s in scenes],fps)
    elif mode=='tts':
        chunks=[];durations=[]
        for i,s in enumerate(scenes):
            token.check();progress(f'Generating offline narration {i+1}/{len(scenes)}…',1+round(5*i/max(1,len(scenes))))
            raw=folder/f'voice_{i:03d}_raw.wav';clean=folder/f'voice_{i:03d}.wav'
            _tts_local(s['text'],raw,settings.get('voice_language','auto'),token,log);_audio_decode(ffmpeg,raw,clean,token,log)
            part=_wav_samples(clean);part=np.r_[part,np.zeros(3200,dtype=np.float32)];chunks.append(part);durations.append(max(.5,len(part)/16000))
        counts=_frame_counts(durations,fps)
        pieces=[]
        for chunk,n in zip(chunks,counts):
            length=round(n*16000/fps);pieces.append(np.pad(chunk[:length],(0,max(0,length-len(chunk)))))
        samples=np.concatenate(pieces)
    else:counts=_frame_counts([s['duration'] for s in scenes],fps)
    frames=sum(counts)
    if frames>MAX_SECONDS*fps:raise ValueError('Animation exceeds 10 minutes. Split it into parts.')
    if samples is not None:
        n=round(frames*16000/fps);samples=np.pad(samples[:n],(0,max(0,n-len(samples))))
        _write_wav(wav,samples)
        # RMS envelope for approximate mouth opening, not phoneme recognition.
        envelope=np.zeros(frames,dtype=np.float32)
        for i in range(frames):
            a=round(i*16000/fps);b=round((i+1)*16000/fps);chunk=samples[a:b]
            if len(chunk):envelope[i]=np.sqrt(np.mean(chunk*chunk))
        normal=max(.025,float(np.percentile(envelope,90)));envelope=np.clip(envelope/normal,0.,1.)
        return counts,wav,envelope
    return counts,None,np.zeros(frames,dtype=np.float32)

def create_action_effects(scenes,counts,fps,folder,token):
    """Original synthesized Foley only: short swishes, taps and impact noises.
    No music, recordings, external samples or network access.
    """
    rate=16000;n=round(sum(counts)*rate/fps);track=np.zeros(n,dtype=np.float32)
    rng=np.random.default_rng(40381)
    def sound(kind,when,gain):
        duration={'step':.11,'click':.07,'thud':.19,'swish':.21,'pop':.15,'creak':.35}.get(kind,.12)
        count=max(2,round(duration*rate));t=np.arange(count,dtype=np.float32)/rate
        noise=rng.standard_normal(count).astype(np.float32)
        smooth=np.convolve(noise,np.ones(12,dtype=np.float32)/12,mode='same')
        if kind=='step':v=.62*smooth*np.exp(-t*43)+.15*np.sin(2*np.pi*85*t)*np.exp(-t*44)
        elif kind=='thud':v=.75*smooth*np.exp(-t*22)+.22*np.sin(2*np.pi*(78*t-90*t*t))*np.exp(-t*25)
        elif kind=='swish':v=(noise-smooth)*np.sin(np.pi*t/duration)**2*.16
        elif kind=='pop':v=.3*np.sin(2*np.pi*(400*t-900*t*t))*np.exp(-t*34)+.24*noise*np.exp(-t*70)
        elif kind=='creak':v=.22*smooth*np.sin(np.pi*t/duration)**2+.11*np.sin(2*np.pi*(116*t+140*t*t))*np.sin(np.pi*t/duration)**2
        else:v=.3*noise*np.exp(-t*85)+.16*np.sin(2*np.pi*820*t)*np.exp(-t*100)
        # prevent clicks at the edges of individual effect blocks
        v*=np.minimum(1,t/.006)*np.minimum(1,(duration-t)/.01)
        at=max(0,round(when*rate));available=min(len(v),len(track)-at)
        if available>0:track[at:at+available]+=gain*v[:available]
    cursor=0
    for scene,c in zip(scenes,counts):
        token.check();start=cursor/fps;d=c/fps;act=scene['action']
        if act in ('walk','run','chase','sneak','climb'):
            spacing=.28 if act in ('run','chase') else .44
            for k in np.arange(.16,d-.06,spacing):sound('step',start+float(k),.20 if act=='sneak' else .34)
        events={'pickup':[(.43,'click',.55)],'open':[(.24,'creak',.42)],'surprise':[(.17,'swish',.34),(.29,'pop',.68),(.55,'step',.4)],'drop':[(.29,'swish',.28),(.56,'thud',.75)],'jump':[(.25,'swish',.32),(.62,'step',.5)],'fight':[(.21,'swish',.38),(.25,'thud',.74),(.39,'swish',.47),(.68,'thud',.87)],'fall':[(.60,'thud',.66)],'faint':[(.72,'thud',.65)]}.get(act,[])
        for frac,kind,gain in events:sound(kind,start+max(0,min(d-.025,d*frac)),gain)
        cursor+=c
    if not np.any(track):return None
    path=Path(folder)/'action_effects.wav';_write_wav(path,np.clip(track,-.9,.9));return path

def _encode_scene(renderer,path,count,fps,ow,oh,ffmpeg,preset,amp,token,progress,log):
    w,h=renderer.w,renderer.h
    cmd=_ff(ffmpeg)+['-f','rawvideo','-pix_fmt','rgb24','-s',f'{w}x{h}','-r',str(fps),'-i','pipe:0','-an']
    if (w,h)!=(ow,oh):cmd+=['-vf',f'scale={ow}:{oh}:flags=lanczos']
    cmd+=['-frames:v',str(count),'-c:v','libx264','-preset',preset,'-crf','19','-pix_fmt','yuv420p','-threads','2','-r',str(fps),'-video_track_timescale','90000','-movflags','+faststart',str(path)]
    with open(log,'wb') as f:
        p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=f,creationflags=FLAGS);token.attach(p)
        try:
            for n in range(count):
                token.check()
                frame=renderer.frame(n/fps,float(amp[n]))
                p.stdin.write(frame.tobytes())
                if n%max(1,fps//4)==0 or n==count-1:progress(n+1)
            p.stdin.close()
            while p.poll() is None:token.check();token.event.wait(.07)
            token.check()
            if p.returncode:raise RuntimeError(Path(log).read_text(errors='replace')[-1600:] or 'Video encoding failed.')
        except BrokenPipeError:
            token.check();raise RuntimeError('FFmpeg encoder stopped: '+Path(log).read_text(errors='replace')[-1200:])
        finally:
            if p.poll() is None:p.kill()
            try:p.wait(timeout=2)
            except subprocess.TimeoutExpired:pass
            try:p.stdin.close()
            except OSError:pass
            token.detach(p)

def validate_settings(scenes,settings):
    if not scenes or len(scenes)>MAX_SCENES:raise ValueError(f'Create 1–{MAX_SCENES} scenes first.')
    if settings.get('style') not in STYLES:raise ValueError('Choose a valid animation style.')
    if int(settings.get('fps',0)) not in (15,24,30,60):raise ValueError('Choose 15/24/30/60 FPS.')
    canvas_size(settings['ratio'],settings['resolution'])
    total=0.
    for s in scenes:
        if not str(s.get('text','')).strip():raise ValueError('Every scene must have story text.')
        total+=_safe_float(s['duration'],.35,120)
        for key,options in [('location',LOCATIONS),('action',ACTIONS),('emotion',EMOTIONS),('camera',CAMERAS),('hero',CHARACTERS),('other',CHARACTERS)]:
            if s.get(key) not in options:raise ValueError('Invalid scene '+key+'.')
        if int(s.get('actors',1)) not in (1,2):raise ValueError('Choose one or two characters.')
        if s.get('prop','none') not in PROPS or s.get('prop_state','none') not in PROP_STATES or s.get('lighting','day') not in LIGHTING:raise ValueError('Invalid scene prop or lighting.')
    if total>MAX_SECONDS+.001:raise ValueError('Maximum total duration is 10 minutes.')
    if any(s['location']=='custom' for s in scenes) and not settings.get('background'):raise ValueError('Choose a custom background image.')
    for k in ('background','hero_image','other_image'):
        if settings.get(k):_load_sprite(settings[k],100)
    if settings.get('voice_mode','none') not in ('none','import','tts'):raise ValueError('Invalid voice mode.')

def render_animation(scenes,settings,folder,progress=lambda *_:None,token=None):
    token=token or CancelToken();folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    validate_settings(scenes,settings);ffmpeg=shutil.which(settings.get('ffmpeg','ffmpeg'))
    if not ffmpeg:
        try:
            import imageio_ffmpeg
            ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError,RuntimeError,OSError):ffmpeg=None
    if not ffmpeg:raise RuntimeError('FFmpeg not found. Use the FFmpeg installation already used by your video editor.')
    fps=int(settings['fps']);ow,oh=canvas_size(settings['ratio'],settings['resolution']);w,h=render_size(ow,oh,settings.get('native',False))
    counts,voice,envelope=prepare_voice(scenes,settings,ffmpeg,folder,token,progress)
    total=sum(counts);cursor=0;clips=[];timed=[]
    effects=create_action_effects(scenes,counts,fps,folder,token) if settings.get('sound_effects',False) else None
    preset=settings.get('preset','veryfast')
    if preset not in ('ultrafast','veryfast','fast'):preset='veryfast'
    for i,(scene,n) in enumerate(zip(scenes,counts)):
        token.check();sc=dict(scene);sc['duration']=n/fps
        progress(f'Rendering scene {i+1}/{len(scenes)}: {ACTIONS[sc["action"]]}…',7+round(86*cursor/total))
        renderer=SceneRenderer(sc,w,h,style=settings['style'],background=settings.get('background',''),hero_image=settings.get('hero_image',''),other_image=settings.get('other_image',''),captions=settings.get('captions',True),smooth=settings.get('smooth',True))
        dest=folder/f'scene_{i+1:03d}.mp4'
        _encode_scene(renderer,dest,n,fps,ow,oh,ffmpeg,preset,envelope[cursor:cursor+n],token,
                      lambda f:progress(f'Scene {i+1}/{len(scenes)} • frame {f}/{n}',7+round(86*(cursor+f)/total)),folder/'encode.log')
        timed.append({**sc,'frames':n,'start_frame':cursor,'end_frame':cursor+n});clips.append(str(dest.resolve()));cursor+=n
    token.check();progress('Joining the animation and audio…',94)
    listing=folder/'scenes.txt';listing.write_text(''.join(f"file '{Path(x).name}'\n" for x in clips),encoding='utf-8')
    final=folder/'animation.mp4';cmd=_ff(ffmpeg)+['-f','concat','-safe','0','-i',str(listing)]
    audio=voice or effects
    if voice and effects:
        mixed=folder/'mixed.wav';v=_wav_samples(voice);fx=_wav_samples(effects)
        _write_wav(mixed,np.clip(v*.92+fx*.7,-.97,.97));audio=mixed
    if audio:cmd+=['-i',str(audio),'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','160k','-t',f'{total/fps:.9f}']
    else:cmd+=['-map','0:v:0','-c:v','copy','-an']
    _exec(cmd+['-movflags','+faststart',str(final)],token,folder/'join.log')
    token.check();progress('Animation ready',100)
    return {'video':str(final.resolve()),'clips':clips,'narration':str(voice.resolve()) if voice else '', 'sound_effects':str(effects.resolve()) if effects else '', 'scenes':timed,'width':ow,'height':oh,'render_width':w,'render_height':h,'fps':fps,'ratio':settings['ratio'],'duration':total/fps,'style':settings['style']}

def save_video(result,destination):
    src=Path(result['video']);dest=Path(destination).expanduser().resolve()
    if dest.suffix.lower()!='.mp4':raise ValueError('Choose an MP4 file.')
    if not src.is_file():raise FileNotFoundError('Rendered animation is no longer available.')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent,prefix='.animation_',suffix='.mp4',delete=False) as f:tmp=Path(f.name)
    try:shutil.copy2(src,tmp);os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    return str(dest)

def commit_animation_project(manager,result,name):
    """Create a normal editor project with scene clips and independent audio."""
    from core.editing import append_clip
    from core.media import add_audio
    from core.tracks import ensure_tracks
    project=manager.create_project(name.strip() or 'AI Animation');folder=Path(manager.project_path(project['id']))
    try:
        dest=folder/'animation_assets';dest.mkdir(parents=True,exist_ok=True)
        project['media']=[];project['clips']=[];project['tracks']=[];ensure_tracks(project)
        project['resolution']=[result['width'],result['height']];project['aspect_ratio']=result['ratio'];project['fps']=result['fps'];project['duration']=result['duration'];project['playhead']=0
        project.setdefault('settings',{})['ratio']=result['ratio']
        fps=result['fps']
        for i,(src,sc) in enumerate(zip(result['clips'],result['scenes'])):
            target=dest/f'scene_{i+1:03d}.mp4';shutil.copy2(src,target)
            duration=round(sc['end_frame']*1000/fps)-round(sc['start_frame']*1000/fps)
            media={'path':str(target.resolve()),'name':f'Scene {i+1:02d} – {ACTIONS[sc["action"]]}','duration':duration,'type':'video','media_type':'video'}
            project['media'].append(media);append_clip(project,media)
        if result.get('narration'):
            target=dest/'narration.wav';shutil.copy2(result['narration'],target)
            audio={'path':str(target.resolve()),'name':'Narration','duration':round(result['duration']*1000),'type':'audio','media_type':'audio'}
            project['media'].append(audio);add_audio(project,audio,0)
        if result.get('sound_effects'):
            target=dest/'action_effects.wav';shutil.copy2(result['sound_effects'],target)
            audio={'path':str(target.resolve()),'name':'Action sound effects','duration':round(result['duration']*1000),'type':'audio','media_type':'audio'}
            project['media'].append(audio);add_audio(project,audio,0)
        project['animation_studio']={'style':result['style'],'scenes':result['scenes'],'source':'offline rig-based animation'}
        (dest/'storyboard.json').write_text(json.dumps(project['animation_studio'],ensure_ascii=False,indent=2),encoding='utf-8')
        manager.save_project(project);return project
    except Exception:
        shutil.rmtree(folder,ignore_errors=True);raise
