"""Test OpenRouter TTS models with the approved reference. Never changes studio settings."""
from pathlib import Path
import base64,json,os,re,subprocess,time,urllib.request,urllib.error
root=Path(__file__).resolve().parents[1]
for line in (root/'.env').read_text().splitlines():
 if '=' in line and not line.lstrip().startswith('#'):
  k,v=line.split('=',1);os.environ.setdefault(k.strip(),v.strip().strip('"\''))
key=os.environ['OPENROUTER_API_KEY']
out=root/'output/quality/openrouter-test';out.mkdir(parents=True,exist_ok=True)
src=json.loads((root/'output/quality/qwen-human/manifest.json').read_text())
reference=root/'output/quality/qwen-human/reference-conversational.wav'
text=('В день рождения мама прислала мне счёт. За моё детство. На восемьсот сорок тысяч рублей. '
 'Я сперва даже усмехнулась — ну, шутка же. Потом увидела номер карты. '
 '«Ты ведь не оставишь брата без свадьбы?» Я посмотрела на папу. Ждала, что он хоть что-нибудь скажет. '
 'А он сидел и резал мой торт.')
ref=[{'type':'input_audio','input_audio':{'data':'data:audio/wav;base64,'+base64.b64encode(reference.read_bytes()).decode()}}]
cases={
 'fish-s3-pro':{'model':'fish-audio/s3-pro:free','response_format':'mp3','input_references':ref+[{'type':'text','text':src['reference_text']}]},
 'heygen-turbo':{'model':'heygen/heygen-voice-1-turbo:free','response_format':'pcm','input_references':ref,
                 'provider':{'options':{'heygen':{'language':'ru'}}}},
}
manifest={'created':time.time(),'text':text,'results':{}}
for name,body in cases.items():
 req=urllib.request.Request('https://openrouter.ai/api/v1/audio/speech',json.dumps(body|{'input':text}).encode(),
  {'Authorization':'Bearer '+key,'Content-Type':'application/json'})
 t=time.time()
 try:
  with urllib.request.urlopen(req,timeout=300) as r:data=r.read();ctype=r.headers.get('Content-Type','')
 except urllib.error.HTTPError as e:
  print('FAIL',name,e.code,e.read().decode(errors='replace')[:500]);manifest['results'][name]={'error':e.code};continue
 raw=out/(name+('.mp3' if body['response_format']=='mp3' else '.pcm'));raw.write_bytes(data)
 fmt=[] if raw.suffix=='.mp3' else ['-f','s16le','-ar','44100','-ac','1']
 subprocess.run([str(root/'tools/bin/ffmpeg'),'-y','-loglevel','error',*fmt,'-i',str(raw),str(out/(name+'.wav'))],check=True)
 manifest['results'][name]={'file':str(out/(name+'.wav')),'seconds':round(time.time()-t,1),'content_type':ctype}
 print('DONE',name,manifest['results'][name])
(out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
