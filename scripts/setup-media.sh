#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p tools/bin
npm install --prefix tools --no-audit --no-fund --ignore-scripts @ffmpeg-installer/linux-x64@4.1.0 @ffprobe-installer/linux-x64@5.2.0
ln -sf ../node_modules/@ffmpeg-installer/linux-x64/ffmpeg tools/bin/ffmpeg
ln -sf ../node_modules/@ffprobe-installer/linux-x64/ffprobe tools/bin/ffprobe
chmod +x tools/node_modules/@ffmpeg-installer/linux-x64/ffmpeg tools/node_modules/@ffprobe-installer/linux-x64/ffprobe
python3 -m venv tools/downloader
tools/downloader/bin/python -m pip install 'yt-dlp[default]'
ln -sf ../downloader/bin/yt-dlp tools/bin/yt-dlp
tools/bin/ffmpeg -version | head -n 1
tools/bin/ffprobe -version | head -n 1
tools/bin/yt-dlp --version
