"""Lazy faster-whisper engine. Stdout is reserved for JSON-lines IPC."""
import contextlib
import gc
import json
import sys

class ASRWorker:
    def __init__(self,factory=None):
        self.factory=factory; self.model=None; self.key=None; self.device=None

    def handle(self,operation,payload):
        if operation=='health': return {'model_state':'loaded' if self.model is not None else 'unloaded','device':self.device}
        if operation in ('unload','shutdown'):
            self.model=None; self.key=None; gc.collect(); return {'model_state':'unloaded'}
        if operation not in ('load','transcribe'): raise ValueError('Неизвестная операция')
        config=self.key or {}
        config=config | {k:v for k,v in payload.items() if k in ('model','device','compute_type','cache','allow_model_download')}
        config.setdefault('model','small'); config.setdefault('device','auto')
        if self.model is None or config!=self.key:
            factory=self.factory
            device=config['device']
            if factory is None:
                import ctranslate2
                from faster_whisper import WhisperModel
                factory=WhisperModel
                cuda=ctranslate2.get_cuda_device_count()>0
                if device=='auto': device='cuda' if cuda else 'cpu'
                if device not in ('cpu','cuda') or (device=='cuda' and not cuda): raise ValueError('Устройство ASR не поддерживается')
            elif device=='auto': device='cpu'
            compute=config.get('compute_type') or ('int8' if device=='cpu' else 'float16')
            self.model=None
            self.model=factory(config['model'],device=device,compute_type=compute,cpu_threads=2,
                download_root=config.get('cache'),local_files_only=not config.get('allow_model_download',False))
            self.key=config; self.device=device
        if operation=='load': return {'model_state':'loaded','device':self.device}
        from asr_bridge import transcribe
        return transcribe(payload,self.model)


def serve(worker):
    for line in sys.stdin:
        request_id=None
        try:
            if len(line)>16*1024*1024: raise ValueError('Слишком большой запрос')
            r=json.loads(line); request_id=r['request_id']
            with contextlib.redirect_stdout(sys.stderr):
                result=worker.handle(r['operation'],r.get('payload',{}))
            response={'request_id':request_id,'ok':True,'result':result}
        except Exception as exc:
            response={'request_id':request_id,'ok':False,'error':str(exc)[:700]}
        print(json.dumps(response,ensure_ascii=False),flush=True)
        if response['ok'] and r['operation']=='shutdown': break

if __name__=='__main__': serve(ASRWorker())
