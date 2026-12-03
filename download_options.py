"""yt-dlp options compatible with the bundled FFmpeg and YouTube JS solver."""
from pathlib import Path
import shutil


def download_arguments(target: Path,category: str) -> list[str]:
    args=['yt-dlp','--remote-components','ejs:github','--no-playlist','--max-filesize','2G','--socket-timeout','30',
          '--restrict-filenames','--newline','--no-colors','--progress','--progress-template','download:TT_PROGRESS:%(progress)j']
    # Deno is enabled by yt-dlp; explicitly opt in to the installed Node fallback.
    if not shutil.which('deno'):
        node=shutil.which('node')
        if node:args+=['--js-runtimes','node:'+node]
    ffmpeg=shutil.which('ffmpeg')
    if ffmpeg:args+=['--ffmpeg-location',str(Path(ffmpeg).parent)]
    if category=='clips':
        # Prefer H264/AAC for browser playback. If unavailable, retain the video
        # and encode audio to AAC: the bundled 2018 muxer rejects Opus in MP4.
        fmt='bv[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]/b[vcodec^=avc1][acodec^=mp4a]/bv*+ba/b'
        args+=['-f',fmt,'--merge-output-format','mp4','--postprocessor-args','Merger+ffmpeg_o:-c:a aac -b:a 128k']
    else:args+=['-f','bv[ext=mp4]/bv','--merge-output-format','mp4']
    return args+['-o',str(target)]


def cleanup_download(target: Path):
    # Random, per-job stem; never touch other downloads or follow symlinks.
    for path in target.parent.glob(target.stem+'.*'):
        if path.is_file() or path.is_symlink():path.unlink(missing_ok=True)
