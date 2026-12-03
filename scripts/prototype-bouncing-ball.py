#!/usr/bin/env python3
"""Throwaway visual prototype. Not connected to the Smart Clips renderer.

python3 scripts/prototype-bouncing-ball.py --output export/ball-preview/a.mp4
Add --source path/to/video.mp4 --start 30 for a 9:16 split-screen sample.
Only Pillow and FFmpeg are needed; every run gets a fresh random seed.
"""
import argparse
import colorsys
from collections import deque
import json
import math
from pathlib import Path
import random
import secrets
import subprocess

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bouncing_ball import Scene

TAU = math.tau
ROOT = Path(__file__).resolve().parents[1]



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--duration', type=float, default=24)
    parser.add_argument('--fps', type=int, default=60)
    parser.add_argument('--seed', type=int, default=None)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--start', type=float, default=0)
    args = parser.parse_args()
    if not math.isfinite(args.duration) or not 0 < args.duration <= 600 or not 1 <= args.fps <= 120:
        parser.error('duration: (0, 600], fps: [1, 120]')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    seed = args.seed if args.seed is not None else secrets.randbits(64)
    scene = Scene(seed)
    ffmpeg = str(ROOT/'tools/bin/ffmpeg') if (ROOT/'tools/bin/ffmpeg').exists() else 'ffmpeg'
    bottom = args.output.with_name(args.output.stem+'-animation.mp4') if args.source else args.output
    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo',
           '-pix_fmt', 'rgb24', '-s', '540x480', '-r', str(args.fps), '-i', '-',
           '-vf', 'scale=1080:960', '-an', '-c:v', 'libx264', '-preset', 'veryfast',
           '-threads', '2', '-crf', '19', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(bottom)]
    frames = math.ceil(args.duration*args.fps)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
        try:
            for index in range(frames):
                for _ in range(8):
                    scene.step(1/args.fps/8)
                frame = scene.frame()
                encoder.stdin.write(frame.tobytes())
                if index == args.fps*2:
                    frame.save(args.output.with_suffix('.jpg'))
                if index % (args.fps*6) == 0:
                    print(f'{index/args.fps:.0f}/{args.duration:g}s; escaped rings: {len(scene.events)}', flush=True)
        finally:
            encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError('Animation encoding failed')
    if args.source:
        subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-ss', str(args.start),
                        '-i', str(args.source), '-i', str(bottom), '-filter_complex',
                        '[0:v]setpts=PTS-STARTPTS,scale=1080:960:force_original_aspect_ratio=decrease,'
                        'pad=1080:960:(ow-iw)/2:(oh-ih)/2,setsar=1[top];'
                        '[top][1:v]vstack=inputs=2[v]', '-map', '[v]', '-map', '0:a:0?',
                        '-t', str(args.duration), '-r', str(args.fps), '-c:v', 'libx264',
                        '-threads', '2', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p',
                        '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', str(args.output)], check=True)
    metadata = dict(prototype=True, seed=seed, duration=frames/args.fps, fps=args.fps,
                    levels=scene.levels, escapes=scene.events)
    args.output.with_suffix('.json').write_text(json.dumps(metadata, indent=2)+'\n')
    print(f'Saved {args.output}; {len(scene.events)} escapes; seed={seed}', flush=True)


if __name__ == '__main__':
    main()
