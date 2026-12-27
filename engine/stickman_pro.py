"""Original lightweight procedural stick-figure animation.
Fixed-length two-bone limb IK; keyframed acting, combat choreography and camera.
No online service, model, texture pack or additional dependency.
"""
from __future__ import annotations
import math, random
from PIL import Image, ImageDraw, ImageOps

RESAMPLE=Image.Resampling if hasattr(Image,'Resampling') else Image
TAU=math.tau
def clamp(x,a=0.,b=1.):return max(a,min(b,x))
def ease(x):x=clamp(x);return x*x*(3-2*x)
def mix(a,b,t):return a+(b-a)*t
def blend(a,b,t):return tuple(round(mix(x,y,t)) for x,y in zip(a,b))
def lerp_pose(a,b,t):return tuple(mix(x,y,t) for x,y in zip(a,b))
def timeline(keys,t):
    if t<=keys[0][0]:return keys[0][1]
    for (a,x),(b,y) in zip(keys,keys[1:]):
        if t<=b:return lerp_pose(x,y,ease((t-a)/max(.00001,b-a)))
    return keys[-1][1]
def line(d,pts,col,w):
    w=max(1,round(w));pts=[(round(x),round(y)) for x,y in pts]
    d.line(pts,fill=col,width=w,joint='curve')
    r=w/2
    for x,y in pts:d.ellipse((x-r,y-r,x+r,y+r),fill=col)
def circle(d,x,y,r,fill,outline=None,width=1):
    d.ellipse((x-r,y-r,x+r,y+r),fill=fill,outline=outline,width=max(1,round(width)))
def ik(a,b,l1,l2,side=1):
    """Return elbow/knee and end, clamped to reachable fixed bone lengths."""
    dx,dy=b[0]-a[0],b[1]-a[1];dist=math.hypot(dx,dy)
    if dist<.0001:dx,dy,dist=0,1,1
    ux,uy=dx/dist,dy/dist
    r=clamp(dist,abs(l1-l2)+.001,l1+l2-.001)
    along=(l1*l1-l2*l2+r*r)/(2*r);height=math.sqrt(max(0,l1*l1-along*along))
    joint=(a[0]+ux*along-uy*height*side,a[1]+uy*along+ux*height*side)
    return joint,(a[0]+ux*r,a[1]+uy*r)

# Pose: hip height, torso lean, front hand x/y, rear hand x/y,
# front foot x/y, rear foot x/y, head tilt, airborne offset.
# Hand y is relative to hip, foot y relative to ground, so feet plant.
def pose(hip=75,lean=0,fh=(14,-9),rh=(-11,-9),ff=(15,0),rf=(-15,0),tilt=0,lift=0):
    return (hip,lean,*fh,*rh,*ff,*rf,tilt,lift)
IDLE=pose()
GUARD=pose(70,12,(36,-49),(8,-55),(30,0),(-32,0),-3)
WINDUP=pose(65,-10,(8,-47),(-37,-28),(32,0),(-35,0),-10)
PUNCH=pose(70,25,(87,-50),(13,-59),(35,0),(-42,0),8)
RECOIL=pose(67,-27,(-18,-21),(-32,-42),(36,0),(-46,0),-19)
DUCK=pose(45,20,(30,-49),(7,-46),(36,0),(-34,0),14)
KICK_PREP=pose(75,-15,(15,-42),(-38,-28),(30,-29),(-18,0),-8)
KICK=pose(80,-19,(0,-56),(-40,-20),(77,-75),(-12,0),-13)
CELEBRATE=pose(76,0,(35,-100),(-35,-100),(19,0),(-18,0),0)
LAND=pose(53,16,(35,-20),(-30,-18),(28,0),(-32,0),8)
JUMP=pose(72,5,(30,-92),(-25,-71),(28,-22),(-22,-36),0,45)
FALL=pose(28,-38,(-56,-19),(-40,-46),(48,0),(12,0),-40)
# Phases: entrance, tension, dash, first hit, counterattack/dodge, decisive kick, settle.
# The x values are stage coordinates in rig units about screen centre.
_FIGHT_HERO=[
(0,(-79,*GUARD)),(.09,(-75,*GUARD)),(.17,(-67,*WINDUP)),(.25,(-55,*PUNCH)),
(.32,(-49,*GUARD)),(.39,(-55,*DUCK)),(.49,(-49,*DUCK)),(.57,(-55,*KICK_PREP)),
(.68,(-44,*KICK)),(.76,(-40,*GUARD)),(.88,(-44,*GUARD)),(1,(-42,*IDLE))]
_FIGHT_OTHER=[
(0,(79,*GUARD)),(.09,(75,*GUARD)),(.17,(60,*GUARD)),(.25,(41,*GUARD)),(.29,(48,*RECOIL)),
(.32,(48,*WINDUP)),(.39,(28,*PUNCH)),(.49,(44,*GUARD)),(.57,(51,*GUARD)),
(.68,(41,*GUARD)),(.71,(54,*RECOIL)),(.76,(83,*FALL)),(.88,(83,*FALL)),(1,(85,*FALL))]

class ProStickman:
    def __init__(self,scene,w,h,cinematic=False,custom=None):
        self.scene=dict(scene);self.w=w;self.h=h;self.s=min(w,h);self.cine=cinematic;self.custom=custom
        self.ground=h*.76;self.actors=int(scene.get('actors',1))
        # Rigs are intentionally taller and more readable than the first renderer.
        self.u=min(h*.60/168,w/(255 if self.actors==2 else 168))
        self.bg=self.background()
    def background(self):
        w,h,s=self.w,self.h,self.s;loc=self.scene.get('location','park')
        if loc=='custom' and self.custom is not None:return ImageOps.fit(self.custom.convert('RGB'),(w,h),method=RESAMPLE.LANCZOS)
        rng=random.Random(1909+sum(map(ord,loc)))
        night=loc in ('night','space','cave')
        if self.cine:
            top=(13,22,37);mid=(41,65,79);bottom=(12,22,31);far=(36,54,67);near=(20,35,45);accent=(93,128,148)
            if loc=='desert':top=(37,28,42);mid=(125,72,63);bottom=(43,31,34);far=(100,61,59);near=(57,38,40);accent=(197,135,95)
            elif loc in ('room','school'):top=(26,27,42);mid=(76,83,99);far=(54,60,78);near=(35,41,59);accent=(114,138,168)
            elif night:top=(10,15,32);mid=(32,54,86);far=(26,39,65);near=(14,27,46);accent=(83,131,190)
        else:
            top=(248,247,243);mid=(229,237,238);bottom=(221,229,227);far=(208,221,221);near=(187,204,205);accent=(158,181,185)
            if loc in ('desert','beach'):top=(253,242,223);mid=(242,226,199);bottom=(229,213,187);far=(234,216,187);near=(217,194,158);accent=(183,150,110)
            if night:top=(221,230,244);mid=(202,216,235);bottom=(188,203,223);far=(184,199,222);near=(160,181,206);accent=(128,153,189)
        im=Image.new('RGB',(w,h));d=ImageDraw.Draw(im)
        for y in range(h):
            k=y/max(1,h-1)
            d.line((0,y,w,y),fill=blend(top,mid,k/.68) if k<.68 else blend(mid,bottom,(k-.68)/.32))
        # Strong but quiet geometry, deliberately leaving the action area open.
        horizon=h*.66
        if loc in ('forest','night','park','desert','beach','space'):
            if loc in ('night','space'):
                for _ in range(46):
                    x=rng.uniform(0,w);y=rng.uniform(0,h*.54);r=rng.uniform(.0006,.0024)*s
                    circle(d,x,y,r,blend(accent,(255,255,255),.35))
            cx,cy=w*.77,h*.2;r=s*.095
            circle(d,cx,cy,r*1.15,blend(mid,accent,.31));circle(d,cx,cy,r,(220,232,236) if self.cine else (252,251,240))
            for j in range(2):
                points=[(0,horizon+15)]
                for n in range(10):points.append((n*w/9,horizon-rng.uniform(.015,.13)*h+j*h*.06))
                points.extend([(w,horizon+h*.12),(0,horizon+h*.12)])
                d.polygon(points,fill=blend(far,near,j*.55))
            if loc in ('forest','night','park'):
                # Poster-like layers, larger tapered trees near edges only.
                for i in range(14):
                    x=(i/13)*w+rng.uniform(-.021,.021)*w;th=rng.uniform(.12,.28)*h
                    d.polygon([(x,horizon-th),(x-th*.28,horizon+4),(x+th*.26,horizon+4)],fill=far)
                for x,f in [(w*.03,.48),(w*.98,.40),(w*.12,.26),(w*.87,.31)]:
                    th=h*f;tw=th*.052
                    d.polygon([(x-tw,horizon),(x-tw*.42,horizon-th),(x+tw*.3,horizon-th),(x+tw,horizon)],fill=near)
                    for j in range(3):
                        y=horizon-th*(.83-j*.24);d.polygon([(x,y-th*.15),(x-th*.22,y+th*.20),(x+th*.22,y+th*.20)],fill=near)
            elif loc=='beach':
                d.rectangle((0,h*.59,w,h*.70),fill=far)
                for i in range(5):
                    y=h*(.60+i*.019);d.line((w*.04,y,w*.96,y),fill=blend(accent,mid,.44),width=max(1,round(s*.0016)))
        elif loc=='city':
            for i in range(14):
                x=i*w/13-w*.04;bw=w*rng.uniform(.055,.095);bh=h*rng.uniform(.15,.46)
                col=blend(far,near,rng.random()*.75)
                d.rectangle((x,horizon-bh,x+bw,horizon+5),fill=col)
                for yy in range(round(horizon-bh+s*.022),round(horizon-s*.02),max(4,round(s*.034))):
                    for xx in range(round(x+s*.01),round(x+bw-s*.01),max(4,round(s*.022))):
                        if rng.random()<.30:d.rectangle((xx,yy,xx+s*.005,yy+s*.009),fill=blend(accent,mid,.25))
        elif loc in ('room','school','cave'):
            d.rounded_rectangle((w*.10,h*.14,w*.90,h*.57),radius=s*.035,fill=far,outline=near,width=max(1,round(s*.004)))
            if loc=='school':
                for j in range(5):d.line((w*.22,h*(.24+j*.052),w*(.7-j%2*.08),h*(.24+j*.052)),fill=accent,width=max(1,round(s*.003)))
            elif loc=='room':
                d.line((w*.5,h*.14,w*.5,h*.57),fill=near,width=max(2,round(s*.006)))
                d.line((w*.1,h*.35,w*.9,h*.35),fill=near,width=max(2,round(s*.006)))
        else:
            circle(d,w*.5,h*.39,s*.24,blend(mid,accent,.18))
        # Ground + perspective strokes and atmospheric particles.
        d.rectangle((0,horizon,w,h),fill=bottom)
        d.line((0,horizon,w,horizon),fill=accent,width=max(1,round(s*.002)))
        for j in range(9):
            f=(j/8)**2;y=horizon+f*(h-horizon);d.line((0,y,w,y),fill=blend(bottom,accent,.17*(1-f)),width=max(1,round(s*.0017)))
        for i in range(9):
            d.line((w*.5+(i-4)*w*.042,horizon,w*.5+(i-4)*w*.28,h),fill=blend(bottom,accent,.12),width=max(1,round(s*.001)))
        if self.cine:
            for i in range(45):
                x=rng.uniform(0,w);y=rng.uniform(h*.16,h*.68);circle(d,x,y,max(.5,s*.001),blend(mid,accent,.45))
        return im
    def gait(self,t,run=False):
        p=(t*(2.35 if run else 1.45))%1
        def foot(q):
            q=q%1;stride=35 if run else 23
            if q<.59:return (mix(stride,-stride,q/.59),0)
            k=(q-.59)/.41;return (mix(-stride,stride,ease(k)),-math.sin(k*math.pi)*(24 if run else 12))
        f=foot(p);r=foot(p+.5);swing=math.sin(TAU*p)
        return pose(72-3*math.cos(TAU*p*2),16 if run else 6,
                    (12-24*swing,-17 if run else -7),(9+24*swing,-19 if run else -7),f,r,4 if run else 0)
    def acting(self,action,t,p):
        if action in ('walk','run','chase','meet'):return self.gait(t,action in ('run','chase'))
        if action=='jump':return timeline([(0,IDLE),(.17,LAND),(.46,JUMP),(.70,JUMP),(.88,LAND),(1,IDLE)],p)
        if action=='fall':return timeline([(0,IDLE),(.25,RECOIL),(.76,FALL),(1,FALL)],p)
        if action=='sit':return timeline([(0,IDLE),(.35,pose(38,-3,(29,-6),(-16,-8),(48,0),(30,0))),(1,pose(38,-3,(29,-6),(-16,-8),(48,0),(30,0)))],p)
        if action=='sleep':return timeline([(0,IDLE),(.3,pose(26,-32,(-36,-26),(-33,-26),(56,0),(41,0),-28)),(1,pose(26,-32,(-36,-26),(-33,-26),(56,0),(41,0),-28))],p)
        if action=='think':return timeline([(0,IDLE),(.2,pose(74,-5,(8,-67),(-19,-11),(16,0),(-20,0),-9)),(1,pose(74,-5,(8,-67),(-19,-11),(16,0),(-20,0),-9))],p)
        if action=='wave':return pose(75,3,(35+10*math.sin(t*TAU*2.3),-87),(-15,-10),(15,0),(-15,0))
        if action=='point':return timeline([(0,IDLE),(.20,pose(75,8,(72,-50),(-13,-10),(17,0),(-18,0),4)),(.82,pose(75,8,(72,-50),(-13,-10),(17,0),(-18,0),4)),(1,IDLE)],p)
        if action=='celebrate':return timeline([(0,GUARD),(.24,CELEBRATE),(.47,pose(76,0,(38,-100),(-36,-95),(16,-6),(-16,-6),0,12)),(.70,CELEBRATE),(1,CELEBRATE)],p)
        if action=='fight':return timeline([(0,GUARD),(.20,WINDUP),(.45,PUNCH),(.68,GUARD),(.88,KICK),(1,GUARD)],p)
        if action=='talk':
            # Gesture phrase with anticipation, hold and return. No random limbs.
            return timeline([(0,IDLE),(.18,pose(76,3,(33,-35),(-16,-9))),(.36,pose(75,8,(48,-55),(-25,-28))),(.58,pose(74,-4,(29,-25),(-35,-47))),(.83,pose(76,0,(25,-32),(-12,-10))),(1,IDLE)],p)
        return pose(75+math.sin(t*2.7)*.65,math.sin(t*1.4)*1.4)
    def actor(self,im,x,ground,rig,face,secondary,emotion,t,voice=0.):
        d=ImageDraw.Draw(im);u=self.u
        hipheight,lean,fx,fy,rx,ry,ffx,ffy,rfx,rfy,tilt,lift=rig
        for xx,yy in ((ffx,ffy),(rfx,rfy)):
            if abs(yy)<.1 and abs(xx)<77.6:
                hipheight=min(hipheight,math.sqrt(77.6**2-xx**2))
        hip=(0,0);chest=(lean,-43);neck=(lean*1.08,-48);head=(lean*1.1+math.sin(math.radians(tilt))*12,-68)
        main=(228,239,242) if self.cine and not secondary else (237,172,129) if self.cine else (28,37,45) if not secondary else (70,82,92)
        far=blend(main,(32,45,58) if self.cine else (130,147,153),.38)
        fill=(18,31,48) if self.cine and not secondary else (68,37,39) if self.cine else (248,248,242)
        accent=(100,207,231) if self.cine and not secondary else (247,176,103) if self.cine else (45,111,175) if not secondary else (182,100,68)
        shadow=(12,22,34) if self.cine else (174,189,191)
        by=ground-(hipheight+lift)*u
        def at(p):return (x+face*p[0]*u,by+p[1]*u)
        def leg(xx,yy,color):
            end=(xx,hipheight+yy);k,e=ik(hip,end,39,39,-1);line(d,[at(hip),at(k),at(e)],color,6.4*u)
            # Small shoe grounded at the foot endpoint.
            toe=(e[0]+10,e[1]-1);line(d,[at(e),at(toe)],color,5.9*u)
        def arm(xx,yy,color,bend):
            j,e=ik(chest,(xx,yy),31,30,bend);line(d,[at(chest),at(j),at(e)],color,5.5*u)
            ex,ey=at(e);circle(d,ex,ey,3.9*u,color);return e
        # Soft stylised shadow and consistent line weight.
        stretch=max(0,1-lift/90);rw=(23+abs(lean)*.2)*u*stretch
        d.ellipse((x-rw,ground-2*u,x+rw,ground+5*u),fill=shadow)
        leg(rfx,rfy,far)
        arm(rx,ry,far,-1)
        leg(ffx,ffy,main)
        line(d,[at(hip),at(chest),at(neck)],main,7.5*u)
        fist=arm(fx,fy,main,1)
        # Short accent scarf / collar gives the two actors a consistent identity.
        if self.cine:
            a=at(neck);trail=at((neck[0]-21-abs(lean)*.35,neck[1]+10+4*math.sin(t*7)))
            d.polygon([a,(a[0]-face*9*u,a[1]+4*u),trail,(trail[0]+face*9*u,trail[1]-5*u)],fill=accent)
        hx,hy=at(head);r=18*u
        circle(d,hx,hy,r,fill,main,4.4*u)
        # Brows, eye shape and expressive mouth. The eyes follow the stage direction.
        ex=hx+face*r*.11;ey=hy-r*.03
        blink=(t%3.2>3.06) and emotion not in ('scared','surprised')
        for side in (-1,1):
            xx=ex+side*r*.30
            if blink:
                line(d,[(xx-r*.09,ey),(xx+r*.09,ey)],main,1.7*u)
            else:
                er=r*(.122 if emotion in ('scared','surprised') else .087)
                d.ellipse((xx-er*.75,ey-er,xx+er*.75,ey+er),fill=main)
            # Different eyebrows instead of swapping the entire head art.
            by2=ey-r*.29;angle=(-.105*r*side if emotion=='angry' else .08*r*side if emotion in ('sad','scared') else 0)
            line(d,[(xx-r*.15,by2-angle),(xx+r*.15,by2+angle)],main,1.35*u)
        mx=ex;my=hy+r*.35
        if voice>.15 or emotion in ('scared','surprised'):
            d.ellipse((mx-r*.11,my-r*.055,mx+r*.11,my+r*(.10+.22*clamp(voice))),fill=main)
        elif emotion=='happy':
            d.arc((mx-r*.22,my-r*.16,mx+r*.22,my+r*.17),0,180,fill=main,width=max(1,round(1.8*u)))
        elif emotion in ('angry','sad'):
            d.arc((mx-r*.17,my-r*.05,mx+r*.17,my+r*.20),180,360,fill=main,width=max(1,round(1.6*u)))
        else:line(d,[(mx-r*.10,my),(mx+r*.1,my)],main,1.3*u)
        return at(fist),at((ffx,hipheight+ffy))
    def combat_fx(self,im,p,point,strength):
        if strength<=0:return
        d=ImageDraw.Draw(im);s=self.s;x,y=point
        c=(255,219,142) if self.cine else (39,113,158)
        radius=s*(.022+.046*strength)
        # Local contact starburst: no free-floating sparks between the figures.
        for i in range(12):
            a=(i+.3)*TAU/12
            r=radius*(.72+(.16 if i%2 else .48))
            line(d,[(x+math.cos(a)*r*.35,y+math.sin(a)*r*.35),(x+math.cos(a)*r,y+math.sin(a)*r)],c,max(1,s*.004*strength))
        rad=radius*.23
        circle(d,x,y,rad,(255,248,214) if self.cine else (245,247,241),c,max(1,s*.003))
    def frame(self,seconds,voice=0.):
        sc=self.scene;w,h,s,u=self.w,self.h,self.s,self.u;dur=max(.1,float(sc['duration']));p=clamp(seconds/dur)
        action=sc.get('action','idle');emotion=sc.get('emotion','neutral');im=self.bg.copy();x=w*.5;impact=0.;other_x=w*.72
        if action=='fight' and self.actors==2:
            a=timeline(_FIGHT_HERO,p);b=timeline(_FIGHT_OTHER,p)
            center=w*.5
            x=center+a[0]*u;other_x=center+b[0]*u
            # Strike and recoil are synchronized to the keyframes, not a disconnected loop.
            for at,k in [(.25,1),(.68,1)]:
                impact=max(impact,k*max(0,1-abs(p-at)/.032))
            f2,_=self.actor(im,other_x,self.ground,b[1:],-1,True,'scared' if p>.68 else 'angry',seconds)
            f1,k1=self.actor(im,x,self.ground,a[1:],1,False,'angry',seconds,voice)
            if impact:
                contact=(center+32*u,self.ground-75*u) if abs(p-.68)<.05 else (center+30*u,self.ground-120*u)
                self.combat_fx(im,p,contact,impact)
            # Short action streaks along the arm/leg near the strike, without flashing the whole frame.
            swing=max(0.,1-abs(p-.235)/.023,1-abs(p-.665)/.028,1-abs(p-.386)/.025)
            if swing:
                d=ImageDraw.Draw(im);target=k1 if abs(p-.665)<.04 else f2 if abs(p-.386)<.04 else f1
                col=(132,215,231) if self.cine else (115,151,170)
                direction=-1 if abs(p-.386)<.04 else 1
                for i in range(3):
                    xx,yy=target;off=(i-1)*u*5;length=u*(9+i*4)*swing
                    d.line((xx-direction*(length+8*u),yy+off,xx-direction*4*u,yy+off),fill=col,width=max(1,round(1.4*u)))
        else:
            # Linear movement through the stage; foot timing and body sway are separate.
            if action=='walk':x=w*(.22+.52*p)
            elif action in ('run','chase'):x=w*(.23+.52*p);other_x=x-69*u
            elif action=='meet':x=w*.5+mix(-70,-36,ease(p))*u;other_x=w*.5+mix(76,36,ease(p))*u
            elif self.actors==2:x=w*.5-49*u;other_x=w*.5+49*u
            if self.actors==2:
                act='run' if action in ('run','chase') else 'walk' if action=='meet' and p<.82 else 'idle'
                self.actor(im,other_x,self.ground,self.acting(act,seconds+.16,p),1 if action in ('run','chase') else -1,True,'angry' if action=='chase' else 'neutral',seconds+.16)
            act='idle' if action=='meet' and p>.82 else action
            self.actor(im,x,self.ground,self.acting(act,seconds,p),1,False,emotion,seconds,voice)
        camera=sc.get('camera','auto')
        if camera=='auto':camera={'fight':'shake','run':'follow','chase':'follow','walk':'pan','talk':'push','think':'push','meet':'pull'}.get(action,'wide')
        z=1.;cx=w*.5;cy=h*.50
        if camera=='push':z=1+.15*ease(p);cy=h*.48
        elif camera=='pull':z=1.13-.13*ease(p)
        elif camera=='follow':z=1.10;cx=w*.5+(x-w*.5)*.24
        elif camera=='pan':z=1.065;cx=w*(.48+.04*p)
        elif camera=='shake':z=1.045+.045*impact;cx+=impact*w*.012*math.sin(seconds*73);cy+=impact*h*.009*math.cos(seconds*63)
        if z>1.001:
            cw=w/z;ch=h/z;l=clamp(cx-cw/2,0,w-cw);t=clamp(cy-ch/2,0,h-ch)
            im=im.crop((round(l),round(t),round(l+cw),round(t+ch))).resize((w,h),RESAMPLE.BILINEAR)
        return im
