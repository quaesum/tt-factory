"""Read-only acoustic diagnostics of rendered workflow parts."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server as app
import json,re,subprocess
wid=sys.argv[1]
w=app.load(wid)
items=[]
for p in w['parts']:
 if not p.get('video'):continue
 proc=subprocess.run(['ffmpeg','-hide_banner','-nostdin','-i',str(app.media_path(p['video'])),'-vn','-af','volumedetect,silencedetect=noise=-40dB:d=0.7','-f','null','-'],capture_output=True,text=True,timeout=120)
 if proc.returncode:raise RuntimeError('Не удалось измерить part '+str(p['index']))
 log=proc.stderr
 def number(key):
  m=re.search(key+r':\s*(-?[\d.]+) dB',log)
  return float(m[1]) if m else None
 words=app.story_word_count(p['text']);speed=p.get('render_speed',1)
 d=app.duration(app.media_path(p['video']))
 items.append({'part':p['index'],'seconds':round(d,2),'words':words,'words_per_minute':round(words/d*60),
 'render_speed':speed,'mean_dbfs':number('mean_volume'),'peak_dbfs':number('max_volume'),
 'silences_over_0_7s':len(re.findall(r'silence_start:',log)),
 'wer':(p.get('check') or {}).get('wer'),'opening':re.split(r'(?<=[.!?])\s',p['text'])[0]})
folder=app.ROOT/'output'/'quality'/wid;folder.mkdir(parents=True,exist_ok=True)
(folder/'measurements.json').write_text(json.dumps(items,ensure_ascii=False,indent=2))
lines=['# Диагностика '+w['title'],'','Измерены итоговые MP4, исходники и скорость не менялись. dBFS — уровень отсчётов, не LUFS и не субъективная громкость. WER — расхождения распознавания, не оценка выразительности.','', '| Часть | Секунды | Слов/мин | Скорость | Средний dBFS | Пик dBFS | Пауз ≥0,7 с* | WER |','|---|---|---|---|---|---|---|---|']
for x in items:
 wer=f"{x['wer']:.1%}" if x['wer'] is not None else 'нет данных'
 lines.append(f"| {x['part']} | {x['seconds']} | {x['words_per_minute']} | {x['render_speed']} | {x['mean_dbfs']} | {x['peak_dbfs']} | {x['silences_over_0_7s']} | {wer} |")
lines+=['','* Тишина ниже −40 dB, а не все смысловые/дыхательные паузы.','', '## Что пока не установлено','Нет сопоставления с прошлыми роликами и аналитики удержания. Причина снижения охватов не доказана. Нельзя оценить эмоции, ударения и монотонность только по этим числам.','', '## Следующая проверка','1. Взять несколько старых и новых роликов одинаковой тематики и близкой длительности. Сравнить за одинаковый возраст после публикации: просмотры, среднее время просмотра, долю досмотров, кривую удержания и источники трафика.','2. Прослушать первые 15 секунд, диалог и финал: ударения, смена интонации, паузы, естественность.','3. На одном тексте и одном фоне подготовить варианты 1.0× / 1.15× / 1.3× для прослушивания. Выбрать темп, затем сравнивать похожие новые ролики, меняя один фактор; не публиковать три дубля подряд.','4. В текстах проверять: конкретное событие с первой фразы, ясный конфликт, развитие в каждой части, отсутствие повторов, развязка без затягивания. Не менять сразу голос, текст, длину и время публикации.','', '## Первые фразы']
for x in items:lines.append(f"- Part {x['part']}: {x['opening']}")
(folder/'report.md').write_text('\n'.join(lines)+'\n')
print(folder/'report.md')
print(json.dumps(items,ensure_ascii=False))
