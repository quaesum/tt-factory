"""Test synthesis with the approved conversational reference. Never changes studio settings."""
from pathlib import Path
import json,shutil,time
from gradio_client import Client,handle_file
root=Path(__file__).resolve().parents[1]
out=root/'output/quality/live-reference-test-20261208';out.mkdir(parents=True,exist_ok=True)
src=json.loads((root/'output/quality/qwen-human/manifest.json').read_text())
reference=root/'output/quality/qwen-human/reference-conversational.wav'
reftext=src['reference_text']
text=('В день рождения мама прислала мне счёт. За моё детство. [pause 250ms] На восемьсот сорок тысяч рублей. '
 'Я сперва даже усмехнулась — ну, шутка же. Потом увидела номер карты. [pause 200ms] '
 '«Ты ведь не оставишь брата без свадьбы?» Я посмотрела на папу. Ждала, что он хоть что-нибудь скажет. [pause 200ms] '
 'А он сидел и резал мой торт.')
manifest={'created':time.time(),'reference':str(reference),'reference_text':reftext,'text':text,'speed':1.0,'device':'GPU','results':{}}
client=Client('http://127.0.0.1:7865/',verbose=False)
for seed in (137,42,2026):
 name=f'seed-{seed}';target=out/(name+'.wav')
 print('START '+name,flush=True)
 wav,status=client.submit(text,'vivian','GPU',seed,'continuous','eco','Base 1.7B · по образцу','','',handle_file(str(reference)),reftext,api_name='/synthesize').result()
 if isinstance(wav,dict):wav=wav.get('path') or wav.get('name')
 if not wav:print('FAIL '+name+': '+str(status),flush=True);continue
 shutil.copyfile(wav,target)
 manifest['results'][name]={'file':str(target),'status':str(status)}
 (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
 print('DONE '+name+': '+str(status),flush=True)
print('ALL DONE',flush=True)
