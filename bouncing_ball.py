"""Procedural bouncing ball animation used by Smart Clips."""
import argparse
import colorsys
from collections import deque
import math
from pathlib import Path
import random
import subprocess

from PIL import Image, ImageDraw, ImageFont

TAU = math.tau
ROOT = Path(__file__).resolve().parent


class Scene:
    width, height, radius = 540, 480, 8
    rings_per_group = 32
    ring_thickness = 2.0
    ring_spacing = radius + ring_thickness

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.time = 0
        self.events = []
        self.levels = []
        self.particles = []
        self.trail = deque(maxlen=18)
        self.counter_font = ImageFont.truetype('DejaVuSans-Bold.ttf', 144)
        self.reset()

    @property
    def remaining(self):
        return len(self.rings)

    @property
    def camera_zoom(self):
        return min(self.width, self.height)*.46/self.camera_radius

    def reset(self):
        rng = self.rng
        count = rng.randint(90, 110)
        inner = rng.uniform(43, 57)
        hue = rng.random()
        phase = rng.random()*TAU
        self.rings = []
        for i in range(count):
            group = i // self.rings_per_group
            # A solid neighbour must not reach into the centre line of an
            # open ring. Use the same spacing across every group boundary.
            radius = inner + i*self.ring_spacing
            color = tuple(round(v*255) for v in colorsys.hsv_to_rgb(
                (hue + i*.012) % 1, .7, 1))
            self.rings.append(dict(radius=radius, angle=(phase+i*.009) % TAU,
                                   gap=1.35,
                                   speed=(.38+.02*math.sin(group))*(-1 if group % 2 else 1),
                                   color=color, thickness=self.ring_thickness))
        self.levels.append(dict(time=round(self.time, 3), rings=[dict(r) for r in self.rings]))
        self.x, self.y = rng.uniform(-8, 8), -15
        self.vx, self.vy = rng.choice([-1, 1])*105, -65
        self.empty_since = None
        self.gravity = 140
        self.recent_escapes = deque(maxlen=32)
        self.trail.clear()
        self.camera_target_radius = inner+28
        # Preserve the view across rounds, easing back in rather than snapping.
        if not hasattr(self, 'camera_radius'):
            self.camera_radius = self.camera_target_radius

    def step(self, dt):
        # Bounded travel per physics step prevents tunnelling even for coarse callers.
        steps = max(1, math.ceil(dt*240))
        for _ in range(steps):
            self._step(dt/steps)

    def _step(self, dt):
        self.time += dt
        previous_x, previous_y = self.x, self.y
        previous_distance = math.hypot(previous_x, previous_y)
        for ring in self.rings:
            ring['angle'] = (ring['angle'] + ring['speed']*dt) % TAU
        self.vy += self.gravity*dt
        speed = math.hypot(self.vx, self.vy)
        if speed > 190:
            self.vx *= 190/speed
            self.vy *= 190/speed
        self.x += self.vx*dt
        self.y += self.vy*dt
        # All nearby arcs matter: the ball overlaps several tightly spaced rings.
        for _ in range(2):
            for ring in self.rings:
                distance = math.hypot(self.x, self.y)
                contact = self.radius+ring['thickness']/2
                if abs(distance-ring['radius']) >= contact:
                    continue
                angle = math.atan2(self.y, self.x)
                difference = abs((angle-ring['angle']+math.pi) % TAU-math.pi)
                if difference >= ring['gap']/2:
                    # Closest point on the solid arc's centre line.
                    qx = self.x/distance*ring['radius']
                    qy = self.y/distance*ring['radius']
                else:
                    # Rounded ends still block a ball that cannot fit in the gap.
                    ends = [(math.cos(a)*ring['radius'], math.sin(a)*ring['radius'])
                            for a in (ring['angle']-ring['gap']/2, ring['angle']+ring['gap']/2)]
                    qx, qy = min(ends, key=lambda p: (self.x-p[0])**2+(self.y-p[1])**2)
                dx, dy = self.x-qx, self.y-qy
                separation = math.hypot(dx, dy)
                if separation >= contact:
                    continue
                if separation < 1e-9:
                    nx, ny = -math.cos(angle), -math.sin(angle)
                else:
                    nx, ny = dx/separation, dy/separation
                self.x += nx*(contact-separation+1e-4)
                self.y += ny*(contact-separation+1e-4)
                inward = self.vx*nx+self.vy*ny
                if inward < 0:
                    self.vx -= 2*inward*nx
                    self.vy -= 2*inward*ny
        distance = math.hypot(self.x, self.y)
        for ring in list(self.rings):
            if previous_distance < ring['radius'] <= distance:
                # Count the centre crossing now. A close outer wall must not
                # cancel a successful pass by preventing trailing-edge clearance.
                dx, dy = self.x-previous_x, self.y-previous_y
                a = dx*dx+dy*dy
                b = 2*(previous_x*dx+previous_y*dy)
                c = previous_distance**2-ring['radius']**2
                t = max(0, min(1, (-b+math.sqrt(max(0, b*b-4*a*c)))/(2*a)))
                angle = math.atan2(previous_y+dy*t, previous_x+dx*t)
                gap_angle = ring['angle']-ring['speed']*dt*(1-t)
                offset = (angle-gap_angle+math.pi) % TAU-math.pi
                difference = abs(offset)
                contact = self.radius+ring['thickness']/2
                clearance = 2*math.asin(min(1, contact/(2*ring['radius'])))
                if difference+clearance <= ring['gap']/2:
                    ring['gap_crossing'] = dict(angle=angle, gap_angle=gap_angle,
                                                gap_width=ring['gap'])
                    self._break_ring(ring)
                    continue
                # The ball can miss the rounded end at both sampled positions
                # while clipping it as the gap rotates between those samples.
                # Resolve that crossing as a collision, keeping the ball inside.
                self.x, self.y = previous_x, previous_y
                nx, ny = -math.cos(angle), -math.sin(angle)
                if 0 < difference < ring['gap']/2:
                    end = gap_angle + math.copysign(ring['gap']/2, offset)
                    dx = math.cos(angle)-math.cos(end)
                    dy = math.sin(angle)-math.sin(end)
                    separation = math.hypot(dx, dy)
                    nx, ny = dx/separation, dy/separation
                inward = self.vx*nx+self.vy*ny
                if inward < 0:
                    self.vx -= 2*inward*nx
                    self.vy -= 2*inward*ny
                break
        if not self.rings:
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
        # Natural runs through aligned openings can reveal several layers quickly.
        recent = sum(self.time-t < .25 for t in self.recent_escapes)
        response = .35 if recent >= 4 else .8
        if self.camera_target_radius < self.camera_radius:
            response = 1.0
        self.camera_radius += (self.camera_target_radius-self.camera_radius)*(1-math.exp(-dt/response))

    def _break_ring(self, ring):
        self.rings.remove(ring)
        self.shatter(ring)
        self.particles = self.particles[-1800:]
        self.events.append(dict(time=round(self.time, 3), remaining=self.remaining,
                                destroyed=1, gap_crossing=ring['gap_crossing']))
        self.recent_escapes.append(self.time)
        frontier = self.rings[0]['radius'] if self.rings else ring['radius']
        self.camera_target_radius = frontier+28

    def shatter(self, ring):
        for i in range(20):
            angle = ring['angle']+ring['gap']/2+(TAU-ring['gap'])*i/20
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
        cx, cy = self.width/2, self.height/2
        # Composite actual transparency, before drawing rings and the ball.
        counter = Image.new('RGBA', im.size, (0, 0, 0, 0))
        ImageDraw.Draw(counter).text((cx*scale, cy*scale), str(self.remaining),
                                    font=self.counter_font, anchor='mm', fill=(235, 243, 255, 65))
        im = Image.alpha_composite(im.convert('RGBA'), counter).convert('RGB')
        draw = ImageDraw.Draw(im)
        zoom = self.camera_zoom
        def point(x, y): return ((cx+x*zoom)*scale, (cy+y*zoom)*scale)
        for ring in reversed(self.rings):
            r = ring['radius']
            stroke_radius = r+ring['thickness']/2
            box = (*point(-stroke_radius, -stroke_radius), *point(stroke_radius, stroke_radius))
            a = math.degrees(ring['angle']+ring['gap']/2)
            b = a+math.degrees(TAU-ring['gap'])
            draw.arc(box, a, b, fill=ring['color'], width=max(1, round(ring['thickness']*scale*zoom)))
            for angle in (ring['angle']-ring['gap']/2, ring['angle']+ring['gap']/2):
                x, y = math.cos(angle)*r, math.sin(angle)*r
                dot = ring['thickness']/2
                draw.ellipse((*point(x-dot, y-dot), *point(x+dot, y+dot)), fill=ring['color'])
        for p in self.particles:
            color = tuple(round(c*min(1, p['life']/.5)) for c in p['color'])
            dx, dy = math.cos(p['angle'])*3, math.sin(p['angle'])*3
            draw.line([point(p['x']-dx, p['y']-dy), point(p['x']+dx, p['y']+dy)], fill=color, width=max(1, round(1.5*scale*zoom)))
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
    parser.add_argument('--style',choices=('rings','infection'),default='rings')
    args = parser.parse_args()
    if not math.isfinite(args.duration) or not 0 < args.duration <= 600 or not 768 <= args.height <= 1918 or args.height % 2:
        parser.error('Invalid animation duration or height')
    if args.style == 'infection':
        from infection_ball import Infection
        scene = Infection(args.seed)
    else:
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
