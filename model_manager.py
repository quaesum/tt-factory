"""FIFO heavy-work admission, model leases and idle service maintenance."""
from contextlib import contextmanager
import copy
import secrets
import threading
import time
from runtime_config import validate_runtime_config
from runtime_redact import sanitized_error

class Lease:
    def __init__(self,adapter,model_id,operation,manager): self.adapter=adapter; self.model_id=model_id; self.operation=operation; self.manager=manager
    def invoke(self,payload: dict) -> dict:
        if self.manager.closed: raise RuntimeError('Model Manager завершает работу')
        return self.adapter.invoke(self.model_id,self.operation,payload)

class ModelManager:
    def __init__(self,config: dict,adapters: dict,hardware: dict,*,clock=time.monotonic,hardware_probe=None):
        self.config=validate_runtime_config(config); self.adapters=adapters; self.hardware=hardware
        self.clock=clock; self.hardware_probe=hardware_probe; self.condition=threading.Condition(threading.RLock())
        self.processes=set(); self.closed=False; self.started=False; self.queue=[]; self.active=0; self.stop_event=threading.Event()
        self.models={key:dict(id=key,service_id=key,state=getattr(a,'model_state','unknown'),device=None,active_leases=0,last_used=None,error='') for key,a in adapters.items()}
        self.restarts={key:dict(attempts=0,next_at=None,stable_since=None) for key in adapters}

    def start(self):
        with self.condition:
            if self.started: return
            self.started=True
        def bootstrap():
            for key,a in self.adapters.items():
                if self.closed: return
                try:
                    if self.config['autostart']:
                        a.start()
                        if self.closed: a.close()
                    else: a.probe()
                except Exception:
                    self.models[key]['error']='Сервис не запущен; проверьте путь, команду и модель'
            while not self.stop_event.wait(1):
                try: self.maintenance(self.clock())
                except Exception: pass
        self.thread=threading.Thread(target=bootstrap,daemon=True,name='model-manager'); self.thread.start()

    def _uses_cuda(self,key):
        device=self.config['services'].get(key,{}).get('device',self.config['device'])
        selected=getattr(self.adapters[key],'selected_device',None)
        if selected:device=selected
        return device.startswith('cuda') or device=='auto' and any(g.get('backend')=='cuda' for g in self.hardware.get('gpus',[]))

    def _budget_known(self,key):
        c=self.config['services'].get(key,{})
        return c.get('estimated_ram_mb') is not None and (not self._uses_cuda(key) or c.get('estimated_vram_mb') is not None)

    def _memory_fits(self,key):
        s=self.config['services'].get(key,{})
        estimate=s.get('estimated_ram_mb'); available=self.hardware.get('ram_available_mb')
        pending=[k for k,m in self.models.items() if k!=key and m['active_leases'] and m['state']=='loading']
        if available is not None:available-=sum(self.config['services'].get(k,{}).get('estimated_ram_mb') or 0 for k in pending)
        if estimate is not None and available is not None and estimate+self.config['ram_reserve_mb']>available: return False
        if self._uses_cuda(key):
            estimate=s.get('estimated_vram_mb'); gpus=self.hardware.get('gpus',[])
            free=next((g.get('available_mb') for g in gpus if g.get('backend')=='cuda'),None)
            if free is not None:free-=sum(self.config['services'].get(k,{}).get('estimated_vram_mb') or 0 for k in pending if self._uses_cuda(k))
            if estimate is not None and free is not None and estimate+self.config['vram_reserve_mb']>free: return False
        return True

    def _unload(self,key):
        model=self.models[key]; adapter=self.adapters[key]
        if model['active_leases'] or not adapter.snapshot().get('capabilities',{}).get('unload'): return False
        if getattr(adapter,'model_state','unknown') not in ('loaded','unknown'): return False
        model['state']='unloading'
        try:
            if adapter.unload(key): model['state']='unloaded'; return True
            model['state']=getattr(adapter,'model_state','unknown')
        except Exception:
            model['state']='failed'; model['error']='Не удалось освободить модель'
        return False

    @contextmanager
    def lease(self,model_id: str,operation: str,*,cancel_event=None):
        if model_id not in self.adapters: raise RuntimeError('Сервис модели отключён или не настроен: '+model_id)
        ticket={'request_id':secrets.token_hex(8),'model_id':model_id,'operation':operation,'enqueued':self.clock()}
        deadline=time.monotonic()+self.config['queue_timeout_seconds']
        oom=False; admitted=False; adapter=self.adapters[model_id]; model=self.models[model_id]
        try:
            with self.condition:
                self.queue.append(ticket)
                while True:
                    if cancel_event is not None and cancel_event.is_set(): raise RuntimeError('Обработка остановлена')
                    if self.closed: raise RuntimeError('Model Manager завершает работу')
                    fifo=not self.config['heavy_queue_enabled'] or (self.queue and self.queue[0] is ticket)
                    capacity=not self.config['heavy_queue_enabled'] or self.active<self.config['max_heavy_tasks']
                    if fifo and capacity and not model['active_leases']:
                        if self.hardware_probe: self.hardware=self.hardware_probe()
                        unknown_serial=self.active and (not self._budget_known(model_id) or any(m['active_leases'] and not self._budget_known(k) for k,m in self.models.items()))
                        if not self._memory_fits(model_id):
                            for key in self.models:
                                if key!=model_id: self._unload(key)
                            if self.hardware_probe: self.hardware=self.hardware_probe()
                        if not unknown_serial and self._memory_fits(model_id):
                            self.queue.remove(ticket); self.active+=1; model['active_leases']=1; admitted=True
                            if getattr(adapter,'model_state','unknown')!='loaded':model['state']='loading'
                            break
                    remaining=deadline-time.monotonic()
                    if remaining<=0: raise TimeoutError('Истекло ожидание ресурсов; проверьте RAM/VRAM и очередь')
                    self.condition.wait(min(remaining,.5))
            if self.closed: raise RuntimeError('Model Manager завершает работу')
            process=getattr(adapter,'process',None)
            if process is not None and process.poll() is not None: adapter.model_state='unloaded'
            if getattr(adapter,'model_state','unknown')!='loaded':
                model['state']='loading'
                adapter.load(model_id,self.config['device'])
            if self.closed:
                adapter.close()
                raise RuntimeError('Model Manager завершает работу')
            if cancel_event is not None and cancel_event.is_set(): raise RuntimeError('Обработка остановлена')
            model['state']='busy'; model['device']=getattr(adapter,'selected_device',None)
            model['error']=''
            yield Lease(adapter,model_id,operation,self)
        except Exception as exc:
            oom=isinstance(exc,MemoryError) or any(term in str(exc).lower() for term in ('out of memory','outofmemory','cuda_error_out_of_memory'))
            if admitted:
                if cancel_event is not None and cancel_event.is_set():
                    model['state']=getattr(adapter,'model_state','unknown'); model['error']=''
                else:
                    model['state']='failed'; model['error']=sanitized_error(exc)
            raise
        finally:
            with self.condition:
                if ticket in self.queue: self.queue.remove(ticket)
                if admitted:
                    self.active-=1; model['active_leases']=0; model['last_used']=self.clock()
                    if model['state']!='failed': model['state']=getattr(adapter,'model_state','unknown')
                    if not self.config['reuse_models']: self._unload(model_id)
                    if oom:
                        for key in self.models:self._unload(key)
                self.condition.notify_all()

    def maintenance(self,now: float):
        pending=[]
        with self.condition:
            if self.closed: return
            for key,model in self.models.items():
                if model['active_leases']: continue
                idle=self.config['idle_timeout_seconds']
                if idle and model['last_used'] is not None and now-model['last_used']>=idle: self._unload(key)
                adapter=self.adapters[key]; process=getattr(adapter,'process',None)
                # A worker deliberately stopped by idle eviction is not a crash.
                if getattr(adapter,'state','')=='stopped': continue
                if process is None: continue  # External processes are never restarted.
                state=self.restarts[key]
                if process.poll() is None and adapter.state=='ready':
                    if state['stable_since'] is None: state['stable_since']=now
                    if now-state['stable_since']>=self.config['restart_stable_seconds']: state.update(attempts=0,next_at=None)
                    continue
                state['stable_since']=None
                if state['attempts']>=self.config['restart_limit']: continue
                delays=self.config['restart_backoff_seconds']
                if state['next_at'] is None:
                    state['next_at']=now+delays[min(state['attempts'],len(delays)-1)]; continue
                if now<state['next_at']: continue
                state['attempts']+=1; state['next_at']=None
                pending.append((adapter,model))
            self.condition.notify_all()
        # Slow health/start checks must never hold the snapshot/queue lock.
        for adapter,model in pending:
            if self.closed: break
            try:
                adapter.start(); model['state']=getattr(adapter,'model_state','unknown')
                if self.closed: adapter.close()
            except Exception:
                model['state']='failed'; model['error']='Не удалось перезапустить сервис'

    def snapshot(self) -> dict:
        with self.condition:
            return copy.deepcopy({'hardware':self.hardware,'services':[a.snapshot() | {'restart_attempts':self.restarts[k]['attempts']} for k,a in self.adapters.items()],
                'models':list(self.models.values()),'queue':{'active':self.active,'waiting':self.queue},'closed':self.closed})

    def register_process(self,process):
        from runtime_adapters import stop_process
        with self.condition:
            if self.closed:
                stop_process(process,1)
                raise RuntimeError('Model Manager завершает работу')
            self.processes.add(process)

    def unregister_process(self,process):
        with self.condition: self.processes.discard(process)

    def close(self):
        with self.condition:
            if self.closed: return
            self.closed=True; self.stop_event.set(); self.condition.notify_all()
        from runtime_adapters import stop_process
        for process in list(self.processes):
            stop_process(process,self.config['shutdown_grace_seconds'])
        if self.config['stop_owned_on_exit']:
            for adapter in self.adapters.values(): adapter.close()
