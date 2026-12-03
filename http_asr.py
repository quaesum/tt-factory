"""Audio-only chunked HTTP ASR with bounded multipart upload memory."""
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import tempfile
from urllib.parse import urlsplit


def post_audio(url,fields,audio: Path,*,api_key='',timeout=1800):
    u=urlsplit(url)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:raise ValueError('Неверный ASR URL')
    boundary='tt-'+secrets.token_hex(12)
    head=b''
    for key,value in fields.items():
        head+=f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
    head+=f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n'.encode()
    tail=f'\r\n--{boundary}--\r\n'.encode()
    cls=http.client.HTTPSConnection if u.scheme=='https' else http.client.HTTPConnection
    conn=cls(u.hostname,u.port,timeout=timeout)
    try:
        conn.putrequest('POST',(u.path or '/')+('?' + u.query if u.query else ''))
        conn.putheader('Content-Type','multipart/form-data; boundary='+boundary)
        conn.putheader('Content-Length',str(len(head)+audio.stat().st_size+len(tail)))
        if api_key:conn.putheader('Authorization','Bearer '+api_key)
        conn.endheaders();conn.send(head)
        with audio.open('rb') as stream:
            for chunk in iter(lambda:stream.read(65536),b''):conn.send(chunk)
        conn.send(tail);response=conn.getresponse()
        if response.status>=300:raise RuntimeError(f'ASR HTTP {response.status}; проверьте endpoint, ключ и формат')
        blob=response.read(16*1024*1024+1)
        if len(blob)>16*1024*1024:raise ValueError('Слишком большой ответ ASR')
        return json.loads(blob)
    finally:conn.close()


def transcribe_source_http(settings,payload,run,tmp_root: Path,*,send=post_audio):
    source=payload['audio'];info=json.loads(run(['ffprobe','-v','error','-show_entries','format=duration','-of','json',source]))
    duration=float(info['format']['duration'])
    if not math.isfinite(duration) or not 0<duration<=86400:raise ValueError('Неверная длительность исходника')
    tmp_root=Path(tmp_root);tmp_root.mkdir(parents=True,exist_ok=True)
    aid=payload.get('source_asset_id','request')
    if not isinstance(aid,str) or not aid.isalnum():raise ValueError('Неверный идентификатор источника')
    fields={'model':settings['asr_model'],'language':payload.get('language','ru'),'response_format':'verbose_json','timestamp_granularities[]':'word'}
    result={'text':'','words':[],'segments':[]};texts=[]
    with tempfile.TemporaryDirectory(prefix='asr-'+aid+'-',dir=tmp_root) as folder:
        for offset in range(0,math.ceil(duration),600):
            audio=Path(folder)/'audio.mp3'
            run(['ffmpeg','-y','-ss',str(offset),'-i',source,'-t',str(min(600,duration-offset)),'-map','0:a:0','-vn','-ac','1','-ar','16000','-c:a','libmp3lame','-b:a','64k',str(audio)])
            reply=send(settings['asr_url'],fields,audio,api_key=os.environ.get('ASR_API_KEY',''),timeout=1800)
            if not isinstance(reply,dict) or not isinstance(reply.get('words'),list):raise ValueError('HTTP ASR не вернул word timestamps')
            words=[]
            for word in reply['words']:
                a,b=float(word['start']),float(word['end'])
                if not math.isfinite(a+b) or not 0<=a<b<=min(600,duration-offset)+1:raise ValueError('Неверные таймкоды HTTP ASR')
                words.append({'word':str(word['word']),'start':a+offset,'end':min(b+offset,duration)})
            text=str(reply.get('text','')).strip();texts.append(text);result['words'].extend(words)
            if words:result['segments'].append({'start':words[0]['start'],'end':words[-1]['end'],'text':text or ' '.join(w['word'] for w in words)})
    result['text']=' '.join(texts);return result
