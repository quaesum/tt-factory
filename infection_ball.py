"""Continuous color infection animation for Smart Clips; no score overlay."""
import math
import random
from PIL import Image, ImageDraw, ImageFont

PALETTE=[(255,98,125),(57,231,198),(157,119,255)]
TAU=math.tau

class Canvas:
    width,height=540,540
    def base(self):
        im=Image.new('RGB',(self.width*2,self.height*2),(7,10,19))
        return im,ImageDraw.Draw(im)
    def p(self,x,y):return ((self.width/2+x*min(self.width,self.height)/540)*2,(self.height/2+y*min(self.width,self.height)/540)*2)
    def circle(self,d,x,y,r,color,outline=None,width=1):
        d.ellipse((*self.p(x-r,y-r),*self.p(x+r,y+r)),fill=color,outline=outline,width=width*2)
    def text(self,d,text,y,color=(235,242,255),size=20):
        f=ImageFont.truetype('DejaVuSans-Bold.ttf',size*2)
        d.text(self.p(0,y),text,font=f,fill=color,anchor='mt')
    def finish(self,im):return im.resize((self.width,self.height),Image.Resampling.LANCZOS)

class Infection(Canvas):
    def __init__(self,seed):
        self.rng=random.Random(seed);self.t=0;self.events=0;self.ripples=[];self.balls=[];self.monochrome_since=None;self.outbreaks=0
        while len(self.balls)<54:
            x,y=self.rng.uniform(-210,210),self.rng.uniform(-210,210)
            if math.hypot(x,y)>219 or any(math.hypot(x-b['x'],y-b['y'])<19 for b in self.balls):continue
            a=self.rng.uniform(0,TAU);v=self.rng.uniform(75,115)
            self.balls.append(dict(x=x,y=y,vx=math.cos(a)*v,vy=math.sin(a)*v,c=len(self.balls)%3))
    def step(self,dt):
        self.t+=dt
        self.ripples=[r for r in self.ripples if self.t-r[2]<.45]
        for b in self.balls:
            b['x']+=b['vx']*dt;b['y']+=b['vy']*dt
            r=math.hypot(b['x'],b['y'])
            if r>229:
                nx,ny=b['x']/r,b['y']/r;b['x']=nx*229;b['y']=ny*229
                dot=b['vx']*nx+b['vy']*ny
                if dot>0:b['vx']-=2*dot*nx;b['vy']-=2*dot*ny
        for i,a in enumerate(self.balls):
            for b in self.balls[i+1:]:
                dx,dy=b['x']-a['x'],b['y']-a['y'];dd=dx*dx+dy*dy
                if not 0<dd<16*16:continue
                dist=math.sqrt(dd);nx,ny=dx/dist,dy/dist;overlap=(16-dist)/2+.01
                a['x']-=nx*overlap;a['y']-=ny*overlap;b['x']+=nx*overlap;b['y']+=ny*overlap
                dot=(b['vx']-a['vx'])*nx+(b['vy']-a['vy'])*ny
                if dot>=0:continue
                a['vx']+=dot*nx;a['vy']+=dot*ny;b['vx']-=dot*nx;b['vy']-=dot*ny
                if a['c']!=b['c']:
                    winner=a['c'] if (a['c']-b['c'])%3==1 else b['c']
                    a['c']=b['c']=winner;self.events+=1
                    self.ripples.append(((a['x']+b['x'])/2,(a['y']+b['y'])/2,self.t,winner))
        self.ensure_continuation()
    def ensure_continuation(self):
        colors={b['c'] for b in self.balls}
        if len(colors)>1:
            self.monochrome_since=None
            return
        if not colors:return
        if self.monochrome_since is None:self.monochrome_since=self.t
        if self.t-self.monochrome_since<1:return
        winner=next(iter(colors))
        # Two separated outbreaks preserve the current motion and population.
        ordered=sorted(self.balls,key=lambda b:b['x'])
        for color,group in [((winner+1)%3,ordered[:3]),((winner+2)%3,ordered[-3:])]:
            for b in group:
                b['c']=color
                self.ripples.append((b['x'],b['y'],self.t,color))
        self.outbreaks+=1
        self.monochrome_since=None
    def frame(self):
        im,d=self.base();self.circle(d,0,0,241,None,(55,70,94),1)
        for x,y,t,c in self.ripples:
            f=(self.t-t)/.45;self.circle(d,x,y,9+f*20,None,tuple(int(v*(1-f)*.6) for v in PALETTE[c]))
        for b in self.balls:
            x,y=b['x'],b['y'];color=PALETTE[b['c']]
            self.circle(d,x,y,10,tuple(int(v*.16) for v in color))
            self.circle(d,x,y,7,color);self.circle(d,x-2,y-2,2,(245,251,255))
        return self.finish(im)

