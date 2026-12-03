#!/usr/bin/env python3
"""Run on host: diagnose OpenVINO GPU, optionally synthesize CPU/GPU controls."""
import argparse
import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]


def load_tts_metadata(wav,s,phrase,device):
    """Gradio caches the WAV alone; JSON stays in the configured Studio audio folder."""
    import hashlib
    studio=Path(s['reference_audio']).expanduser().resolve().parent.parent
    original=studio/'audio'/wav.name
    paths=[wav.with_suffix('.json'),original.with_suffix('.json')]
    for sidecar in paths:
        if not sidecar.is_file() or sidecar.is_symlink():continue
        metadata=json.loads(sidecar.read_text())
        if metadata.get('text')!=phrase or metadata.get('device')!=device:continue
        if sidecar==original.with_suffix('.json'):
            if not original.is_file() or hashlib.sha256(original.read_bytes()).digest()!=hashlib.sha256(wav.read_bytes()).digest():continue
        return metadata
    raise RuntimeError('Не найден проверенный отчёт execution_devices для полученного WAV.')


def settings():
    with sqlite3.connect('file:'+str(ROOT/'data/studio.sqlite3')+'?mode=ro',uri=True) as con:
        return json.loads(con.execute('select body from settings where id=1').fetchone()[0])


def busy():
    with sqlite3.connect('file:'+str(ROOT/'data/studio.sqlite3')+'?mode=ro',uri=True) as con:
        for raw, in con.execute('select body from workflows'):
            w=json.loads(raw)
            if w.get('running'):return True
        for raw, in con.execute('select body from voices'):
            if json.loads(raw).get('status')=='running':return True
    return False


def benchmark(s,folder,report):
    if busy():raise RuntimeError('Дождитесь завершения текущих workflow/проб голоса перед сравнением TTS.')
    sys.path.insert(0,str(ROOT))
    import qwen_bridge
    from gradio_client import Client,handle_file
    phrase='Сегодня я вернулась домой. На кухне горел свет. Это короткая проверка голоса.'
    for device in ('CPU','GPU'):
        captured={}
        class ObservedClient:
            def __init__(self,*args,**kw):self.client=Client(*args,**kw)
            def submit(self,*args,**kw):
                job=self.client.submit(*args,**kw)
                class Job:
                    def done(self):return job.done()
                    def status(self):return job.status()
                    def cancel(self):return job.cancel()
                    def result(self):
                        result=job.result();captured['wav']=result[0];return result
                return Job()
        config=s|{'gradio_device':device,'root':str(ROOT),'text':phrase,'output':str(folder/(device.lower()+'.wav')),'instructions':s.get('instructions','')}
        print('Контрольная озвучка '+device+'; используется существующий образец голоса.',flush=True)
        started=time.monotonic()
        # Deliberately no CPU fallback: a GPU failure must remain visible in a benchmark.
        result=qwen_bridge._synthesize_once(config,ObservedClient,handle_file)
        raw=captured['wav'];wav=Path(raw.get('path') or raw.get('name')) if isinstance(raw,dict) else Path(raw)
        metadata=load_tts_metadata(wav,s,phrase,device)
        fields=('device','execution_devices','generation_wall_seconds','generation_active_seconds','load_seconds','audio_seconds','sample_rate')
        report[device]={key:metadata.get(key) for key in fields}|{'wall_seconds':round(time.monotonic()-started,3),'status':result['status'],'file':config['output']}
        if device=='GPU' and not any(str(v).startswith('GPU') for v in metadata.get('execution_devices',[])):
            raise RuntimeError('Talker фактически не использует GPU.')
        (folder/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(report[device],flush=True)
    report['quality_review_required']=True
    print('Прослушайте cpu.wav и gpu.wav. Настройка TTS не переключалась: сначала нужно подтвердить корректность речи.',flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--benchmark',action='store_true',help='После диагностики: короткая реальная CPU/GPU озвучка, без fallback')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args();s=settings()
    if not args.worker:
        python=Path(s['gradio_python']).expanduser()
        if not python.is_absolute():python=ROOT/python
        command=[str(python),str(Path(__file__).resolve()),'--worker']+(['--benchmark'] if args.benchmark else [])
        raise SystemExit(subprocess.call(command))
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder=ROOT/'docs/benchmarks'/('iris-tts-'+stamp);folder.mkdir(parents=True)
    nodes=list(Path('/dev/dri').glob('*'))
    report={'timestamp_utc':stamp,'device_nodes':[{'path':str(p),'readable':os.access(p,os.R_OK),'writable':os.access(p,os.W_OK)} for p in nodes if p.name!='by-path'],
            'opencl_icds':[str(p) for p in Path('/etc/OpenCL/vendors').glob('*.icd')],'settings_changed':False}
    try:
        import openvino as ov
        import numpy as np
        report['openvino_version']=ov.__version__;core=ov.Core();report['available_devices']=core.available_devices
        if not nodes:raise RuntimeError('Нет доступа к /dev/dri. Запустите в обычном терминале ноутбука.')
        if not any(d.startswith('GPU') for d in core.available_devices):
            raise RuntimeError('OpenVINO не видит GPU. Проверьте Intel OpenCL runtime (пакет intel-opencl-icd) и права renderD128.')
        x=ov.opset13.parameter([4],np.float32)
        model=ov.Model([ov.opset13.add(ov.opset13.multiply(x,ov.opset13.constant(np.float32(2))),ov.opset13.constant(np.float32(1)))],[x])
        compiled=core.compile_model(model,'GPU');actual=next(iter(compiled([np.arange(4,dtype=np.float32)]).values()))
        if not np.allclose(actual,[1,3,5,7]):raise RuntimeError('Контрольное вычисление GPU некорректно')
        report['gpu_name']=core.get_property('GPU','FULL_DEVICE_NAME')
        report['execution_devices']=list(compiled.get_property('EXECUTION_DEVICES'));report['inference_correct']=True
        if args.benchmark:benchmark(s,folder,report)
    except Exception as exc:report['error']=str(exc)
    (folder/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False,indent=2));print('Результаты: '+str(folder))
    return 1 if report.get('error') else 0


if __name__=='__main__':sys.exit(main())
