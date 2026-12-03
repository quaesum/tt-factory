"""Compact semantic ranking of prevalidated clip intervals, without LLM arithmetic."""
import json


def build_clip_catalog(transcript,window,options):
    lo,hi=window['start'],window['end'];minimum=options['min_seconds'];maximum=options['max_seconds']
    words=[w for w in transcript.get('words',[]) if w['end']>lo and w['start']<hi]
    blocks=[];group=[]
    def flush():
        if group:blocks.append({'id':'B'+str(len(blocks)),'start':max(lo,group[0]['start']),'end':min(hi,group[-1]['end']),'text':' '.join(str(w['word']).strip() for w in group)})
    for word in words:
        if group and (word['start']-group[0]['start']>=20 or sum(len(str(w['word']))+1 for w in group)>=240 or word['start']-group[-1]['end']>2):
            flush();group=[]
        group.append(word)
    flush()
    if not blocks:
        for seg in transcript.get('segments',[]):
            if seg['end']>lo and seg['start']<hi:blocks.append({'id':'B'+str(len(blocks)),'start':max(lo,seg['start']),'end':min(hi,seg['end']),'text':seg['text']})
    spans=[];seen=set()
    for i,block in enumerate(blocks):
        start=block['start']
        ends=[j for j in range(i,len(blocks)) if minimum<=blocks[j]['end']-start<=maximum]
        for target in sorted({minimum,(minimum+maximum)/2,maximum}):
            if ends:
                j=min(ends,key=lambda j:abs(blocks[j]['end']-start-target));end=blocks[j]['end']
            else:
                j=i;end=min(hi,start+target)
            pair=(start,end)
            if pair in seen or not minimum<=end-start<=maximum:continue
            seen.add(pair);spans.append({'id':'C'+str(len(spans)),'start':start,'end':end,'first':blocks[i]['id'],'last':blocks[j]['id']})
    return {'blocks':blocks,'spans':spans}


def suggestion_payload(catalog,max_candidates,format='schema'):
    limit=min(max_candidates,3)
    blocks='\n'.join(b['id']+' '+b['text'] for b in catalog['blocks'])
    spans='; '.join(f'{s["id"]}={s["first"]}..{s["last"]} ({s["end"]-s["start"]:.0f}с)' for s in catalog['spans'])
    prompt=(f'Выбери до {limit} самых интересных законченных эпизодов из допустимых клипов. '
        'Клип обозначен C, блоки текста B. Выбирай по содержанию: конфликт, неожиданность, смешной момент или законченная мысль. '
        'Не меняй границы и не вычисляй таймкоды. Ответ — JSON с массивом candidates. '
        'У каждого элемента candidate_id из списка, title — конкретная тема или событие из текста, '
        'reason — чем именно этот эпизод зацепит зрителя, score — целое число 0..10. '
        'Название и причина должны описывать содержание выбранных блоков, а не повторять задание. '
        'Если подходящих моментов нет, candidates=[].\nТЕКСТ:\n'+blocks+'\nДОПУСТИМЫЕ КЛИПЫ:\n'+spans)
    schema={'type':'object','properties':{'candidates':{'type':'array','maxItems':limit,'items':{'type':'object','properties':{
        'candidate_id':{'type':'string','enum':[s['id'] for s in catalog['spans']]},
        'title':{'type':'string','maxLength':70},'reason':{'type':'string','maxLength':80},'score':{'type':'integer','minimum':0,'maximum':10}},
        'required':['candidate_id','title','reason','score'],'additionalProperties':False}}},'required':['candidates'],'additionalProperties':False}
    payload={'messages':[{'role':'system','content':'Ты редактор коротких видео. Ранжируй предложенные интервалы, верни компактный JSON.'},{'role':'user','content':prompt}],
        'temperature':.2,'max_tokens':600}
    if format=='schema':payload['response_format']={'type':'json_schema','json_schema':{'name':'clip_selection','strict':True,'schema':schema}}
    elif format=='json':payload['response_format']={'type':'json_object'}
    return payload
