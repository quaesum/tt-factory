from pathlib import Path
import sys,json,subprocess
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server as app
folder=app.ROOT/'output/quality/qwen-expression'
manifest=json.loads((folder/'manifest.json').read_text())
results=json.loads((folder/'checks.json').read_text()) if (folder/'checks.json').exists() else []
for name in (sys.argv[1:] or ['01-current','02-rhythm','03-expressive-base']):
 path=folder/(name+'.wav')
 if not path.exists():continue
 config={'audio':str(path),'model':'small','language':'ru','cache':str(app.DATA/'models')}
 proc=subprocess.run([str(app.ROOT/'tools/asr/bin/python'),str(app.ROOT/'asr_bridge.py')],input=json.dumps(config),text=True,capture_output=True,timeout=300)
 if proc.returncode:raise RuntimeError(proc.stderr[-500:])
 actual=json.loads(proc.stdout)
 expected=manifest['rhythm_text'] if name=='02-rhythm' else manifest['text']
 d=app.duration(path)
 row={'variant':name,'seconds':round(d,2),'words_per_minute':round(app.story_word_count(expected)/d*60),'wer':app.compare(expected,actual['text']),'transcript':actual['text']}
 results=[x for x in results if x['variant']!=name]+[row]
 (folder/'checks.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
 print(json.dumps(row,ensure_ascii=False),flush=True)
