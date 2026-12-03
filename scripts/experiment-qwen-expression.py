"""Non-destructive local Qwen audition. Never changes studio settings."""
from pathlib import Path
import json,shutil,sys,time
from gradio_client import Client,handle_file
root=Path(__file__).resolve().parents[1]
out=root/'output/quality/qwen-expression';out.mkdir(parents=True,exist_ok=True)
text='Мама прислала мне счёт за детство в день рождения. Восемьсот сорок тысяч рублей. Я сначала решила, что это шутка. Но внизу стоял номер карты. «Ты ведь не оставишь брата без свадьбы?» — спросила она. Я посмотрела на отца. Он молча разрезал мой праздничный торт.'
rhythm='Мама прислала мне счёт за детство. В день рождения! [pause 200ms] Восемьсот сорок тысяч рублей. [pause 250ms] Я сначала решила, что это шутка. Но внизу стоял номер карты. [pause 180ms] «Ты ведь не оставишь брата без свадьбы?» — спросила она. [pause 200ms] Я посмотрела на отца. Он молча разрезал мой праздничный торт.'
reftext='Ты серьёзно? Я столько лет тебе верила! Подожди. Посмотри мне в глаза. Я хочу услышать правду. Ты сама это решила — или тебя кто-то попросил?'
description=('Native Russian woman, about 35, warm resonant mid-register voice, conversational storytelling to a close friend. '
 'Bright, engaged, emotionally expressive delivery with clear melodic variation and meaningful contrasts. '
 'Genuine surprise on the first question, hurt and firm indignation on the second sentence, quieter intimate tension on the final question. '
 'Lively natural pace, precise consonants, varied sentence endings, restrained believable acting. Not shouting, not whispering, not a newsreader, no singing.')
manifest={'created':time.time(),'text':text,'rhythm_text':rhythm,'reference_text':reftext,'voice_description':description,'seed':137,'results':{}}
client=Client('http://127.0.0.1:7865/',verbose=False)
reference=root/'data/media/bf4fc9e75178957c.wav'
def run(name,content,model,ref,transcript,desc=''):
 target=out/(name+'.wav')
 print('START '+name,flush=True)
 wav,status=client.predict(content,'vivian','GPU',137,'continuous','eco',model,'',desc,handle_file(str(ref)),transcript,api_name='/synthesize')
 if isinstance(wav,dict):wav=wav.get('path') or wav.get('name')
 if not wav:raise RuntimeError(str(status))
 shutil.copyfile(wav,target)
 manifest['results'][name]={'file':str(target),'status':str(status)}
 (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
 print('DONE '+name+': '+str(status),flush=True)
 return target
base='Base 1.7B · по образцу';rt='Сегодня я вернулась домой раньше обычного. На кухне горел свет.'
run('01-current',text,base,reference,rt)
run('02-rhythm',rhythm,base,reference,rt)
designed=run('reference-expressive',reftext,'VoiceDesign 1.7B',reference,rt,description)
run('03-expressive-base',text,base,designed,reftext)
print('ALL DONE',flush=True)
