#!/usr/bin/env python3
"""Standalone visual experiments. Deliberately not connected to TT Factory."""
import argparse
import colorsys
import math
from pathlib import Path
import random
import subprocess
from collections import deque
from PIL import Image, ImageDraw, ImageFont

TAU=math.tau
ROOT=Path(__file__).resolve().parents[1]
PALETTE=[(255,98,125),(57,231,198),(157,119,255)]

import sys
sys.path.insert(0,str(ROOT))
from infection_ball import Canvas, Infection

class Maze(Canvas):
    def __init__(self,seed):
        self.rng=random.Random(seed);self.t=0;self.wins=0;self.trail=deque(maxlen=32);self.reset()
    def reset(self):
        self.x,self.y=0,-232;self.vx,self.vy=100,0
        self.rings=[dict(r=r,a=self.rng.uniform(0,TAU),w=(.24 if i%2 else -.20),color=tuple(round(c*255) for c in colorsys.hsv_to_rgb(.48+i*.055,.65,1))) for i,r in enumerate([58,97,136,175,214])]
        self.trail.clear();self.done=None;self.closest=5
    def step(self,dt):
        self.t+=dt
        if self.done is not None:
            if self.t-self.done>1.3:self.reset()
            return
        for ring in self.rings:ring['a']+=ring['w']*dt
        prev=math.hypot(self.x,self.y)
        nx,ny=self.x/max(prev,1),self.y/max(prev,1)
        # Inward pull plus a gentle circulation: gaps remain the only passages.
        self.vx+=(-nx*190-ny*24-self.vx*.12)*dt
        self.vy+=(-ny*190+nx*24-self.vy*.12)*dt
        speed=math.hypot(self.vx,self.vy)
        limit=max(35,min(125,math.sqrt(prev*65)))
        if speed>limit:self.vx*=limit/speed;self.vy*=limit/speed
        self.x+=self.vx*dt;self.y+=self.vy*dt
        radius=math.hypot(self.x,self.y);angle=math.atan2(self.y,self.x)
        for ring in self.rings:
            gap=abs((angle-ring['a']+math.pi)%TAU-math.pi)<.44-math.asin(min(1,9/ring['r']))
            if gap:continue
            if abs(radius-ring['r'])<10 or (prev-ring['r'])*(radius-ring['r'])<0:
                side=1 if prev>=ring['r'] else -1
                radius=ring['r']+side*10.1
                nx,ny=math.cos(angle),math.sin(angle)
                self.x,self.y=nx*radius,ny*radius
                speed=self.vx*nx+self.vy*ny
                if speed*side<0:self.vx-=1.65*speed*nx;self.vy-=1.65*speed*ny
        if radius>244:
            self.x*=244/radius;self.y*=244/radius
            dot=self.vx*math.cos(angle)+self.vy*math.sin(angle)
            if dot>0:self.vx-=2*dot*math.cos(angle);self.vy-=2*dot*math.sin(angle)
        self.closest=min(self.closest,sum(radius>r['r'] for r in self.rings))
        if radius<22:self.done=self.t;self.wins+=1
    def frame(self):
        im,d=self.base();self.circle(d,0,0,253,None,(49,62,82),1)
        self.circle(d,0,0,23,(23,48,54),PALETTE[1],2)
        self.text(d,'✓' if self.done else '◎',-15,PALETTE[1],22)
        for r in self.rings:
            rr=r['r'];a=r['a']+.44;b=r['a']+TAU-.44
            d.arc((*self.p(-rr,-rr),*self.p(rr,rr)),math.degrees(a),math.degrees(b),fill=r['color'],width=7)
            for angle in [a,b]:self.circle(d,math.cos(angle)*rr,math.sin(angle)*rr,2,r['color'])
        self.trail.append((self.x,self.y))
        for i,(x,y) in enumerate(self.trail):
            f=(i+1)/len(self.trail);self.circle(d,x,y,3*f,tuple(int(c*f*.5) for c in PALETTE[1]))
        self.circle(d,self.x,self.y,7,(248,253,255));self.circle(d,self.x-2,self.y-2,2,PALETTE[1])
        return self.finish(im)

class Honeycomb(Canvas):
    def __init__(self,seed):
        self.rng=random.Random(seed);self.t=0;self.hits=0;self.trail=deque(maxlen=24);self.particles=[];self.cells=[]
        self.x,self.y=0,205;self.vx,self.vy=113,-218
        side=19
        for row in range(9):
            for col in range(13):
                x=(col-6)*math.sqrt(3)*side+(row%2)*math.sqrt(3)*side/2
                y=-201+row*side*1.5
                if abs(x)>218:continue
                poly=[(x+side*math.cos(math.pi/6+k*TAU/6),y+side*math.sin(math.pi/6+k*TAU/6)) for k in range(6)]
                color=tuple(round(c*255) for c in colorsys.hsv_to_rgb((.48+row*.045+col*.009)%1,.65,1))
                self.cells.append(dict(x=x,y=y,poly=poly,hp=1+(row<3),color=color,last=-1))
    def step(self,dt):
        self.t+=dt;self.x+=self.vx*dt;self.y+=self.vy*dt
        if abs(self.x)>237:self.x=math.copysign(237,self.x);self.vx=-math.copysign(abs(self.vx),self.x)
        if abs(self.y)>236:self.y=math.copysign(236,self.y);self.vy=-math.copysign(abs(self.vy),self.y)
        for c in self.cells:
            if c['hp']<=0 or (self.x-c['x'])**2+(self.y-c['y'])**2>28**2:continue
            nearest=None
            for a,b in zip(c['poly'],c['poly'][1:]+c['poly'][:1]):
                dx,dy=b[0]-a[0],b[1]-a[1]
                f=max(0,min(1,((self.x-a[0])*dx+(self.y-a[1])*dy)/(dx*dx+dy*dy)))
                qx,qy=a[0]+f*dx,a[1]+f*dy;dist=math.hypot(self.x-qx,self.y-qy)
                if nearest is None or dist<nearest[0]:nearest=(dist,qx,qy)
            dist,qx,qy=nearest
            if dist>=7:continue
            nx,ny=(self.x-qx)/max(.001,dist),(self.y-qy)/max(.001,dist)
            self.x=qx+nx*7.1;self.y=qy+ny*7.1
            dot=self.vx*nx+self.vy*ny
            if dot<0:
                self.vx-=2*dot*nx;self.vy-=2*dot*ny
                if self.t-c['last']>.1:
                    c['last']=self.t;c['hp']-=1;self.hits+=1
                    for _ in range(7):
                        a=self.rng.uniform(0,TAU);v=self.rng.uniform(25,90)
                        self.particles.append([qx,qy,math.cos(a)*v,math.sin(a)*v,self.t,c['color']])
            break
        for p in self.particles:p[0]+=p[2]*dt;p[1]+=p[3]*dt;p[3]+=55*dt
        self.particles=[p for p in self.particles if self.t-p[4]<.55]
    def frame(self):
        im,d=self.base()
        d.rounded_rectangle((*self.p(-249,-249),*self.p(249,249)),radius=28,outline=(45,62,85),width=3)
        for c in self.cells:
            if c['hp']<=0:continue
            color=c['color'];poly=[self.p(c['x']+(x-c['x'])*.92,c['y']+(y-c['y'])*.92) for x,y in c['poly']]
            d.polygon(poly,fill=tuple(int(v*(.38 if c['hp']>1 else .13)) for v in color),outline=color,width=2)
            if c['hp']>1:self.circle(d,c['x'],c['y'],2,color)
        for x,y,vx,vy,t,color in self.particles:
            f=1-(self.t-t)/.55;self.circle(d,x,y,2*f,tuple(int(v*f) for v in color))
        self.trail.append((self.x,self.y))
        for i,(x,y) in enumerate(self.trail):
            f=(i+1)/len(self.trail);self.circle(d,x,y,3*f,(int(70*f),int(150*f),int(185*f)))
        self.circle(d,self.x,self.y,7,(245,253,255))
        return self.finish(im)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scene',choices=['maze','infection','honeycomb'])
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seconds',type=float,default=30)
    parser.add_argument('--seed',type=int,default=42)
    args=parser.parse_args()
    scene={'maze':Maze,'infection':Infection,'honeycomb':Honeycomb}[args.scene](args.seed)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    ffmpeg=ROOT/'tools/bin/ffmpeg'
    command=[str(ffmpeg),'-y','-loglevel','error','-f','rawvideo','-pix_fmt','rgb24','-s','540x540','-r','30','-i','-',
             '-an','-vf','scale=1080:1080','-c:v','libx264','-preset','veryfast','-threads','2','-crf','19','-pix_fmt','yuv420p','-movflags','+faststart',str(args.output)]
    with subprocess.Popen(command,stdin=subprocess.PIPE) as encoder:
        try:
            for frame in range(math.ceil(args.seconds*30)):
                for _ in range(8):scene.step(1/240)
                encoder.stdin.write(scene.frame().tobytes())
                if frame%300==0:print(args.scene,frame//30,'s',flush=True)
        finally:encoder.stdin.close()
        if encoder.wait():raise RuntimeError('Animation encoder failed')
    print('Saved',args.output,flush=True)

if __name__=='__main__':main()
