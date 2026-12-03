"""Refine the approved voice via Base reconditioning; preserve original samples."""
from pathlib import Path
import json,shutil,time
from gradio_client import Client,handle_file
root=Path(__file__).resolve().parents[1];out=root/'output/quality/qwen-human';out.mkdir(parents=True,exist_ok=True)
old=json.loads((root/'output/quality/qwen-expression/manifest.json').read_text())
reference=root/'output/quality/qwen-expression/reference-expressive.wav'
reftext='Я сначала даже не поняла, что она сказала. Переспросила: «Мам, ты сейчас серьёзно?» А она посмотрела на меня, будто всё в порядке. Я хотела возразить, но почему-то промолчала. Потом весь вечер думала: ну почему я опять ничего не сказала?'
human='В день рождения мама прислала мне счёт. За моё детство. На восемьсот сорок тысяч рублей. Я сперва даже усмехнулась — ну, шутка же. Потом увидела номер карты. «Ты ведь не оставишь брата без свадьбы?» Я посмотрела на папу. Ждала, что он хоть что-нибудь скажет. А он сидел и резал мой торт.'
manifest={'created':time.time(),'parent_reference':str(reference),'parent_transcript':old['reference_text'],'original_text':old['text'],'human_text':human,'reference_text':reftext,'seed':137,'method':'Base reconditioning from approved VoiceDesign reference; no change of model, no forced speed, no external voice','results':{}}
client=Client('http://127.0.0.1:7865/',verbose=False)
def run(name,text,ref,transcript):
 target=out/(name+'.wav')
 if target.exists():raise RuntimeError('Output exists: '+str(target))
 print('START '+name,flush=True)
 job=client.submit(text,'vivian','GPU',137,'continuous','eco','Base 1.7B · по образцу','','',handle_file(str(ref)),transcript,api_name='/synthesize')
 last=''
 while not job.done():
  state=job.status();details=[p.desc for p in state.progress_data or [] if p.desc]
  value=details[-1] if details else str(state.code)
  if value!=last:print(name+': '+value,flush=True);last=value
  time.sleep(3)
 wav,status=job.result()
 if isinstance(wav,dict):wav=wav.get('path') or wav.get('name')
 if not wav:raise RuntimeError(str(status))
 shutil.copyfile(wav,target)
 manifest['results'][name]={'file':str(target),'status':str(status),'text':text}
 (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
 print('DONE '+name+': '+str(status),flush=True)
 return target
run('04-approved-voice-human-text',human,reference,old['reference_text'])
narrative=run('reference-conversational',reftext,reference,old['reference_text'])
run('05-conversational-voice-original-text',old['text'],narrative,reftext)
run('06-conversational-voice-human-text',human,narrative,reftext)
print('ALL DONE',flush=True)
