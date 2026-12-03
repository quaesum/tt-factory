"""Precise source-audio trims and word highlighting through FFmpeg/libass."""
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def slice_words(words: list[dict],start: float,end: float) -> list[dict]:
    result=[]
    for word in words:
        a,b=word.get('start'),word.get('end')
        if type(a) not in (int,float) or type(b) not in (int,float) or not math.isfinite(a+b) or b<=a: continue
        if b<=start or a>=end: continue
        result.append({'word':str(word['word']),'start':round(max(a,start)-start,6),'end':round(min(b,end)-start,6)})
    return result


def ass_time(seconds):
    ticks=round(seconds*100); return f'{ticks//360000}:{ticks//6000%60:02}:{ticks//100%60:02}.{ticks%100:02}'


def escape_ass(text):
    return str(text).replace('\\','＼').replace('{','｛').replace('}','｝').replace('\r',' ').replace('\n',' ')


def clip_subtitles(words: list[dict],target: Path,highlight: bool=True, margin_v: int=380):
    if not words: raise ValueError('Нет временных меток слов для субтитров')
    lines=['[Script Info]','ScriptType: v4.00+','PlayResX: 1080','PlayResY: 1920','WrapStyle: 0','',
        '[V4+ Styles]','Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        f'Style: Default,DejaVu Sans,64,&H0000FFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,4,1,2,100,100,{margin_v},1','',
        '[Events]','Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    groups=[]; group=[]
    for w in words:
        if group and (len(group)>=6 or len(' '.join(x['word'] for x in group+[w]))>48 or w['start']-group[-1]['end']>.8):
            groups.append(group); group=[]
        group.append(w)
    if group: groups.append(group)
    for group in groups:
        # Per-word events preserve absolute gaps; \k marks the active word only.
        if highlight:
            bounds=sorted({w['start'] for w in group}|{w['end'] for w in group})
            for a,b in zip(bounds,bounds[1:]):
                if b<=a: continue
                text=' '.join(('{\\c&H00FFFF&\\k%d}'%max(1,round((b-a)*100)) if w['start']<=a<w['end'] else '{\\c&HFFFFFF&}')+escape_ass(w['word']) for w in group)
                lines.append(f'Dialogue: 0,{ass_time(a)},{ass_time(b)},Default,,0,0,0,,{text}')
        else:
            text=' '.join(escape_ass(w['word']) for w in group)
            lines.append(f'Dialogue: 0,{ass_time(group[0]["start"])},{ass_time(group[-1]["end"])},Default,,0,0,0,,{text}')
    target.write_text('\n'.join(lines)+'\n',encoding='utf-8')


def probe_video(path):
    p=subprocess.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],capture_output=True,timeout=30)
    if p.returncode: raise ValueError('Не удалось проверить видеодорожки')
    return json.loads(p.stdout)


def filter_path(path):
    # libavfilter quoted value; escape grammar metacharacters at both parsing levels.
    return str(path).replace('\\','\\\\').replace(':','\\:').replace("'","'\\\\''").replace('[','\\[').replace(']','\\]').replace(',','\\,').replace(';','\\;')


def split_top_height(video):
    width,height=int(video['width']),int(video['height'])
    sar=video.get('sample_aspect_ratio','1:1')
    try:
        a,b=map(int,sar.split(':'))
        aspect=a/b if a>0 and b>0 else 1
    except (ValueError, ZeroDivisionError, AttributeError):
        aspect=1
    return max(2,min(960,round(1080*height/(width*aspect)/2)*2))


def render_clip(source: Path,candidate: dict,words: list[dict],output: Path,crop: dict,run):
    sliced=slice_words(words,candidate['start'],candidate['end'])
    subtitles=crop.get('subtitles',True);ball=crop.get('bouncing_ball',True)
    if subtitles and not sliced: raise ValueError('Нет временных меток слов в выбранном клипе')
    if not source.is_file(): raise ValueError('Исходник удалён. Скачайте его заново для монтажа')
    output.parent.mkdir(parents=True,exist_ok=True)
    captions=output.with_suffix('.ass'); temporary=output.with_suffix('.tmp.mp4')
    length=candidate['end']-candidate['start']
    info=probe_video(source)
    video=next(x for x in info['streams'] if x['codec_type']=='video')
    top_height=split_top_height(video) if ball else 1920
    bottom_height=1920-top_height
    if subtitles:clip_subtitles(sliced,captions,margin_v=bottom_height+60 if ball else 380)
    # Full source frame, including any embedded letterbox. No vertical padding.
    vf=(f'[0:v]setpts=PTS-STARTPTS,scale=iw*sar:ih,setsar=1,scale=1080:{top_height}:force_original_aspect_ratio=decrease,'
        f'pad=1080:{top_height}:(ow-iw)/2:0,setsar=1,fps=30[top];'
        '[1:v]setpts=PTS-STARTPTS,setsar=1[bottom];'
        '[top][bottom]vstack=inputs=2:shortest=1')
    if not ball:
        vf='[0:v]setpts=PTS-STARTPTS,'+crop.get('filter','scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920')+',setsar=1,fps=30'
    if subtitles:vf+=",ass='"+filter_path(captions)+"'"
    vf+='[v]' 
    seed=int(hashlib.sha256(str(candidate['id']).encode()).hexdigest()[:16],16)
    try:
        with tempfile.TemporaryDirectory(prefix='smart-clips-ball-') as folder:
            animation=Path(folder)/'ball.mp4'
            if ball:run([sys.executable,str(Path(__file__).with_name('bouncing_ball.py')),
                 '--output',str(animation),'--duration',str(length),'--height',str(bottom_height),'--seed',str(seed)])
            run(['ffmpeg','-y','-ss',str(candidate['start']),'-i',str(source)]+(['-i',str(animation)] if ball else [])+['-t',str(length),
                 '-filter_complex_threads','1','-filter_complex',vf,'-map','[v]','-map','0:a:0',
                 '-af','asetpts=PTS-STARTPTS','-r','30','-c:v','libx264','-preset','veryfast','-threads','2','-crf','22','-pix_fmt','yuv420p',
                 '-c:a','aac','-b:a','192k','-movflags','+faststart',str(temporary)])
        info=probe_video(temporary); streams=info['streams']
        video=next(x for x in streams if x['codec_type']=='video')
        if (video['width'],video['height'])!=(1080,1920) or not any(x['codec_type']=='audio' for x in streams): raise ValueError('Неверные дорожки готового клипа')
        if abs(float(info['format']['duration'])-length)>.5: raise ValueError('Границы готового клипа не совпали с выбранными')
        temporary.replace(output)
        if not subtitles:captions.unlink(missing_ok=True)
    except Exception:
        temporary.unlink(missing_ok=True); raise
    return {'id':candidate['id'],'video':output.name,'subtitles':captions.name if subtitles else None,'duration':length,'crop_mode':crop.get('mode','center') if not ball else 'split_ball','layout':'bouncing_ball' if ball else 'full_frame','top_height':top_height}


def clip_fingerprint(source_fingerprint,candidate,words,crop):
    return hashlib.sha256(json.dumps([source_fingerprint,candidate['start'],candidate['end'],words,crop,'render-v3-options'],sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def crop_trajectory(detections: list[dict],width: int,height: int,fps: float) -> dict:
    if width<=0 or height<=0: raise ValueError('Неверный размер исходника')
    cw=min(width,height*9/16); ch=min(height,width*16/9)
    if not detections or not any(d.get('faces') for d in detections):
        return {'mode':'center','trajectory':[],'warnings':['Лицо не найдено: центральное кадрирование']}
    previous=None; center=width/2; last_seen=None; last_time=0; trajectory=[]; warnings=[]
    for item in sorted(detections,key=lambda d:d['time']):
        t=float(item['time']); faces=item.get('faces',[]); target=center
        if faces:
            face=max(faces,key=lambda r:r[2]*r[3]) if previous is None else min(faces,key=lambda r:abs((r[0]+r[2]/2)-previous))
            target=face[0]+face[2]/2;previous=target;last_seen=t
        elif last_seen is None or t-last_seen>=2:
            target=width/2;warnings=['Лицо потеряно: плавный возврат к центру']
        if not trajectory: center=target
        else:
            step=width*.1*max(0,t-last_time);center+=max(-step,min(step,target-center))
        x=max(0,min(width-cw,center-cw/2));trajectory.append({'time':t,'x':round(x,3)});last_time=t
    expr=str(trajectory[0]['x'])
    for a,b in zip(trajectory,trajectory[1:]):
        delta=b['x']-a['x'];dt=b['time']-a['time']
        if abs(delta)>.001 and dt>0: expr+=f'+({delta:.3f})*min(max((t-{a["time"]:.3f})/{dt:.3f},0),1)'
    return {'mode':'face','width':cw,'height':ch,'trajectory':trajectory,'warnings':warnings,
            'filter':f"crop={int(cw)//2*2}:{int(ch)//2*2}:x='{expr}':y={(height-ch)/2:.3f},scale=1080:1920"}
