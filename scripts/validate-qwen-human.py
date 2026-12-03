"""Longer out-of-sample audition of candidate 06; no studio setting changes."""
from pathlib import Path
import json,shutil,time
from gradio_client import Client,handle_file
root=Path(__file__).resolve().parents[1];folder=root/'output/quality/qwen-human'
m=json.loads((folder/'manifest.json').read_text())
text=('Мама попросила у меня ключи от квартиры. Я уже потянулась к сумке, а потом спросила: «Подожди. А зачем?» '
'Она даже удивилась. «Брату надо где-то пожить. Вы же родные люди». Я посмотрела на него. Он стоял у двери с двумя чемоданами. '
'То есть они уже всё решили. Просто мне забыли сказать. «Мам, я завтра уезжаю на неделю. Ты поэтому попросила ключи?» '
'Она отвернулась к окну. А брат тихо сказал: «Мне сказали, ты согласилась». И вот тут я поняла, что он тоже ничего не знал. '
'Я отодвинула стул. «Садись. Давай сначала спокойно поговорим». Мама открыла рот, но я впервые не стала ждать её разрешения.')
target=folder/'07-conversational-new-scene.wav'
if target.exists():raise RuntimeError('Do not overwrite existing audition')
client=Client('http://127.0.0.1:7865/',verbose=False)
job=client.submit(text,'vivian','GPU',137,'continuous','eco','Base 1.7B · по образцу','','',handle_file(str(folder/'reference-conversational.wav')),m['reference_text'],api_name='/synthesize')
print('SUBMITTED 07',flush=True);last=''
while not job.done():
 state=job.status();details=[p.desc for p in state.progress_data or [] if p.desc];v=details[-1] if details else str(state.code)
 if v!=last:print(v,flush=True);last=v
 time.sleep(3)
wav,status=job.result()
if isinstance(wav,dict):wav=wav.get('path') or wav.get('name')
if not wav:raise RuntimeError(str(status))
shutil.copyfile(wav,target)
m['results']['07-conversational-new-scene']={'file':str(target),'status':str(status),'text':text}
(folder/'manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2))
print('DONE '+str(status),flush=True)
