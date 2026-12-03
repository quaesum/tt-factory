"""Procedural bouncing ball animation used by Smart Clips."""
import argparse
import colorsys
from collections import deque
import math
from pathlib import Path
import random
import subprocess

from PIL import Image, ImageDraw

TAU = math.tau
ROOT = Path(__file__).resolve().parent


class Scene:
    width, height, radius = 540, 480, 8

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.time = 0
        self.events = []
        self.levels = []
        self.particles = []
        self.trail = deque(maxlen=18)
        self.reset()

    def reset(self):
        rng = self.rng
        count = rng.randint(7, 12)
        outer = rng.uniform(195, 216)
        inner = rng.uniform(43, 57)
        gaps = [rng.uniform(.8, 1.25) for _ in range(count-1)]
        radii = [inner]
        for gap in gaps:
            radii.append(radii[-1] + (outer-inner)*gap/sum(gaps))
        hue = rng.random()
        self.rings = []
        for i, radius in enumerate(radii):
            color = tuple(round(v*255) for v in colorsys.hsv_to_rgb(
                (hue + i*rng.uniform(.055, .125)) % 1, rng.uniform(.55, .85), 1))
            self.rings.append(dict(radius=radius, angle=rng.random()*TAU,
                                   gap=rng.uniform(1.05, 1.45),
                                   speed=rng.uniform(.55, 1.15)*(-1 if i % 2 else 1),
                                   color=color, thickness=rng.uniform(3, 5)))
        self.levels.append(dict(time=round(self.time, 3), rings=[dict(r) for r in self.rings]))
        self.x, self.y = rng.uniform(-8, 8), -15
        self.vx, self.vy = rng.choice([-1, 1])*170, -115
        self.empty_since = None
        self.trail.clear()

    def step(self, dt):
        self.time += dt
        for ring in self.rings:
            ring['angle'] = (ring['angle'] + ring['speed']*dt) % TAU
        self.vy += 230*dt
        speed = math.hypot(self.vx, self.vy)
        if speed > 360:
            self.vx *= 360/speed
            self.vy *= 360/speed
        self.x += self.vx*dt
        self.y += self.vy*dt
        distance = math.hypot(self.x, self.y)
        if self.rings:
            ring = self.rings[0]
            angle = math.atan2(self.y, self.x)
            difference = abs((angle-ring['angle']+math.pi) % TAU - math.pi)
            clearance = math.asin(min(1, (self.radius+ring['thickness']/2)/max(distance, 1)))
            in_gap = difference < ring['gap']/2-clearance
            wall = ring['radius']-self.radius-ring['thickness']/2
            if distance >= wall and not in_gap:
                nx, ny = self.x/distance, self.y/distance
                self.x, self.y = nx*(wall-.15), ny*(wall-.15)
                outward = self.vx*nx+self.vy*ny
                if outward > 0:
                    self.vx -= 2*outward*nx
                    self.vy -= 2*outward*ny
                    # Preserve energy despite gravity and discrete collision steps.
                    speed = math.hypot(self.vx, self.vy)
                    target = min(340, max(220, speed*1.025))
                    self.vx *= target/max(1, speed)
                    self.vy *= target/max(1, speed)
            elif distance > ring['radius']+self.radius:
                self.shatter(self.rings.pop(0))
                self.events.append(dict(time=round(self.time, 3), remaining=len(self.rings)))
        else:
            if self.empty_since is None:
                self.empty_since = self.time
            if self.time-self.empty_since > 1.1:
                self.reset()
        for p in self.particles:
            p['x'] += p['vx']*dt
            p['y'] += p['vy']*dt
            p['vy'] += 140*dt
            p['life'] -= dt
            p['angle'] += p['spin']*dt
        self.particles = [p for p in self.particles if p['life'] > 0]

    def shatter(self, ring):
        for i in range(52):
            angle = ring['angle']+ring['gap']/2+(TAU-ring['gap'])*i/52
            velocity = self.rng.uniform(35, 115)
            self.particles.append(dict(x=math.cos(angle)*ring['radius'],
                                       y=math.sin(angle)*ring['radius'],
                                       vx=math.cos(angle)*velocity,
                                       vy=math.sin(angle)*velocity,
                                       life=self.rng.uniform(.4, 1.05),
                                       angle=angle+math.pi/2,
                                       spin=self.rng.uniform(-5, 5), color=ring['color']))

    def frame(self):
        # Draw at double resolution for smooth arcs, then reduce before encoding.
        scale = 2
        im = Image.new('RGB', (self.width*scale, self.height*scale), (9, 12, 21))
        draw = ImageDraw.Draw(im)
        cx, cy = self.width/2, self.height/2
        def point(x, y): return ((cx+x)*scale, (cy+y)*scale)
        for ring in reversed(self.rings):
            r = ring['radius']
            box = (*point(-r, -r), *point(r, r))
            a = math.degrees(ring['angle']+ring['gap']/2)
            b = a+math.degrees(TAU-ring['gap'])
            draw.arc(box, a, b, fill=ring['color'], width=round(ring['thickness']*scale))
            for angle in (ring['angle']-ring['gap']/2, ring['angle']+ring['gap']/2):
                x, y = math.cos(angle)*r, math.sin(angle)*r
                dot = ring['thickness']/2
                draw.ellipse((*point(x-dot, y-dot), *point(x+dot, y+dot)), fill=ring['color'])
        for p in self.particles:
            color = tuple(round(c*min(1, p['life']/.5)) for c in p['color'])
            dx, dy = math.cos(p['angle'])*3, math.sin(p['angle'])*3
            draw.line([point(p['x']-dx, p['y']-dy), point(p['x']+dx, p['y']+dy)], fill=color, width=3)
        self.trail.append((self.x, self.y))
        for i, (x, y) in enumerate(self.trail):
            f = (i+1)/len(self.trail)
            r = self.radius*f*.85
            color = tuple(round(a+(b-a)*f*.65) for a, b in zip((9, 12, 21), (115, 206, 255)))
            draw.ellipse((*point(x-r, y-r), *point(x+r, y+r)), fill=color)
        r = self.radius
        draw.ellipse((*point(self.x-r, self.y-r), *point(self.x+r, self.y+r)), fill=(245, 251, 255))
        draw.ellipse((*point(self.x-4, self.y-5), *point(self.x, self.y-1)), fill=(255, 255, 255))
        return im.resize((self.width, self.height), Image.Resampling.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--duration', type=float, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--seed', type=int, required=True)
    args = parser.parse_args()
    if not math.isfinite(args.duration) or not 0 < args.duration <= 600 or not 960 <= args.height <= 1918 or args.height % 2:
        parser.error('Invalid animation duration or height')
    scene = Scene(args.seed)
    scene.height = args.height // 2
    fps = 30
    ffmpeg = str(ROOT/'tools/bin/ffmpeg') if (ROOT/'tools/bin/ffmpeg').exists() else 'ffmpeg'
    command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo',
               '-pix_fmt', 'rgb24', '-s', f'540x{scene.height}', '-r', str(fps), '-i', '-',
               '-vf', f'scale=1080:{args.height}', '-an', '-c:v', 'libx264',
               '-preset', 'veryfast', '-threads', '2', '-crf', '22', '-pix_fmt', 'yuv420p', str(args.output)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        try:
            for _ in range(math.ceil(args.duration*fps)):
                for _ in range(8):
                    scene.step(1/fps/8)
                encoder.stdin.write(scene.frame().tobytes())
        finally:
            encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError('Не удалось создать bouncing ball')


if __name__ == '__main__':
    main()
