"""Service lifecycle and bounded stdio transport. Never own a discovered PID."""
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import tempfile
import threading
import time
import urllib.request


def http_json(url, *, timeout=3):
    with urllib.request.urlopen(url,timeout=timeout) as r:
        return json.loads(r.read(4*1024*1024))


def stop_process(process, grace=10):
    if process is None or process.poll() is not None: return
    try:
        os.killpg(process.pid,signal.SIGTERM)
        try: process.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL); process.wait(timeout=3)
    except ProcessLookupError: pass


class WorkerProtocolError(RuntimeError): pass
class WorkerApplicationError(RuntimeError): pass


class ServiceAdapter:
    def __init__(self,kind,config,transport=None,invoke=None):
        self.kind=kind; self.config=config; self.transport=transport or http_json
        self.callback=invoke; self.process=None; self.state='stopped'; self.error=''
        self.model_state='unknown'; self.log=None; self.lock=threading.RLock()
        self.capabilities={'load':False,'unload':False,'residency':False,'device':False}

    def snapshot(self):
        return {'id':self.kind,'kind':self.kind,'ownership':'owned' if self.process else 'external',
                'state':self.state,'error':self.error,'capabilities':dict(self.capabilities) | {'unload': self.capabilities['unload'] or self.process is not None}}

    def probe(self):
        try:
            endpoint=self.config.get('endpoint','http://127.0.0.1:11434/v1' if self.kind=='llm' else 'http://127.0.0.1:7865')
            url=endpoint.rstrip('/')+('/models' if self.kind=='llm' else '/config')
            data=self.transport(url,timeout=self.config.get('health_timeout',3))
            valid=isinstance(data,dict) and ('data' in data if self.kind=='llm' else 'components' in data)
            if not valid: raise RuntimeError('Endpoint не соответствует ожидаемому протоколу')
            self.state='ready'; self.error=''
        except Exception:
            self.state='failed'; self.error='Сервис недоступен или протокол не соответствует настройке'
        return self.snapshot()

    def start(self):
        with self.lock:
            if self.probe()['state']=='ready': return
            argv=self.config.get('argv')
            if not argv: raise RuntimeError('Сервис недоступен. Настройте команду запуска и рабочую папку')
            from urllib.parse import urlparse
            if urlparse(self.config.get('endpoint','http://127.0.0.1')).hostname not in ('localhost','127.0.0.1','::1'):
                raise RuntimeError('Нельзя запускать процесс для удалённого endpoint')
            if self.process is not None and self.process.poll() is None:
                raise RuntimeError('Запущенный сервис ещё не готов')
            if self.log: self.log.close()
            self.log=tempfile.TemporaryFile()
            self.process=subprocess.Popen(argv,cwd=self.config.get('cwd'),stdout=self.log,stderr=self.log,start_new_session=True)
            self.state='starting'; deadline=time.monotonic()+self.config.get('start_timeout',60)
            while time.monotonic()<deadline:
                if self.process.poll() is not None: break
                if self.probe()['state']=='ready': return
                time.sleep(.2)
            self.state='failed'; self.error='Сервис не прошёл проверку готовности'
            stop_process(self.process,1)
            raise RuntimeError(self.error)

    def load(self,model_id,device):
        # OpenAI/Gradio cannot certify that weights are resident.
        if self.state!='ready': self.start()
        self.model_state='unknown'

    def unload(self,model_id):
        if self.process is None: return False
        self.close(); self.model_state='unloaded'; return True

    def invoke(self,model_id,operation,payload):
        if self.callback is None: raise RuntimeError('Адаптер не настроен')
        return self.callback(operation,payload)

    def close(self):
        # Interrupt a blocking IPC/health call before acquiring its lock.
        stop_process(self.process,self.config.get('shutdown_grace_seconds',10))
        with self.lock:
            if self.log: self.log.close(); self.log=None
            self.state='stopped'


class WorkerAdapter(ServiceAdapter):
    def __init__(self,kind,config):
        super().__init__(kind,config)
        self.model_state='unloaded'; self.buffer=b''; self.serial=0
        self.capabilities={'load':True,'unload':True,'residency':True,'device':True}
        self.loaded_config=None

    def probe(self):
        if self.process is None or self.process.poll() is not None:
            self.state='stopped'; return self.snapshot()
        try:
            response=self._rpc('health',{},timeout=3)
            self.model_state=response.get('model_state','unknown'); self.state='ready'; self.error=''
        except Exception:
            self.state='failed'; self.error='Worker не отвечает'
        return self.snapshot()

    def _rpc(self,operation,payload,timeout=1800):
        with self.lock:
            if self.process is None or self.process.poll() is not None: raise WorkerProtocolError('Worker остановлен')
            deadline=time.monotonic()+timeout
            self.serial+=1;rid=str(self.serial)
            blob=(json.dumps({'request_id':rid,'operation':operation,'payload':payload},ensure_ascii=False)+'\n').encode()
            if len(blob)>16*1024*1024: raise ValueError('Слишком большой запрос worker')
            stdin=self.process.stdin.fileno();stdout=self.process.stdout.fileno()
            os.set_blocking(stdin,False);os.set_blocking(stdout,False)
            with selectors.DefaultSelector() as selector:
                selector.register(stdin,selectors.EVENT_WRITE);offset=0
                while offset<len(blob):
                    remaining=deadline-time.monotonic()
                    if remaining<=0 or not selector.select(remaining): raise TimeoutError('Worker превысил время записи')
                    try:offset+=os.write(stdin,blob[offset:offset+65536])
                    except BlockingIOError:continue
                selector.unregister(stdin);selector.register(stdout,selectors.EVENT_READ)
                while b'\n' not in self.buffer:
                    remaining=deadline-time.monotonic()
                    if remaining<=0 or not selector.select(remaining): raise TimeoutError('Worker превысил время ответа')
                    try:chunk=os.read(stdout,65536)
                    except BlockingIOError:continue
                    if not chunk: raise WorkerProtocolError('Worker завершился без ответа')
                    self.buffer+=chunk
                    if len(self.buffer)>16*1024*1024: raise WorkerProtocolError('Слишком большой ответ worker')
            line,self.buffer=self.buffer.split(b'\n',1)
            try:r=json.loads(line)
            except (ValueError,UnicodeError) as exc: raise WorkerProtocolError('Некорректный JSON worker') from exc
            if not isinstance(r,dict) or r.get('request_id')!=rid: raise WorkerProtocolError('Неверный request_id worker')
            if not r.get('ok'): raise WorkerApplicationError(str(r.get('error','Ошибка worker'))[:700])
            return r.get('result',{})

    def start(self):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                if self.probe()['state']=='ready': return
                stop_process(self.process,1)
            if self.process is not None:
                for stream in (self.process.stdin,self.process.stdout):
                    if stream and not stream.closed:stream.close()
            if self.log: self.log.close()
            self.log=tempfile.TemporaryFile(); self.buffer=b''; self.model_state='unloaded'; self.loaded_config=None
            self.process=subprocess.Popen(self.config['argv'],cwd=self.config.get('cwd'),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,bufsize=0,start_new_session=True)
            try:
                health=self._rpc('health',{},self.config.get('start_timeout',15)); self.model_state=health.get('model_state','unloaded'); self.state='ready'; self.error=''
            except Exception:
                self.state='failed'; stop_process(self.process,1); raise

    def load(self,model_id,device):
        self.start()
        config={k:self.config[k] for k in ('model','cache','compute_type','allow_model_download') if k in self.config}
        config['device']=self.config.get('device',device)
        response=self._rpc('load',config)
        self.model_state='loaded'; self.loaded_config=config
        self.selected_device=response.get('device',config['device'])

    def unload(self,model_id):
        # Exiting the worker certifies release even if native allocator caches memory.
        with self.lock:
            self.close(); self.model_state='unloaded'; self.loaded_config=None
        return True

    def invoke(self,model_id,operation,payload):
        try: return self._rpc(operation,payload)
        except (TimeoutError,OSError,ValueError,WorkerProtocolError):
            self.state='failed'; self.close(); self.model_state='unloaded'; raise

    def close(self):
        super().close()
        if self.process:
            for stream in (self.process.stdin,self.process.stdout):
                if stream: stream.close()


class FunctionAdapter(ServiceAdapter):
    def __init__(self,kind,callback):
        super().__init__(kind,{},invoke=callback); self.state='ready'
    def start(self): pass
    def probe(self): return self.snapshot()
    def load(self,*args): pass
    def close(self): pass


def make_adapters(config: dict) -> dict:
    return {key:(WorkerAdapter(key,c) if key in ('asr','cv') else ServiceAdapter(key,c))
            for key,c in config.get('services',{}).items() if c.get('enabled',True)}
