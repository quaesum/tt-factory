"""Persistent, windowed clip analysis through a user-invoked ChatGPT agent."""
import copy
import hashlib
import json
import secrets
import time
from clip_sources import SOURCE_LOCK
from clip_suggestions import build_clip_catalog, resolve_catalog_candidate, CLIP_SELECTION_GUIDANCE
from smart_clips import transcript_windows,validate_candidates,validate_speech_interval,overlap,auto_select_candidates,select_clips


class ClipChatService:
    def __init__(self,store):self.store=store

    def signature(self,w):
        a=self.store.asset(w['source_asset_id'])
        return hashlib.sha256(json.dumps([a.get('fingerprint'),a.get('file'),a.get('file_state'),w['source_duration'],w.get('transcript'),w['options'],w.get('analysis_provider','local'),'semantic-cuts-v1'],sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    def current(self,wid,jid=False,*,completed=False,allow_stale=False):
        w=self.store.load(wid)
        if w.get('running'):raise ValueError('Дождитесь завершения обработки')
        j=w.get('chat_analysis')
        if jid is not False:
            if not isinstance(jid,str) or not jid:raise ValueError('Нужен job_id')
            if not j or j['id']!=jid or j['status'] not in (('waiting','completed') if completed else ('waiting',)):
                raise ValueError('Задание больше не активно')
            if not allow_stale and j['signature']!=self.signature(w):raise ValueError('Исходник или настройки изменились. Подготовьте новое задание.')
        return w,j

    @staticmethod
    def summary(j):return {k:v for k,v in j.items() if k not in ('windows','results')}

    def prepare(self,wid,*,_workflow=None):
        with SOURCE_LOCK:
            w=_workflow if _workflow is not None else self.current(wid)[0]
            if not w.get('transcript') or w.get('analysis_stale'):raise ValueError('Сначала распознайте исходник')
            a=self.store.asset(w['source_asset_id'])
            if a.get('file_state') in ('deleted','deleting','restoring'):raise ValueError('Исходник недоступен')
            w['analysis_provider']='chatgpt';signature=self.signature(w);old=w.get('chat_analysis')
            if old and old['status']=='waiting' and old['signature']==signature:return self.summary(old)
            windows=[{'range':{'start':v['start'],'end':v['end']},'catalog':build_clip_catalog(w['transcript'],v,w['options'])} for v in transcript_windows(w['transcript']['segments'])]
            if not windows:raise ValueError('Нет расшифровки для поиска')
            j={'id':secrets.token_hex(8),'signature':signature,'status':'waiting','total':len(windows),'completed':0,'windows':windows,'results':{},'created':time.time(),
               'prompt': CLIP_SELECTION_GUIDANCE + 'Проанализируй все окна через WebMCP. '
               'Верни до 3 предложений на окно с title, reason и score 0..10. '
               'В каждом предложении добавь caption — разговорное интригующее описание клипа. '
               'Самостоятельно выбери начало и конец по блокам: ranges=[{"first":"B0","last":"B3"}]. '
               'Один диапазон — непрерывный эпизод, несколько — склейка по порядку. '
               'Сохрани каждое окно, включая пустые результаты, и заверши задание. Монтаж не запускай.'}
            w.pop('pending_analysis',None);w['chat_analysis']=j;w.update(status='awaiting_chatgpt',stage='suggest',error='')
            w['analysis_progress']={'state':'waiting_chatgpt','completed':0,'total':len(windows),'found':0}
            self.store.save(w);return self.summary(j)

    def read_window(self,wid,jid,index):
        with SOURCE_LOCK:
            w,j=self.current(wid,jid)
            if type(index) is not int or not 0<=index<j['total']:raise ValueError('Неверный номер окна')
            return copy.deepcopy(j['windows'][index])|{'index':index,'job_id':jid,'total':j['total'],'prompt':j['prompt'],'submitted':str(index) in j['results']}

    def submit(self,wid,jid,index,items):
        with SOURCE_LOCK:
            w,j=self.current(wid,jid,completed=True)
            if type(index) is not int or not 0<=index<j['total']:raise ValueError('Неверный номер окна')
            if not isinstance(items,list) or len(items)>3:raise ValueError('Нужно до 3 предложений на окно')
            key=str(index);encoded=json.dumps(items,sort_keys=True,ensure_ascii=False,allow_nan=False)
            previous=j['results'].get(key)
            if previous:
                if previous['input']!=encoded:raise ValueError('Это окно уже сохранено с другим результатом')
                return self.summary(j)
            if j['status']!='waiting':raise ValueError('Задание уже завершено')
            catalog=j['windows'][index]['catalog'];accepted=[];seen=set()
            for item in items:
                if not isinstance(item,dict) or (set(item) - {'caption'}) not in (
                    {'candidate_id','title','reason','score'}, {'ranges','title','reason','score'}):
                    raise ValueError('Неверные поля предложения')
                key_selection=json.dumps(item.get('ranges', item.get('candidate_id')),sort_keys=True)
                if key_selection in seen:raise ValueError('Повторное предложение')
                seen.add(key_selection)
                resolved=resolve_catalog_candidate(item,catalog)
                if 'start' not in resolved:raise ValueError('Нужны границы из каталога')
                if not isinstance(item['title'],str) or not item['title'].strip() or not isinstance(item['reason'],str):raise ValueError('Нужны заголовок и причина')
                candidate=validate_candidates([resolved],w['source_duration'],w['options'])[0]
                words=w['transcript'].get('words',[]);validate_speech_interval(candidate,words)
                candidate['hook']=' '.join(str(v['word']) for segment in candidate.get('segments') or [candidate] for v in words if v['end']>segment['start'] and v['start']<segment['end'])[:500]
                old=next((v for v in w['candidates'] if all(v.get(k)==candidate.get(k) for k in ('start','end','segments','title','reason','caption','score'))),None)
                if old:candidate['id']=old['id']
                accepted.append(candidate)
            j['results'][key]={'input':encoded,'candidates':accepted};j['completed']=len(j['results'])
            w['analysis_progress'].update(completed=j['completed'],found=sum(len(v['candidates']) for v in j['results'].values()))
            self.store.save(w);return self.summary(j)

    def complete(self,wid,jid):
        with SOURCE_LOCK:
            w,j=self.current(wid,jid,completed=True)
            if j['status']=='completed':return self.summary(j)
            if j['completed']!=j['total']:raise ValueError('Сначала сохраните все окна, включая пустые')
            unique=[]
            for v in sorted([c for result in j['results'].values() for c in result['candidates']],key=lambda c:-c['score']):
                if all(overlap(v,c)<.8 for c in unique):unique.append(v)
            candidates=unique[:w['options']['max_candidates']*3]
            if w['selected'] or w['outputs']:
                w['pending_analysis']={'job_id':jid,'candidates':candidates,'suggested_ids':[v['id'] for v in auto_select_candidates(candidates,w['options']['max_candidates'])] if w['options']['auto_select'] else []};w['status']='awaiting_selection'
            else:
                w['candidates']=candidates;w['selected']=auto_select_candidates(candidates,w['options']['max_candidates']) if w['options']['auto_select'] else []
                w['status']='selected' if w['selected'] else 'awaiting_selection'
            j['status']='completed';w['analysis_progress'].update(state='completed',found=len(candidates))
            self.store.save(w);return self.summary(j)

    def cancel(self,wid,jid):
        with SOURCE_LOCK:
            w,j=self.current(wid,jid,completed=True,allow_stale=True)
            if j['status']=='completed' and not w.get('pending_analysis'):raise ValueError('Результат уже применён')
            j['status']='cancelled';w.pop('pending_analysis',None)
            rendered=bool(w['selected']) and {v['id'] for v in w['selected']}=={v['id'] for v in w['outputs']}
            w['status']='ready' if rendered and w.get('export_path') else 'rendered' if rendered else 'selected' if w['selected'] else 'transcribed'
            w.pop('analysis_progress',None);self.store.save(w);return self.summary(j)

    def apply(self,wid,jid,items):
        with SOURCE_LOCK:
            w,j=self.current(wid,jid,completed=True);pending=w.get('pending_analysis')
            if not pending or pending['job_id']!=jid or not items:raise ValueError('Выберите новые моменты')
            w['candidates']=pending['candidates'];select_clips(w,items);w.pop('pending_analysis',None)
            self.store.save(w);return {'id':wid,'status':w['status']}

    def provider(self,wid,value):
        with SOURCE_LOCK:
            w,j=self.current(wid)
            if value not in ('local','chatgpt'):raise ValueError('Неизвестный генератор предложений')
            if value!=w.get('analysis_provider','local'):
                w['analysis_provider']=value
                if j and j['status']=='waiting':j['status']='cancelled'
                w.pop('analysis_progress',None);w.pop('pending_analysis',None)
                w['status']='selected' if w['selected'] else 'transcribed' if w.get('transcript') else 'new'
                self.store.save(w)
            return {'id':wid,'analysis_provider':value}
