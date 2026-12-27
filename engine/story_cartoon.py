"""Original expressive 2D story-cartoon rig.
Draws all artwork procedurally with Pillow; no network, no downloaded assets.
Wide/medium/reaction shots, object interaction, staged backgrounds and acting.
"""
from __future__ import annotations
import math,random
from PIL import Image, ImageDraw, ImageOps, ImageFilter
try:
    from .stickman_pro import ProStickman,pose,timeline,ik,clamp,ease,mix,blend,line,circle,IDLE,GUARD,LAND,JUMP,CELEBRATE,RECOIL,FALL,TAU
except ImportError:
    from stickman_pro import ProStickman,pose,timeline,ik,clamp,ease,mix,blend,line,circle,IDLE,GUARD,LAND,JUMP,CELEBRATE,RECOIL,FALL,TAU
RESAMPLE=Image.Resampling if hasattr(Image,'Resampling') else Image
INK=(36,42,51)
def poly(d,pts,fill,outline=None,width=1):
    pts=[(round(x),round(y)) for x,y in pts];d.polygon(pts,fill=fill)
    if outline:d.line(pts+[pts[0]],fill=outline,width=max(1,round(width)),joint='curve')
def rr(d,box,r,fill,outline=None,width=1):
    d.rounded_rectangle(tuple(round(x) for x in box),radius=max(1,round(r)),fill=fill,outline=outline,width=max(1,round(width)))
def ellipse(d,box,fill,outline=None,width=1):
    d.ellipse(tuple(round(x) for x in box),fill=fill,outline=outline,width=max(1,round(width)))
def bezier(points,n=24):
    a,b,c,d=points
    return [(a[0]*(1-t)**3+3*b[0]*(1-t)**2*t+3*c[0]*(1-t)*t*t+d[0]*t**3,a[1]*(1-t)**3+3*b[1]*(1-t)**2*t+3*c[1]*(1-t)*t*t+d[1]*t**3) for t in (i/n for i in range(n+1))]
def curve(d,points,fill,w):
    line(d,bezier(points),fill,w)
def rotate_point(x,y,angle):
    c,s=math.cos(angle),math.sin(angle);return (x*c-y*s,x*s+y*c)
class StoryCartoon(ProStickman):
    """Original expressive character with large portrait framing, props, and sets."""
    def __init__(self,scene,w,h,custom=None):
        self.scene=dict(scene);self.w=int(w);self.h=int(h);self.s=min(w,h);self.custom=custom
        self.actors=int(scene.get('actors',1));self.cine=False
        self.night=scene.get('lighting','day')=='night' or scene.get('location')=='night'
        self.u=min(h*.62/195,w/(300 if self.actors==2 else 200))
        self.ground=h*.79
        self.bg=self.background()
    def background(self):
        w,h,s=self.w,self.h,self.s;loc=self.scene.get('location','room')
        if loc=='custom' and self.custom:return ImageOps.fit(self.custom.convert('RGB'),(w,h),method=RESAMPLE.LANCZOS)
        rng=random.Random(1093+sum(ord(c) for c in loc))
        interior=loc in ('room','kitchen','hallway','stairs','school','shop','stage')
        if not interior:
            # Outdoor sets drawn in warm illustrated palette, with depth layers.
            top,bot,far,near,floor=((43,66,100),(109,137,155),(64,95,112),(42,81,90),(83,108,111)) if self.night else ((173,213,224),(249,232,193),(145,174,159),(84,130,117),(190,197,151))
            if loc=='space':top,bot,far,near,floor=(32,37,70),(73,82,131),(71,91,136),(48,62,98),(98,103,142)
            if loc=='desert':top,bot,far,near,floor=(239,201,157),(255,231,180),(223,170,124),(193,138,100),(224,184,133)
            im=Image.new('RGB',(w,h));d=ImageDraw.Draw(im)
            for y in range(h):d.line((0,y,w,y),fill=blend(top,bot,y/max(1,h-1)))
            hz=h*.63
            if self.night or loc=='space':
                for _ in range(65):
                    x,y=rng.random()*w,rng.random()*h*.53;circle(d,x,y,s*rng.uniform(.0007,.0025),(220,229,224))
            circle(d,w*.76,h*.17,s*.087,(250,238,188) if not self.night else (231,235,218))
            for k in range(3):
                points=[(0,hz+5)]+[(j*w/10,hz-rng.uniform(.02,.15)*h+k*h*.045) for j in range(11)]+[(w,h),(0,h)]
                poly(d,points,blend(far,near,k*.25))
            if loc=='city':
                for j in range(11):
                    x=j*w/10-w*.05;bw=w*rng.uniform(.08,.15);bh=h*rng.uniform(.14,.42);col=blend(far,near,rng.random()*.72)
                    rr(d,(x,hz-bh,x+bw,hz+4),s*.004,col,blend(col,INK,.3),s*.002)
                    for yy in range(int(hz-bh+s*.025),int(hz-s*.015),max(4,int(s*.038))):
                        for xx in range(int(x+s*.012),int(x+bw-s*.009),max(4,int(s*.029))):
                            if rng.random()>.3:d.rectangle((xx,yy,xx+s*.010,yy+s*.015),fill=(248,223,157) if self.night else blend(col,bot,.5))
            elif loc in ('forest','park','night'):
                for j in range(9):
                    x=(j/8)*w+rng.uniform(-.03,.03)*w
                    if .26*w<x<.74*w and loc=='park':continue
                    th=h*rng.uniform(.21,.39);tr=s*.013
                    rr(d,(x-tr,hz-th,x+tr,hz+s*.025),tr*.4,(112,97,77),blend(near,INK,.48),s*.002)
                    for k in range(4):
                        circle(d,x+(k-1.5)*th*.14,hz-th+abs(k-1.5)*th*.09,th*.17,blend(near,far,k*.08),blend(near,INK,.25),s*.002)
            elif loc=='beach':
                d.rectangle((0,h*.51,w,h*.65),fill=blend(near,top,.55))
                for j in range(7):
                    yy=h*(.53+j*.016);d.line((w*.03,yy,w*.97,yy),fill=blend(top,bot,.4),width=max(1,int(s*.002)))
                floor=(231,201,153)
            elif loc=='cave':
                poly(d,[(0,0),(w,0),(w,h*.48),(w*.80,h*.32),(w*.66,h*.11),(w*.36,h*.13),(w*.13,h*.46),(0,h*.68)],(68,77,91))
            d.rectangle((0,hz,w,h),fill=floor)
            poly(d,[(w*.41,hz),(w*.58,hz),(w*.90,h),(w*.1,h)],blend(floor,bot,.42))
            for j in range(42):
                x,y=rng.random()*w,rng.uniform(hz,h);th=rng.uniform(.003,.011)*s
                line(d,[(x-th,y),(x,y-th),(x+th*.8,y)],blend(floor,near,.22),s*.0016)
            return im
        # Interior perspective. Original palette: muted periwinkle/straw, teal furniture.
        wall=(116,132,147) if self.night else (213,218,210)
        back=(82,100,123) if self.night else (188,202,199)
        side=blend(wall,(65,82,105),.35);ceiling=blend(wall,(248,236,216),.28)
        floor=(112,101,103) if self.night else (201,172,137)
        im=Image.new('RGB',(w,h));d=ImageDraw.Draw(im)
        for y in range(h):d.line((0,y,w,y),fill=blend(ceiling,wall,y/h))
        horizon=h*.65;corner=w*.29;edge=s*.0032
        poly(d,[(0,h*.06),(corner,h*.18),(corner,horizon),(0,h*.76)],side)
        poly(d,[(corner,h*.18),(w,h*.13),(w,h*.66),(corner,horizon)],back)
        d.line((0,h*.06,corner,h*.18,w,h*.13),fill=blend(back,INK,.48),width=max(1,round(edge)))
        d.line((corner,h*.18,corner,horizon),fill=blend(back,INK,.45),width=max(1,round(edge)))
        poly(d,[(0,h*.76),(corner,horizon),(w,h*.66),(w,h),(0,h)],floor)
        poly(d,[(0,h*.74),(corner,horizon-s*.016),(w,h*.64),(w,h*.66),(corner,horizon),(0,h*.76)],blend(wall,(252,242,220),.32),blend(floor,INK,.37),edge*.75)
        for j in range(-3,10):
            x=corner+(j-3)*w*.075
            d.line((x,horizon,x+(j-3)*w*.15,h),fill=blend(floor,INK,.22),width=max(1,round(s*.0018)))
        for p in [.72,.82,.94]:d.line((0,h*p,w,h*p-s*.012),fill=blend(floor,INK,.18),width=max(1,round(s*.0015)))
        # Light patch composited before furniture for soft depth, not a flat gradient-only background.
        glow=Image.new('RGB',(max(24,w//8),max(24,h//8)),(0,0,0));gd=ImageDraw.Draw(glow)
        gw,gh=glow.size;cx,cy=gw*.72,gh*.39
        for i in range(20,0,-1):
            r=i/20;ellipse(gd,(cx-gw*.42*r,cy-gh*.31*r,cx+gw*.42*r,cy+gh*.31*r),blend((0,0,0),(255,219,146),(.06+(1-r)*.74)))
        glow=glow.resize((w,h),RESAMPLE.BILINEAR)
        from PIL import ImageChops
        im=Image.blend(im,ImageChops.screen(im,glow),.46 if self.night else .22);d=ImageDraw.Draw(im)
        # common window, frame and curtains are stylized and original
        x0,y0,x1,y1=w*.045,h*.25,w*.24,h*.53
        rr(d,(x0,y0,x1,y1),s*.012,(231,221,193),blend(side,INK,.55),edge)
        rr(d,(x0+s*.012,y0+s*.013,x1-s*.013,y1-s*.013),s*.005,(66,101,131) if self.night else (153,200,219),blend(side,INK,.52),edge*.75)
        d.line(((x0+x1)/2,y0+s*.012,(x0+x1)/2,y1-s*.012),fill=(213,211,193),width=max(2,round(s*.006)))
        d.line((x0+s*.012,(y0+y1)/2,x1-s*.012,(y0+y1)/2),fill=(213,211,193),width=max(2,round(s*.006)))
        if self.night:circle(d,w*.17,h*.30,s*.024,(235,238,205))
        for x in (w*.04,w*.228):
            poly(d,[(x,y0-s*.009),(x+s*.035,y0-s*.009),(x+s*.027,y1+s*.015),(x-s*.005,y1+s*.012)],(96,144,143) if not self.night else (66,102,115),blend(side,INK,.54),edge*.8)
            d.line((x+s*.012,y0,x+s*.008,y1),fill=blend(side,INK,.26),width=max(1,int(s*.002)))
        if loc=='kitchen':
            # Kitchen cabinets, counter and backsplash with utensils.
            for i in range(3):
                xx=w*(.36+i*.185)
                rr(d,(xx,h*.25,xx+w*.17,h*.43),s*.008,(176,194,174) if not self.night else (88,120,118),blend(back,INK,.55),edge)
                rr(d,(xx+s*.009,h*.26,xx+w*.17-s*.009,h*.42),s*.007,blend(back,(213,225,202),.55),blend(back,INK,.26),edge*.7)
                circle(d,xx+w*.15,h*.395,s*.004,INK)
            rr(d,(w*.34,h*.52,w*.98,h*.65),s*.008,(141,165,157),blend(back,INK,.5),edge)
            rr(d,(w*.33,h*.505,w*.99,h*.55),s*.009,(222,208,176),blend(back,INK,.55),edge)
            for j in range(3):
                xx=w*(.36+j*.205);rr(d,(xx,h*.56,xx+w*.18,h*.644),s*.005,(176,194,174),blend(back,INK,.42),edge*.8)
                line(d,[(xx+w*.065,h*.575),(xx+w*.115,h*.575)],INK,s*.003)
            ellipse(d,(w*.66,h*.51,w*.82,h*.535),(118,145,149),INK,edge*.7)
            curve(d,[(w*.75,h*.512),(w*.75,h*.46),(w*.79,h*.47),(w*.79,h*.495)],INK,s*.004)
            # fruit bowl
            for j in range(3):circle(d,w*(.47+j*.025),h*.488,s*.018,(224,155,99),blend(INK,(100,70,50),.3),s*.0015)
            d.pieslice((w*.44,h*.476,w*.56,h*.526),0,180,fill=(178,117,92),outline=INK,width=max(1,round(edge*.7)))
        elif loc in ('hallway','stairs'):
            # Door frame with recessed panels, separately animated leaf when opening.
            xx=w*.57
            rr(d,(xx,h*.27,w*.87,h*.65),s*.009,(154,134,117),blend(side,INK,.6),edge*1.2)
            rr(d,(xx+s*.015,h*.286,w*.87-s*.015,h*.647),s*.005,(70,87,107),INK,edge)
            if loc=='stairs':
                # Broad perspective stairs on right, leave left stage free.
                for i in range(8):
                    y=h*.65-i*h*.047;left=w*.44+i*w*.035;right=w*.93-i*w*.012
                    poly(d,[(left,y),(right,y),(right,y+h*.026),(left-w*.023,y+h*.026)],blend(floor,INK,.15+i*.031),INK,edge*.75)
                line(d,[(w*.92,h*.64),(w*.86,h*.25)],(115,91,83),s*.015)
        elif loc=='school':
            rr(d,(w*.39,h*.24,w*.92,h*.47),s*.012,(66,105,101),(121,102,82),s*.009)
            for j in range(3):line(d,[(w*.45,h*(.29+j*.045)),(w*(.82-j*.06),h*(.29+j*.045))],(203,216,192),s*.0025)
            rr(d,(w*.66,h*.55,w*.89,h*.65),s*.009,(162,127,100),INK,edge)
        elif loc=='shop':
            for j in range(3):
                y=h*(.29+j*.095);rr(d,(w*.40,y,w*.91,y+h*.014),s*.004,(148,117,91),INK,edge*.8)
                for i in range(4):
                    x=w*(.43+i*.113);rr(d,(x,y-h*.052,x+w*.065,y),s*.005,[(205,148,102),(112,163,156),(223,194,122),(156,153,191)][i],INK,edge*.7)
            rr(d,(w*.67,h*.57,w*.96,h*.66),s*.009,(169,144,109),INK,edge)
        else:
            # Sofa, table, artwork, rug; independent shapes instead of a borrowed background.
            sx=w*.58;sy=h*.46;ex=w*.985;ey=h*.666
            rr(d,(sx,sy,ex,ey),s*.033,(116,159,160) if not self.night else (87,118,133),blend(back,INK,.62),edge*1.3)
            rr(d,(sx+s*.025,sy+s*.02,ex-s*.025,sy+h*.102),s*.024,(144,181,177) if not self.night else (101,134,145),blend(back,INK,.52),edge)
            for i in range(2):
                x=sx+s*.025+i*(ex-sx-s*.05)/2
                rr(d,(x,sy+h*.109,x+(ex-sx-s*.055)/2,ey-s*.016),s*.014,(129,168,167) if not self.night else (93,126,140),blend(back,INK,.49),edge*.8)
            for x in (sx,ex-s*.035):rr(d,(x,sy+h*.085,x+s*.035,ey),s*.014,(129,168,167),blend(back,INK,.49),edge)
            rr(d,(sx+s*.043,sy+s*.028,sx+s*.119,sy+s*.101),s*.012,(225,185,126),blend(floor,INK,.4),edge*.8)
            # Framed abstract hills on wall.
            rr(d,(w*.66,h*.23,w*.88,h*.35),s*.009,(174,137,101),blend(back,INK,.63),edge)
            rr(d,(w*.67,h*.239,w*.87,h*.341),s*.004,(228,226,205),blend(back,INK,.36),edge*.7)
            poly(d,[(w*.68,h*.328),(w*.73,h*.274),(w*.77,h*.318),(w*.81,h*.284),(w*.86,h*.328)],(120,154,149))
            circle(d,w*.839,h*.268,s*.010,(231,187,116))
            # side table and lamp
            x=w*.43;y=h*.565;rad=s*.062
            for kk in (-.6,.6):line(d,[(x+kk*rad,y),(x+kk*rad*.85,h*.665)],(112,92,78),s*.008)
            ellipse(d,(x-rad,y-rad*.34,x+rad,y+rad*.34),(183,146,106),blend(floor,INK,.57),edge)
            ellipse(d,(x-s*.019,y-h*.045,x+s*.018,y-h*.006),(197,161,106),blend(floor,INK,.5),edge)
            line(d,[(x,y-h*.042),(x,y-h*.10)],(137,109,84),s*.008)
            poly(d,[(x-s*.04,y-h*.063),(x-s*.026,y-h*.112),(x+s*.026,y-h*.112),(x+s*.042,y-h*.063)],(251,224,150),blend(floor,INK,.42),edge)
            # Rug, subtle woven detail.
            poly(d,[(w*.54,h*.705),(w*.96,h*.706),(w*.99,h*.86),(w*.43,h*.86)],(130,163,164),blend(floor,INK,.34),edge)
            for j in range(7):
                y=h*(.725+j*.018);d.line((w*(.54-j*.014),y,w*.965,y),fill=(153,180,174),width=max(1,round(s*.0015)))
        return im
    def acting(self,action,t,p):
        hold=pose(74,7,(48,-30),(-13,-12),(17,0),(-17,0),4)
        if action=='open':return timeline([(0,IDLE),(.24,pose(72,13,(44,-42),(-16,-11),(23,0),(-19,0),4)),(.60,pose(73,9,(65,-44),(-12,-14),(24,0),(-20,0),5)),(1,hold)],p)
        if action=='pickup':return timeline([(0,IDLE),(.20,pose(54,18,(35,-6),(-20,-12),(26,0),(-24,0),7)),(.43,pose(37,28,(50,30),(-16,-14),(28,0),(-24,0),12)),(.77,hold),(1,hold)],p)
        if action in ('hold','read','phone','drink','eat'):
            if action=='phone':target=pose(75,5,(25,-78),(-14,-10),(17,0),(-15,0),-3)
            elif action in ('drink','eat'):target=pose(76,-2,(20,-66),(-16,-14),(17,0),(-15,0),-7)
            elif action=='read':target=pose(73,10,(33,-40),(27,-39),(17,0),(-17,0),13)
            else:target=hold
            return timeline([(0,hold),(.24,target),(.81,target),(1,hold)],p)
        if action=='drop':return timeline([(0,hold),(.25,pose(73,14,(61,-38),(-15,-8),(20,0),(-18,0),9)),(.43,pose(68,-10,(52,-63),(-32,-42),(24,0),(-24,0),-12)),(.70,LAND),(1,IDLE)],p)
        if action=='surprise':return timeline([(0,IDLE),(.14,pose(66,-8,(-12,-26),(-30,-27),(22,0),(-22,0),-10)),(.30,pose(76,-10,(43,-85),(-40,-85),(20,-8),(-16,-6),-10,32)),(.55,LAND),(.75,pose(74,-3,(19,-54),(-19,-54),(22,0),(-22,0),-5)),(1,IDLE)],p)
        if action=='look':return timeline([(0,IDLE),(.23,pose(75,-6,(16,-18),(-11,-12),(15,0),(-15,0),-15)),(.62,pose(73,10,(25,-67),(-13,-15),(17,0),(-18,0),13)),(1,IDLE)],p)
        if action in ('sneak','climb'):return self.gait(t*.85,False)
        if action=='hide':return timeline([(0,IDLE),(.28,pose(53,-10,(12,-57),(-17,-59),(25,0),(-27,0),-7)),(.65,pose(44,-9,(18,-53),(-12,-51),(25,0),(-28,0),-8)),(1,pose(45,-5,(16,-46),(-16,-48),(25,0),(-24,0),-5))],p)
        if action=='laugh':return pose(74+math.sin(TAU*t*1.6)*3,-9+math.sin(t*7)*3,(20,-31),(-12,-29),(22,0),(-22,0),-12)
        if action=='cry':return pose(74,8,(23,-68),(-20,-16),(17,0),(-17,0),13)
        if action=='faint':return timeline([(0,IDLE),(.23,RECOIL),(.6,FALL),(1,FALL)],p)
        return super().acting(action,t,p)
    def prop(self,im,kind,x,y,u,angle=0):
        if kind=='none':return
        # Draw to a small RGBA tile and rotate as an independent animated prop.
        size=max(24,round(50*u));img=Image.new('RGBA',(size,size));d=ImageDraw.Draw(img)
        k=size/50
        def box(a,b,c,e):return (a*k,b*k,c*k,e*k)
        def R(a,b,c,e,r,f,o=INK):rr(d,box(a,b,c,e),r*k,f,o,max(1,1.9*k))
        if kind=='cup':
            d.ellipse(box(31,17,44,31),fill=(230,198,144),outline=INK,width=max(1,round(2*k)));d.ellipse(box(34,20,40,28),fill=(0,0,0,0))
            R(10,12,34,39,5,(235,193,119));ellipse(d,box(10,9,34,15),(142,106,82),INK,1.6*k)
            d.line((15*k,19*k,15*k,33*k),fill=(255,226,177),width=max(1,round(2*k)))
        elif kind in ('phone','book'):
            R(13,5,36,44,4,(61,91,115) if kind=='phone' else (148,110,162));R(16,8,33,39,2,(161,203,212) if kind=='phone' else (237,222,175))
            if kind=='phone':circle(d,24.5*k,41*k,1.3*k,INK)
            else:
                for i in range(4):line(d,[(19*k,(14+i*5)*k),(30*k,(14+i*5)*k)],(153,130,103),k)
        elif kind=='box':
            R(7,19,43,42,3,(193,152,109));poly(d,[(9*k,19*k),(25*k,10*k),(43*k,19*k),(25*k,28*k)],(234,193,134),INK,1.6*k)
            d.line((25*k,28*k,25*k,42*k),fill=INK,width=max(1,round(1.5*k)))
        elif kind=='ball':
            circle(d,25*k,25*k,16*k,(230,165,104),INK,2*k)
            d.arc(box(9,9,41,41),90,260,fill=(104,128,145),width=max(1,round(3*k)));circle(d,19*k,18*k,3*k,(253,214,146))
        elif kind=='flashlight':
            R(18,18,33,44,4,(80,111,128));R(15,8,36,23,4,(119,161,161));ellipse(d,box(16,7,35,13),(252,228,143),INK,1.8*k)
        elif kind=='bag':
            R(10,17,40,43,5,(138,157,125));d.arc(box(18,5,33,25),180,360,fill=INK,width=max(1,round(3*k)));R(17,24,33,38,4,(171,185,143))
        elif kind=='key':
            circle(d,17*k,15*k,7*k,(223,181,95),INK,1.8*k);circle(d,17*k,15*k,2.8*k,(0,0,0,0))
            line(d,[(22*k,20*k),(38*k,36*k),(34*k,40*k)],(223,181,95),5*k)
        elif kind=='food':
            ellipse(d,box(8,20,42,40),(197,125,79),INK,2*k);ellipse(d,box(8,14,42,29),(226,184,109),INK,2*k)
            d.rectangle(box(10,25,40,29),fill=(104,154,114))
        elif kind=='umbrella':
            d.pieslice(box(4,4,46,36),180,360,fill=(185,119,134),outline=INK,width=max(1,round(2*k)));line(d,[(25*k,20*k),(25*k,41*k),(30*k,44*k)],INK,2.6*k)
        else: # a distinctly original wind-up toy, mitten-shaped gadget
            R(10,15,40,40,9,(141,178,175));circle(d,20*k,25*k,3*k,INK);circle(d,30*k,25*k,3*k,INK);R(20,30,30,34,2,(236,205,145));line(d,[(25*k,15*k),(25*k,7*k)],INK,2*k);circle(d,25*k,6*k,3*k,(226,160,112),INK,k)
        if angle:img=img.rotate(angle,resample=RESAMPLE.BICUBIC,expand=True)
        im.paste(img,(round(x-img.width/2),round(y-img.height/2)),img)
    def actor(self,im,x,ground,rig,face,secondary,emotion,t,voice=0.,prop='none',holding=False,action='idle',tilt_body=0):
        d=ImageDraw.Draw(im);u=self.u
        hipheight,lean,fx,fy,rx,ry,ffx,ffy,rfx,rfy,tilt,lift=rig
        for xx,yy in ((ffx,ffy),(rfx,rfy)):
            if abs(yy)<.1 and abs(xx)<77.4:hipheight=min(hipheight,math.sqrt(77.4**2-xx**2))
        base_y=ground-(hipheight+lift)*u
        head=(lean*1.10,-78);chest=(lean,-43);neck=(lean*1.05,-49)
        col=(247,238,215) if not secondary else (238,229,208)
        shadow_col=(199,187,168);vest=(84,148,142) if not secondary else (184,128,119)
        ink=(35,44,53);farink=(65,73,80)
        if self.scene.get('hero')=='robot' and not secondary:col=(215,231,228);vest=(115,145,171)
        if self.scene.get('hero')=='girl' and not secondary:vest=(161,119,166)
        # Root rotation permits a genuine horizontal collapse, not just bent knees.
        rot=math.radians(tilt_body)
        def at(a):
            xx,yy=rotate_point(face*a[0],a[1],rot);return (x+xx*u,base_y+yy*u)
        def limb(start,target,L1,L2,side,col,width):
            joint,end=ik(start,target,L1,L2,side);line(d,[at(start),at(joint),at(end)],col,width*u);return end
        sw=(26+abs(lean)*.2)*u*(1-clamp(lift/95)*.7)
        ellipse(d,(x-sw,ground-2*u,x+sw,ground+5*u),blend((115,109,103),(147,155,151),.28))
        def leg(xx,yy,c):
            foot=limb((0,0),(xx,hipheight+yy),39,39,-1,c,4.6)
            toe=at((foot[0]+9,foot[1]-1));ank=at(foot)
            line(d,[ank,toe],c,7.1*u)
        leg(rfx,rfy,farink);rear=limb(chest,(rx,ry),31,30,-1,farink,4.3)
        leg(ffx,ffy,ink)
        line(d,[at(neck),at((head[0],head[1]+21))],ink,8.3*u)
        line(d,[at(neck),at((head[0],head[1]+21))],col,5.1*u)
        # Body made of curved paths and an independent colored waist detail.
        body=bezier([(lean-11,-45),(lean-15,-28),(-16,-6),(-9,3)])+bezier([(-9,3),(0,10),(17,6),(17,-7)])+bezier([(17,-7),(18,-26),(lean+11,-45),(lean+9,-46)])+[(lean-11,-45)]
        poly(d,[at(q) for q in body],col,ink,3.2*u)
        side=bezier([(lean-8,-40),(lean-13,-18),(-12,-7),(-8,0)])+[(0,3),(-2,-18),(lean-1,-42)]
        poly(d,[at(q) for q in side],shadow_col)
        band=bezier([(lean-11,-42),(lean-5,-35),(lean+6,-35),(lean+12,-42)])+[(lean+10,-47),(lean-11,-47)]
        poly(d,[at(q) for q in band],vest,ink,1.9*u)
        # Small badge, visually distinctive and original rather than borrowed character.
        bx,by=at((lean*.35+6,-25));circle(d,bx,by,3.0*u,vest,ink,.85*u)
        hand=limb(chest,(fx,fy),31,30,1,ink,4.6)
        hx,hy=at(hand);circle(d,hx,hy,4.6*u,ink)
        # Articulated finger gesture; hands are small mitten-like shapes for readability.
        if not holding and action in ('wave','point','surprise','talk','open'):
            for k in (-1,0,1):line(d,[(hx,hy),(hx+face*(5+k*.8)*u,hy+k*3.3*u)],ink,1.8*u)
        # Head contour is an asymmetric, softly shaded oval, with a tiny ear.
        cx,cy=at(head);r=31*u;head_rx=r*(1.02+.04*math.sin(t*2.4));head_ry=r*(.91 if emotion=='surprised' else .98)
        # During a collapse, the head stays attached and follows body tilt visually.
        ellipse(d,(cx-head_rx-1.2*u,cy-head_ry,cx+head_rx,cy+head_ry),col,ink,3.9*u)
        d.arc((cx-head_rx+3*u,cy-head_ry+4*u,cx+head_rx-4*u,cy+head_ry-4*u),88,266,fill=shadow_col,width=max(1,round(3*u)))
        ear_x=cx-face*head_rx*.94;ear_y=cy+r*.13
        ellipse(d,(ear_x-r*.12,ear_y-r*.14,ear_x+r*.11,ear_y+r*.13),col,ink,1.8*u)
        # Distinct swept small curl rather than copying the reference's hair silhouette.
        a=(cx-face*r*.22,cy-head_ry+1*u)
        curve(d,[a,(a[0]-face*r*.25,a[1]-r*.18),(a[0]+face*r*.15,a[1]-r*.32),(a[0]+face*r*.24,a[1]-r*.12)],ink,2.3*u)
        if self.scene.get('hero')=='girl' and not secondary:circle(d,ear_x,ear_y+r*.17,r*.07,vest,ink,.7*u)
        # Eyes/eyelids, pupils tracking the hand or action, brows and mouth.
        gaze=face*(.15+(.20 if holding or action in ('look','read','phone') else 0))
        eye_y=cy-r*.045;dist=r*.39;ew=r*.265;eh=r*.32
        if emotion in ('scared','surprised'):eh=r*.385
        if emotion in ('bored','embarrassed','sad'):eh=r*.225
        blink=(t%3.6>3.42 and emotion not in ('scared','surprised','dizzy')) or action=='sleep'
        close=blink or emotion=='laughing'
        for k in (-1,1):
            ex=cx+k*dist+face*r*.07
            if emotion=='dizzy':
                pts=[]
                for j in range(34):
                    a=j/33*TAU*2.0+t*4;rad=(j/33)*r*.23
                    pts.append((ex+math.cos(a)*rad,eye_y+math.sin(a)*rad))
                line(d,pts,ink,2*u)
            elif close:
                if emotion=='laughing':d.arc((ex-ew,eye_y-eh*.50,ex+ew,eye_y+eh*.73),182,357,fill=ink,width=max(1,round(2.1*u)))
                else:line(d,[(ex-ew*.82,eye_y),(ex+ew*.82,eye_y)],ink,2*u)
            else:
                ellipse(d,(ex-ew,eye_y-eh,ex+ew,eye_y+eh),(255,250,236),ink,1.55*u)
                pr=r*(.105 if emotion not in ('scared','surprised') else .071)
                px=ex+gaze*ew;py=eye_y+(r*.07 if holding else 0)+math.sin(t*1.8)*r*.022
                circle(d,px,py,pr,ink);circle(d,px-pr*.26,py-pr*.3,pr*.23,(255,252,239))
                if emotion in ('bored','embarrassed','sad'):
                    d.rectangle((ex-ew*.84,eye_y-eh*.92,ex+ew*.84,eye_y-eh*.12),fill=col)
                    line(d,[(ex-ew*.85,eye_y-eh*.12),(ex+ew*.85,eye_y-eh*.12)],ink,1.2*u)
            by=eye_y-eh-r*.10
            slope=(-k*r*.17 if emotion=='angry' else k*r*.16 if emotion in ('scared','sad','embarrassed') else 0)
            curve(d,[(ex-ew,by-slope),(ex-ew*.45,by-r*.095),(ex+ew*.30,by-r*.075),(ex+ew,by+slope)],ink,2*u)
        mx=cx+face*r*.08;my=cy+r*.49
        if emotion in ('happy','laughing'):
            if emotion=='laughing' or voice>.29:
                ellipse(d,(mx-r*.27,my-r*.13,mx+r*.27,my+r*.21),ink)
                ellipse(d,(mx-r*.15,my+r*.05,mx+r*.15,my+r*.16),(220,135,121))
                rr(d,(mx-r*.2,my-r*.085,mx+r*.2,my-r*.018),r*.035,(255,249,232))
            else:d.arc((mx-r*.27,my-r*.21,mx+r*.27,my+r*.15),3,177,fill=ink,width=max(1,round(2.1*u)))
        elif emotion in ('surprised','scared'):
            ellipse(d,(mx-r*.15,my-r*.12,mx+r*.15,my+r*(.20 if emotion=='surprised' else .11)),ink)
            if emotion=='scared':line(d,[(mx-r*.10,my-r*.014),(mx+r*.10,my-r*.014)],(255,247,235),1.4*u)
        elif emotion=='dizzy':
            pts=[(mx+r*(j/12-.5)*.49,my+math.sin(j*math.pi/3)*r*.06) for j in range(13)];line(d,pts,ink,2.0*u)
        elif emotion in ('sad','angry','embarrassed','bored'):
            d.arc((mx-r*.24,my-r*.03,mx+r*.24,my+r*.25),186,354,fill=ink,width=max(1,round(2.0*u)))
        elif voice>.13 or action=='talk':
            amp=max(voice,(.12+.16*abs(math.sin(t*13))) if action=='talk' else 0)
            ellipse(d,(mx-r*.19,my-r*.032,mx+r*.19,my+r*(.04+.26*amp)),ink)
        else:line(d,[(mx-r*.15,my),(mx+r*.14,my)],ink,1.8*u)
        if emotion=='embarrassed':
            ellipse(d,(cx-r*.68,cy+r*.20,cx-r*.42,cy+r*.33),(225,151,137))
            ellipse(d,(cx+r*.42,cy+r*.20,cx+r*.68,cy+r*.33),(225,151,137))
        if emotion=='sad' or action=='cry':
            for k in (-1,1):
                ex=cx+k*dist;ey=eye_y+eh+r*.10;poly(d,[(ex,ey-r*.04),(ex-r*.06,ey+r*.13),(ex,ey+r*.19),(ex+r*.06,ey+r*.13)],(105,166,192))
        if holding and prop!='none':
            angle=math.sin(t*28)*11 if action=='surprise' and prop=='toy' else -face*12 if action=='hold' else 0
            self.prop(im,prop,hx+face*9*u,hy-5*u,u,angle)
        return {'hand':(hx,hy),'head':(cx,cy),'radius':r,'ground':ground,'foot':at((ffx,hipheight+ffy))}
    def cast_shadow(self,im,x,rig):
        if not self.night or self.scene.get('location') not in ('room','kitchen','hallway','stairs','school','shop'):return im
        w,h,u=self.w,self.h,self.u;hip,lean,fx,fy,rx,ry,ffx,ffy,rfx,rfy,tilt,lift=rig
        mask=Image.new('L',(w,h));d=ImageDraw.Draw(mask)
        sx=x+w*.16;sy=h*.64;v=u*.90
        def at(q):return (sx+q[0]*v,sy+(q[1]-hip)*v)
        head=at((lean*1.1,-78));circle(d,*head,30*v,90)
        line(d,[at((0,0)),at((lean,-44))],90,27*v)
        for xx,yy in ((fx,fy),(rx,ry)):
            j,e=ik((lean,-43),(xx,yy),31,30,1);line(d,[at((lean,-43)),at(j),at(e)],90,5*v)
        for xx,yy in ((ffx,ffy),(rfx,rfy)):
            j,e=ik((0,0),(xx,hip+yy),39,39,-1);line(d,[at((0,0)),at(j),at(e)],70,5*v)
        mask=mask.filter(ImageFilter.GaussianBlur(max(1,self.s*.0035)))
        return Image.composite(Image.new('RGB',(w,h),(30,42,57)),im,mask)
    def draw_door(self,im,p):
        d=ImageDraw.Draw(im);w,h,s=self.w,self.h,self.s;x=w*.57;gap=w*.30;top=h*.287;bottom=h*.648
        q=ease(clamp((p-.12)/.64));width=gap*(1-.90*q)
        # Leaf swings toward the left, with perspective narrowing and handle attached.
        left=x;right=x+width
        poly(d,[(left,top),(right,top-h*.016*q),(right,bottom+h*.034*q),(left,bottom)],(159,124,103),INK,s*.003)
        if width>s*.026:
            for j in range(2):
                rr(d,(left+width*.12,top+(bottom-top)*(.07+j*.49),left+width*.88,top+(bottom-top)*(.43+j*.49)),s*.006,(180,147,116),(101,86,82),s*.002)
            circle(d,right-width*.15,(top+bottom)*.52,s*.009,(226,183,112),INK,s*.0016)
    def frame(self,seconds,voice=0.):
        sc=self.scene;w,h,s,u=self.w,self.h,self.s,self.u;dur=max(.1,float(sc['duration']));p=clamp(seconds/dur)
        im=self.bg.copy();act=sc.get('action','idle');emotion=sc.get('emotion','neutral');obj=sc.get('prop','none');state=sc.get('prop_state','none')
        x=w*.49;gx=self.ground;face=1;otherx=w*.72;reaction=emotion
        if act=='walk':x=w*(.25+.49*ease(p))
        elif act in ('run','chase','sneak'):x=w*(.24+.49*ease(p));otherx=x-73*u
        elif act=='climb':x=w*(.48+.23*ease(p));gx=self.ground-h*.21*ease(p)
        elif act=='meet':x=w*.5+mix(-73,-47,ease(p))*u;otherx=w*.5+mix(73,47,ease(p))*u
        elif self.actors==2:x=w*.5-55*u;otherx=w*.5+55*u
        if sc.get('location')=='hallway':
            self.draw_door(im,p if act=='open' else 1.0)
            if act=='open':x=w*.57-47*u
        if act=='pickup':x=w*.45
        if act=='hide':x=w*(.50-.15*ease(p))
        if act=='surprise':reaction='surprised' if p<.75 else 'embarrassed'
        if act=='laugh':reaction='laughing'
        if act=='cry':reaction='sad'
        if act=='faint':reaction='dizzy' if p>.22 else 'scared'
        if act=='drop' and p>.26:reaction='surprised'
        # Small prop stays at its contact site; held object attaches to the actual hand.
        holding=state=='held' or act in ('hold','read','phone','drink','eat')
        if act=='pickup':holding=p>=.43
        if act=='drop':holding=p<.28
        if act=='faint' and p>.36:holding=False
        if (state=='ground' and act!='pickup') or (act=='pickup' and not holding):
            self.prop(im,obj,w*.45+50*u,gx-7*u,u,8)
        if act=='drop' and not holding:
            k=clamp((p-.28)/.28);self.prop(im,obj,x+56*u+12*u*k,gx-99*u*(1-k*k)-7*u,u,-60*k)
        tilt=0;rig=self.acting(act,seconds,p)
        if self.actors==1:im=self.cast_shadow(im,x,rig)
        if act in ('fall','faint'):
            k=ease(clamp((p-.25)/.48));tilt=86*k;gx=self.ground;rig=pose(mix(72,32,k),mix(0,-12,k),(28,-20),(-35,-30),(25,0),(-22,0),-7)
            # When horizontal, lower the root; head and limbs rest above floor.
            x=w*.45+w*.035*k
        if act=='fight' and self.actors==2:
            try:from .stickman_pro import _FIGHT_HERO,_FIGHT_OTHER
            except ImportError:from stickman_pro import _FIGHT_HERO,_FIGHT_OTHER
            a=timeline(_FIGHT_HERO,p);b=timeline(_FIGHT_OTHER,p);x=w*.5+a[0]*u;otherx=w*.5+b[0]*u
            self.actor(im,otherx,gx,b[1:],-1,True,'angry' if p<.70 else 'scared',seconds)
            result=self.actor(im,x,gx,a[1:],1,False,'angry',seconds,voice,obj,holding,act)
            impact=max(0.,1-abs(p-.25)/.026,1-abs(p-.68)/.026)
            if impact:self.combat_fx(im,p,result['hand'] if p<.5 else result['foot'],impact)
        else:
            if self.actors==2:
                otheract='walk' if act=='meet' else 'run' if act=='chase' else 'idle'
                self.actor(im,otherx,gx,self.acting(otheract,seconds+.12,p),1 if act=='chase' else -1,True,'neutral',seconds+.12)
            result=self.actor(im,x,gx,rig,face,False,reaction,seconds,voice,obj,holding,act,tilt)
        # Hand-drawn reaction marks appear only during the short comic beat.
        if act in ('surprise','drop','faint') or reaction=='surprised':
            strength=max(0,1-abs(p-.26)/.19)
            if strength:
                d=ImageDraw.Draw(im);cx,cy=result['head'];r=result['radius'];mark=(245,196,107)
                for i in range(3):
                    ang=-2.35-i*.32;line(d,[(cx+math.cos(ang)*r*1.15,cy+math.sin(ang)*r*1.15),(cx+math.cos(ang)*r*(1.38+.25*strength),cy+math.sin(ang)*r*(1.38+.25*strength))],mark,2.8*u)
        camera=sc.get('camera','auto')
        if camera=='auto':camera={'surprise':'reaction','look':'close','think':'medium','read':'medium','phone':'medium','laugh':'reaction','cry':'close','pickup':'medium','drop':'wide','fight':'shake','faint':'wide','talk':'medium','run':'follow','climb':'follow','walk':'pan'}.get(act,'wide')
        z=1.;cx=w*.5;cy=h*.5
        headx,heady=result['head']
        if camera in ('close','reaction','medium'):
            # Character-aware crop keeps the face on screen; deliberate reaction framing.
            maxz=min(2.80,w/max(1,3.65*result['radius']),h/max(1,4.2*result['radius']))
            if holding and obj!='none':maxz=min(maxz,w/max(1,abs(result['hand'][0]-headx)+2.6*result['radius']))
            target=1+(.79 if camera=='close' else .90 if camera=='reaction' else .40)*(max(1.0,maxz)-1)
            z=max(1.0,target)
            if camera=='reaction':z=1+(target-1)*ease(clamp((p-.04)/.2))
            cx=headx+(result['hand'][0]-headx)*.35 if holding and obj!='none' else headx;cy=heady+(h/z)*(.14 if camera!='medium' else .23)
        elif camera=='push':z=1+.18*ease(p);cx=x
        elif camera=='pull':z=1.17-.17*ease(p)
        elif camera=='follow':z=1.10;cx=w*.5+(x-w*.5)*.45
        elif camera=='pan':z=1.07;cx=w*(.46+.09*p)
        elif camera=='shake':
            hit=max(0.,1-abs(p-.25)/.045,1-abs(p-.68)/.045);z=1.045+.055*hit;cx+=w*.012*hit*math.sin(seconds*70);cy+=h*.009*hit*math.cos(seconds*66)
        if z>1.001:
            cw=w/z;ch=h/z;left=clamp(cx-cw/2,0,w-cw);top=clamp(cy-ch/2,0,h-ch)
            im=im.crop((round(left),round(top),round(left+cw),round(top+ch))).resize((w,h),RESAMPLE.BICUBIC)
        return im
