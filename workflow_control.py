"""Per-workflow cancellation; never stop another workflow's processes."""
import threading
from runtime_adapters import stop_process

class WorkflowCancelled(Exception):
    pass

class Control:
    def __init__(self):
        self.cancel=threading.Event()
        self.lock=threading.RLock()
        self.processes=set()
    def check(self):
        if self.cancel.is_set():raise WorkflowCancelled('Обработка остановлена')
    def register(self,process):
        with self.lock:
            self.processes.add(process)
            if self.cancel.is_set():stop_process(process,1)
    def unregister(self,process):
        with self.lock:self.processes.discard(process)
    def stop(self):
        self.cancel.set()
        with self.lock:processes=list(self.processes)
        for process in processes:stop_process(process,1)

local=threading.local()
def current():return getattr(local,'control',None)
def checkpoint():
    control=current()
    if control:control.check()
