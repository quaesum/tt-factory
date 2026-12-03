from pathlib import Path
import sys,json,subprocess
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server as app
folder=app.ROOT/'output/quality/qwen-human';m=json.loads((folder/'manifest.json').read_text())
rows=json.loads((folder/'checks.json').read_text()) if (folder/'checks.json').exists() else []
known={x['name'] for x in rows}
for name,item in m['results'].items():
 if name.startswith('reference') or name in known:continue
 path=Path(item['file'])
 c={'audio':str(path),'model':'small','language':'ru','cache':str(app.DATA/'models')}
 p=subprocess.run([str(app.ROOT/'tools/asr/bin/python'),str(app.ROOT/'asr_bridge.py')],input=json.dumps(c),capture_output=True,text=True,timeout=300)
 if p.returncode:raise RuntimeError(p.stderr[-500:])
 actual=json.loads(p.stdout)
 seconds=app.duration(path)
 row={'name':name,'seconds':round(seconds,2),'words_per_minute':round(app.story_word_count(item['text'])/seconds*60),'wer':app.compare(item['text'],actual['text']),'transcript':actual['text']}
 rows.append(row)
 (folder/'checks.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
 subprocess.run([str(app.ROOT/'tools/bin/ffmpeg'),'-v','error','-y','-i',str(path),'-af','loudnorm=I=-18:TP=-1.5:LRA=11','-c:a','libmp3lame','-b:a','192k',str(path.with_suffix('.mp3'))],check=True)
 print(json.dumps(row,ensure_ascii=False),flush=True)
