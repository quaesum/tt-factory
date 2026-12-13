"""Independent Smart Clips data and transcript selection (no ML imports)."""
from contextlib import contextmanager
import copy
import json
import math
from pathlib import Path
import secrets
import sqlite3
import time


def finite(value):
    if type(value) not in (int,float) or not math.isfinite(value): raise ValueError('Нужны конечные числовые таймкоды')
    return float(value)


def clip_options(body):
    options={'max_candidates':5,'auto_select':False,'bouncing_ball':True,'subtitles':True,'ball_style':'rings'}
    options.update({k:body[k] for k in options if k in body})
    if type(options['max_candidates']) is not int or not 1<=options['max_candidates']<=20: raise ValueError('Нужно от 1 до 20 клипов')
    if type(options['auto_select']) is not bool: raise ValueError('auto_select должен быть boolean')
    for key in ('bouncing_ball','subtitles'):
        if type(options[key]) is not bool:raise ValueError('Настройки монтажа должны быть boolean')
    if options['ball_style'] not in ('rings','infection'):raise ValueError('Неизвестный вид анимации')
    return options


class ClipStore:
    def __init__(self,data_dir: Path):
        self.data=Path(data_dir); self.data.mkdir(parents=True,exist_ok=True); (self.data/'media').mkdir(exist_ok=True)
        with self.db() as c:
            for table in ('clip_workflows','assets','workflows','transfers','source_deletions'):
                c.execute(f'CREATE TABLE IF NOT EXISTS {table}(id TEXT PRIMARY KEY, body TEXT NOT NULL)')
    @contextmanager
    def db(self):
        c=sqlite3.connect(self.data/'studio.sqlite3',timeout=30); c.row_factory=sqlite3.Row
        try:
            with c: yield c
        finally: c.close()
    def list(self):
        with self.db() as c: return [json.loads(r['body']) for r in c.execute('SELECT body FROM clip_workflows ORDER BY rowid DESC')]
    def load(self,wid):
        with self.db() as c: row=c.execute('SELECT body FROM clip_workflows WHERE id=?',(wid,)).fetchone()
        if not row: raise ValueError('Smart Clips workflow не найден')
        w=json.loads(row['body'])
        if w.get('deleting'):raise ValueError('Удаление workflow не завершено. Повторите удаление.')
        return w
    def save(self,w):
        w['updated']=time.time()
        with self.db() as c: c.execute('INSERT OR REPLACE INTO clip_workflows VALUES (?,?)',(w['id'],json.dumps(w,ensure_ascii=False,allow_nan=False)))
        return w
    def asset(self,aid):
        with self.db() as c: row=c.execute('SELECT body FROM assets WHERE id=?',(aid,)).fetchone()
        if not row: raise ValueError('Исходное видео не найдено')
        return json.loads(row['body'])
    def save_asset(self,a):
        with self.db() as c: c.execute('INSERT OR REPLACE INTO assets VALUES (?,?)',(a['id'],json.dumps(a,ensure_ascii=False,allow_nan=False)))
    def media_path(self,name):
        if not isinstance(name,str) or Path(name).name!=name or name.startswith('.'): raise ValueError('Неверное имя медиафайла')
        path=self.data/'media'/name
        if path.is_symlink(): raise ValueError('Символическая ссылка вместо медиафайла')
        return path
    def create(self,body):
        a=self.asset(body.get('asset_id')); options=clip_options(body)
        provider=body.get('analysis_provider','local')
        if provider not in ('local','chatgpt'):raise ValueError('Неизвестный генератор предложений')
        if a.get('file_state') in ('deleting','restoring'): raise ValueError('Исходник удаляется')
        w=dict(id=secrets.token_hex(8),title=str(body.get('title') or a.get('name','Нарезки'))[:200],
            source_asset_id=a['id'],source_url=a.get('source_url',''),source_author=str(body.get('source_author') or a.get('source_author',''))[:200],
            source_duration=finite(a['duration']),language=str(body.get('language','ru'))[:20],options=options,analysis_provider=provider,
            status='new',stage='',error='',running=False,transcript=None,candidates=[],selected=[],outputs=[],events=[],artifacts=[],created=time.time())
        return self.save(w)
    def recover(self):
        for w in self.list():
            if w.get('running'):
                w.update(running=False,status='interrupted',error='Обработка прервана перезапуском. Продолжите этап вручную.'); self.save(w)


def transcript_windows(segments: list[dict],limit: int=6000) -> list[dict]:
    chunks=[]
    for seg in segments:
        text=str(seg.get('text','')).strip()
        # Preserve actual global bounds when a single segment exceeds the context budget.
        for offset in range(0,len(text),min(1000,max(1,limit//4))):
            chunks.append({'start':seg['start'],'end':seg['end'],'text':text[offset:offset+min(1000,max(1,limit//4))]})
    windows=[]; group=[]
    encode=lambda x:json.dumps(x,ensure_ascii=False,separators=(',',':'))
    for chunk in chunks:
        if len(encode(group+[chunk]))>limit:
            if not group: raise ValueError('Сегмент не помещается в окно LLM')
            windows.append({'content':encode(group),'start':min(x['start'] for x in group),'end':max(x['end'] for x in group)})
            group=group[-3:] if len(group)>3 else group[-1:] if len(group)>1 else []
            if len(encode(group+[chunk]))>limit: group=[]
        group.append(chunk)
    if group: windows.append({'content':encode(group),'start':min(x['start'] for x in group),'end':max(x['end'] for x in group)})
    return windows


def validate_candidates(items: list[dict],source_duration: float,options: dict) -> list[dict]:
    options=clip_options(options)
    if not isinstance(items,list) or not items: raise ValueError('Модель не предложила моменты')
    out=[]
    for item in items:
        if not isinstance(item,dict): raise ValueError('Неверное предложение LLM')
        start,end=finite(item.get('start')),finite(item.get('end'))
        if not 0<=start<end<=finite(source_duration): raise ValueError('Границы клипа выходят за пределы исходника')
        score=finite(item.get('score',0))
        if not 0<=score<=10: raise ValueError('Оценка момента должна быть от 0 до 10')
        fields={key:str(item.get(key,''))[:limit] for key,limit in (('title',200),('hook',500),('reason',1000),('caption',400))}
        if not fields['caption']:fields.pop('caption')
        if not fields['title'].strip(): raise ValueError('Нет заголовка клипа')
        candidate = dict(id=secrets.token_hex(8),start=start,end=end,score=score,selected=False,**fields)
        if 'segments' in item:
            segments = item['segments']
            if not isinstance(segments, list) or not 1 <= len(segments) <= 20:
                raise ValueError('Неверный список фрагментов склейки')
            validated, previous = [], start
            for segment in segments:
                if not isinstance(segment, dict) or set(segment) != {'start', 'end'}:
                    raise ValueError('Неверные границы фрагмента')
                a, b = finite(segment.get('start')), finite(segment.get('end'))
                if not start <= a < b <= end or a < previous:
                    raise ValueError('Фрагменты склейки должны идти по порядку без пересечений')
                validated.append({'start': a, 'end': b})
                previous = b
            if validated[0]['start'] != start or validated[-1]['end'] != end:
                raise ValueError('Границы склейки не совпадают с её фрагментами')
            candidate['segments'] = validated
        out.append(candidate)
    return out


def overlap(a, b):
    left = a.get('segments') or [a]
    right = b.get('segments') or [b]
    intersection = sum(max(0, min(x['end'], y['end']) - max(x['start'], y['start'])) for x in left for y in right)
    return intersection / min(sum(x['end'] - x['start'] for x in left), sum(x['end'] - x['start'] for x in right))


def auto_select_candidates(items,max_candidates):
    selected=[]
    for c in sorted(items,key=lambda x:-x['score']):
        if all(overlap(c,old)<=.5 for old in selected): selected.append(copy.deepcopy(c))
        if len(selected)>=max_candidates: break
    return selected


def validate_speech_interval(candidate,words):
    for segment in candidate.get('segments') or [candidate]:
        if words and not any(finite(w['end']) > segment['start'] and finite(w['start']) < segment['end'] for w in words):
            raise ValueError('Выбранный интервал не содержит распознанной речи')


def clip_hashtags(title,author=''):
    """Small, deterministic tag set from the clip title and known source author."""
    import re
    tags=['нарезки','моменты']
    author_tag=re.sub(r'[^\w]','',str(author),flags=re.UNICODE).strip('_')[:40]
    if author_tag and not author_tag.isdigit():tags.append(author_tag)
    theme=str(title).casefold().replace('ё','е')
    for pattern,tag in (
        (r'\bх[эе]ллоуин\w*','хэллоуин'),
        (r'\bнью[\s-]*йорк\w*','ньюйорк'),
        (r'\bтелефон\w*','телефон'),
        (r'\bчернобыл\w*','чернобыль'),
        (r'\bбаскетбол\w*','баскетбол'),
        (r'\bхокке\w*','хоккей'),
        (r'\bgta\s*6\b','GTA6'),
        (r'\bстример\w*','стримеры'),
    ):
        if re.search(pattern,theme):tags.append(tag)
    unique=list(dict((tag.casefold(),tag) for tag in tags).values())
    return ' '.join('#'+tag for tag in unique[:5])


def clip_description_text(w):
    """Use the saved selection, including its order and manually edited bounds."""
    clips=w.get('selected') or w.get('outputs',[])
    texts=[]
    for index,clip in enumerate(clips,1):
        title=clip.get('title',w['title'])
        lines=[f'{index}. {clip.get("caption") or title}',clip_hashtags(title,w.get('source_author',''))]
        if w.get('source_author'):lines.append('Автор: '+w['source_author'])
        if w.get('source_url'):lines.append('Источник: '+w['source_url'])
        ranges=clip.get('segments') or [clip]
        lines.append('Фрагменты: ' + '; '.join(f'{r.get("start",0):g}–{r.get("end",0):g} с' for r in ranges) if clip.get('segments') else f'Фрагмент: {clip.get("start",0):g}–{clip.get("end",0):g} с')
        texts.append('\n'.join(lines))
    return '\n\n'.join(texts)+'\n'


def write_clip_descriptions(w,folder):
    from clip_sources import safe_path
    target=safe_path(folder,folder/'descriptions.txt')
    temporary=safe_path(folder,folder/'descriptions.tmp.txt')
    temporary.write_text(clip_description_text(w),encoding='utf-8')
    temporary.replace(target)
    return target


def select_clips(w: dict,items: list[dict]) -> dict:
    if not isinstance(items,list) or len(items)>20: raise ValueError('Неверный список клипов')
    by_id={c['id']:c for c in w['candidates']}; selected=[]; seen=set()
    for item in items:
        cid=item.get('id')
        if cid not in by_id or cid in seen: raise ValueError('Выберите существующие уникальные моменты')
        seen.add(cid); c=by_id[cid] | {'start':finite(item.get('start')),'end':finite(item.get('end'))}
        if 'segments' in item:
            c['segments'] = item['segments']
        c = validate_candidates([c],w['source_duration'],w['options'])[0] | {'id': cid}
        validate_speech_interval(c,(w.get('transcript') or {}).get('words',[])); selected.append(c)
    old={c['id']:c for c in w.get('selected',[])}
    same={c['id'] for c in selected if c==old.get(c['id'])}
    w['outputs']=[o for o in w.get('outputs',[]) if o['id'] in same]
    w['selected']=selected; w['status']='selected' if selected else 'awaiting_selection'; return w


def transcribe_source(w,manager,source):
    if not Path(source).is_file(): raise ValueError('Исходник удалён. Скачайте его заново для распознавания')
    with manager.lease('asr','transcribe') as lease:
        result=lease.invoke({'audio':str(source),'language':w['language'],'source_asset_id':w['source_asset_id']})
    if not isinstance(result,dict) or not result.get('words') or not result.get('segments'):
        raise ValueError('ASR не вернул слова и временные метки. Проверьте наличие речи в исходнике')
    w['transcript']=result; w['analysis_stale']=False; return result


def suggest_clips(w,manager,source_duration,*,on_update=None,restart=False):
    import hashlib
    from runtime_redact import sanitized_error
    transcript=w.get('transcript')
    if not transcript or w.get('analysis_stale'): raise ValueError('Сначала распознайте исходник')
    options=w['options'];windows=transcript_windows(transcript['segments'])
    if not windows:raise ValueError('Расшифровка не содержит сегментов для анализа')
    signature=hashlib.sha256(json.dumps([windows,options,source_duration,getattr(manager,'analysis_identity',None),'suggest-v5-semantic-cuts'],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    checkpoint=w.get('suggestion_checkpoint') or {}
    if restart or checkpoint.get('signature')!=signature or type(checkpoint.get('completed')) is not int or not 0<=checkpoint['completed']<=len(windows):
        checkpoint={'signature':signature,'completed':0,'candidates':[]}
    w['suggestion_checkpoint']=checkpoint
    candidates=list(checkpoint.get('candidates',[]))
    def visible():
        unique=[]
        for candidate in sorted(candidates,key=lambda x:-x['score']):
            if all(overlap(candidate,old)<.8 for old in unique):unique.append(candidate)
        return unique[:options['max_candidates']*3]
    def save():
        if on_update is not None:on_update(w)
    if checkpoint['completed']==len(windows) and (w.get('analysis_progress') or {}).get('state')=='completed' and not restart:
        return w['candidates']
    w['candidates']=visible();w['selected']=[];w['outputs']=[]
    progress={'completed':checkpoint['completed'],'total':len(windows),'current':None,'found':len(w['candidates']),'state':'waiting','request_started_at':None,'rejected':0}
    w['analysis_progress']=progress
    try:
        for index in range(checkpoint['completed'],len(windows)):
            window=windows[index]
            progress.update(current=index+1,state='waiting',source_start=window['start'],source_end=window['end'],request_started_at=None)
            save()
            from clip_suggestions import build_clip_catalog,suggestion_payload,resolve_catalog_candidate
            catalog=build_clip_catalog(transcript,window,options)
            if catalog['spans']:
                payload=suggestion_payload(catalog,options['max_candidates'],getattr(manager,'suggestion_format','schema'))
                with manager.lease('llm','chat') as lease:
                    progress.update(state='analyzing',request_started_at=time.time(),input_characters=sum(len(m['content']) for m in payload['messages']),output_token_limit=payload['max_tokens']);save()
                    response=lease.invoke(payload)
                progress['request_seconds']=round(time.time()-progress['request_started_at'],2)
                usage=response.get('usage',{})
                if isinstance(usage,dict):progress['usage']={key:usage[key] for key in ('prompt_tokens','completion_tokens','total_tokens') if key in usage}
                try:
                    choice=response['choices'][0]
                    if choice.get('finish_reason')=='length':raise ValueError('LLM исчерпала лимит ответа. Сохранённые предложения не потеряны.')
                    text=choice['message']['content'].strip()
                    if text.startswith('```'):text=text.split('\n',1)[1].rsplit('```',1)[0]
                    items=json.loads(text)['candidates']
                    if not isinstance(items,list):raise ValueError('Поле candidates должно быть массивом')
                    valid=[];reasons=[]
                    for item in items:
                        try:
                            if not isinstance(item,dict):raise ValueError('Неверный формат предложения')
                            item = resolve_catalog_candidate(item, catalog)
                            if str(item.get('title','')).strip().casefold() in ('короткий заголовок','заголовок клипа','title','...'):
                                raise ValueError('Модель вернула шаблон вместо конкретного названия клипа')
                            candidate=validate_candidates([item],source_duration,options)[0]
                            if candidate['start']<window['start'] or candidate['end']>window['end']:
                                raise ValueError('LLM предложила границы вне текущего окна расшифровки')
                            validate_speech_interval(candidate,transcript.get('words',[]))
                            if not candidate['hook']:
                                candidate['hook']=' '.join(word['word'] for segment in candidate.get('segments') or [candidate] for word in transcript.get('words',[]) if word['end']>segment['start'] and word['start']<segment['end'])[:140]
                            valid.append(candidate)
                        except (ValueError,TypeError,KeyError) as exc:reasons.append(str(exc))
                    progress['rejected']+=len(reasons)
                    if items and not valid:raise ValueError('Все предложения фрагмента некорректны: '+reasons[0])
                    candidates.extend(valid)
                except (KeyError,TypeError,json.JSONDecodeError) as exc:raise ValueError('LLM вернула неверный JSON предложений') from exc
            checkpoint.update(completed=index+1,candidates=candidates)
            w['candidates']=visible()
            progress.update(completed=index+1,found=len(w['candidates']),state='between_windows')
            save()
        if not w['candidates']:raise ValueError('Не найдено законченных смешных и интересных моментов')
        w['selected']=auto_select_candidates(w['candidates'],options['max_candidates']) if options['auto_select'] else []
        w['status']='selected' if w['selected'] else 'awaiting_selection'
        progress.update(state='completed',current=None,request_started_at=None)
        save();return w['candidates']
    except Exception as exc:
        progress.update(state='failed',error=sanitized_error(exc))
        save();raise


def source_fingerprint(path):
    import hashlib
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()


class ClipController:
    def __init__(self,store: ClipStore,manager,media_path,export_dir: Path,run=None,admission_lock=None):
        self.store=store;self.manager=manager;self.media_path=media_path;self.export_dir=Path(export_dir)
        import threading
        self.admission_lock=admission_lock or threading.RLock()
        self.threads={};self.errors={};self.run_command=run;self.closed=False

    def start(self,wid,stage):
        import threading
        from clip_sources import SOURCE_LOCK,source_job
        if stage not in ('pipeline','transcribe','suggest','render','export'): raise ValueError('Неизвестный этап Smart Clips')
        with self.admission_lock,SOURCE_LOCK:
            if self.closed: raise ValueError('Smart Clips завершает работу')
            w=self.store.load(wid)
            if w.get('running') and wid not in self.errors: raise ValueError('Workflow уже выполняется')
            job=source_job(self.store,w['source_asset_id']);job.__enter__()
            try:
                w.update(running=True,stage=stage,error='',status='running');self.store.save(w);self.errors.pop(wid,None)
            except Exception:
                job.__exit__(None,None,None);raise
            def process():
                try:
                    self._run(w,stage)
                except Exception as exc:
                    w.update(status='failed',error=str(exc)[:700])
                finally:
                    with SOURCE_LOCK:
                        w['running']=False
                        w.pop('render_progress', None)
                        try:self.store.save(w)
                        except Exception:self.errors[wid]='Не удалось сохранить итог в SQLite. Повторите этап после восстановления доступа.'
                        finally:job.__exit__(None,None,None)
            t=threading.Thread(target=process,daemon=True,name='clip-'+wid);self.threads[wid]=t
            try:t.start()
            except Exception:
                w['running']=False
                try:self.store.save(w)
                finally:job.__exit__(None,None,None)
                raise
            return copy.deepcopy(w)

    def select(self,wid,items):
        from clip_sources import SOURCE_LOCK
        with SOURCE_LOCK:
            w=self.store.load(wid)
            if w.get('running'): raise ValueError('Дождитесь завершения обработки')
            if self.store.asset(w['source_asset_id']).get('file_state')=='deleting': raise ValueError('Исходник удаляется')
            select_clips(w,items);self.store.save(w)
            # Refresh an existing export immediately, before the next montage.
            from clip_sources import safe_path
            folder=safe_path(self.export_dir,self.export_dir/wid)
            if folder.is_dir():write_clip_descriptions(w,folder)
            return w

    def render_options(self,wid,body):
        from clip_sources import SOURCE_LOCK
        with SOURCE_LOCK:
            w=self.store.load(wid)
            if w.get('running'):raise ValueError('Дождитесь завершения обработки')
            changes={}
            for key in ('bouncing_ball','subtitles'):
                if key in body:
                    if type(body[key]) is not bool:raise ValueError('Настройки монтажа должны быть boolean')
                    changes[key]=body[key]
            if 'ball_style' in body:changes['ball_style']=body['ball_style']
            w['options']=clip_options(w.get('options',{}) | changes)
            return self.store.save(w)

    def _source(self,w):
        a=self.store.asset(w['source_asset_id'])
        if not a.get('file') or a.get('file_state') in ('deleted','deleting'): raise ValueError('Исходник удалён. Скачайте его заново')
        path=self.store.media_path(a['file'])
        if not path.is_file(): raise ValueError('Исходник отсутствует. Скачайте его заново')
        return a,path

    def _run(self,w,stage):
        if stage=='export': self.export(w['id']);w.update(self.store.load(w['id']));return
        if stage in ('transcribe','suggest','pipeline'):
            if not w.get('transcript') or w.get('analysis_stale') or stage=='transcribe':
                a,source=self._source(w);w['stage']='transcribe';self.store.save(w)
                transcribe_source(w,self.manager,source)
                w['candidates']=[];w['selected']=[];w['outputs']=[]
                w.pop('analysis_progress',None);w.pop('suggestion_checkpoint',None)
                w.pop('chat_analysis',None);w.pop('pending_analysis',None)
                a['fingerprint']=source_fingerprint(source);self.store.save_asset(a);self.store.save(w)
            if stage=='transcribe': w['status']='transcribed';return
            if w.get('analysis_provider')=='chatgpt':
                if w.get('pending_analysis'):raise ValueError('Сначала примените или отмените новые предложения')
                if stage=='suggest' or not w['candidates'] or (w.get('chat_analysis') or {}).get('status')=='waiting':
                    from clip_chat import ClipChatService
                    ClipChatService(self.store).prepare(w['id'],_workflow=w)
                    return
            analysis=w.get('analysis_progress') or {}
            if not w['candidates'] or stage=='suggest' or analysis and analysis.get('state')!='completed':
                restart=stage=='suggest' and (analysis.get('state')=='completed' or analysis.get('total') and analysis.get('completed',0)>=analysis['total'])
                w['stage']='suggest';self.store.save(w)
                suggest_clips(w,self.manager,w['source_duration'],on_update=self.store.save,restart=restart)
                self.store.save(w)
            if stage=='suggest' or not w['selected']:
                w['status']='selected' if w['selected'] else 'awaiting_selection';return
        if stage in ('render','pipeline'):
            if w.get('pending_analysis') or (w.get('chat_analysis') or {}).get('status')=='waiting':
                raise ValueError('Сначала завершите поиск и примените выбор')
            self._render(w,force=stage=='render')
            w['stage']='export'
            w.pop('render_progress', None)
            self.store.save(w)
            self.export(w['id']);w.update(self.store.load(w['id']))

    def _render(self,w,force=False):
        import clip_render
        a,source=self._source(w)
        if w.get('analysis_stale'): raise ValueError('Исходник изменился: сначала повторите распознавание')
        if not w['selected']: raise ValueError('Сначала выберите моменты для монтажа')
        words=(w.get('transcript') or {}).get('words',[])
        w['stage']='render'
        progress = {'completed': 0, 'total': len(w['selected'])}
        w['render_progress'] = progress
        for index, candidate in enumerate(w['selected']):
            progress.update(completed=index, title=candidate['title'])
            self.store.save(w)
            ball=w['options'].get('bouncing_ball',True)
            crop={'mode':'split_ball' if ball else 'center','warnings':[]}
            if not ball and 'cv' in self.manager.adapters:
                try:
                    with self.manager.lease('cv','track') as lease:
                        crop=lease.invoke({'source':str(source),'start':candidate['start'],'end':candidate['end']})
                except Exception:
                    crop={'mode':'center','warnings':['CV недоступен: центральное кадрирование']}
            crop.update(bouncing_ball=ball,subtitles=w['options'].get('subtitles',True),ball_style=w['options'].get('ball_style','rings'))
            sliced=clip_render.slice_candidate_words(words,candidate)
            fp=clip_render.clip_fingerprint(a.get('fingerprint') or source_fingerprint(source),candidate,sliced,crop)
            old=next((o for o in w['outputs'] if o['id']==candidate['id']),None)
            if not force and old and old.get('fingerprint')==fp and self.store.media_path(old['video']).is_file(): continue
            output=self.store.media_path(w['id']+'_'+candidate['id']+'.mp4')
            for p in (output,output.with_suffix('.ass'),output.with_suffix('.tmp.mp4')):
                if p.name not in w['artifacts']: w['artifacts'].append(p.name)
            self.store.save(w)
            def do_render():
                return clip_render.render_clip(source,candidate,words,output,crop,self.run_command)
            with self.manager.lease('ffmpeg','render') as lease: result=lease.invoke({'call':do_render})
            result.update(fingerprint=fp,render_revision=secrets.token_hex(8),title=candidate['title'],start=candidate['start'],end=candidate['end'],warnings=crop.get('warnings',[]))
            if candidate.get('segments'):result['segments']=candidate['segments']
            if candidate.get('caption'):result['caption']=candidate['caption']
            w['outputs']=[o for o in w['outputs'] if o['id']!=candidate['id']]+[result]
            progress.update(completed=index+1, title=None)
            self.store.save(w)
        by_id={o['id']:o for o in w['outputs']}
        w['outputs']=[by_id[c['id']] for c in w['selected']]
        w['status']='rendered'

    def export(self,wid):
        import os
        import shutil
        from clip_sources import safe_path
        w=self.store.load(wid)
        if not w['outputs']: raise ValueError('Нет готовых клипов для экспорта')
        folder=safe_path(self.export_dir,self.export_dir/wid);folder.mkdir(parents=True,exist_ok=True)
        expected={o['video'] for o in w['outputs']}
        for old in folder.glob('*.mp4'):
            if old.name not in expected:safe_path(folder,old).unlink()
        for index,out in enumerate(w['outputs'],1):
            source=self.store.media_path(out['video'])
            if not source.is_file(): raise ValueError('Готовый клип отсутствует')
            target=safe_path(folder,folder/out['video']);temporary=safe_path(folder,target.with_suffix('.tmp.mp4'))
            if not target.is_file() or source_fingerprint(source)!=source_fingerprint(target):
                shutil.copyfile(source,temporary);os.replace(temporary,target)
        write_clip_descriptions(w,folder)
        w.update(status='ready',export_path=str(folder));self.store.save(w)
        return {'path':str(folder),'count':len(w['outputs'])}

    def close(self): self.closed=True
