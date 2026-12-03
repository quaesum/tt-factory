"""Best effort hardware inventory. A GPU inventory is not engine support."""
import glob
import os
from pathlib import Path
import platform
import subprocess

def detect_hardware() -> dict:
    r={'cpu':platform.processor() or platform.machine(),'cpu_count':os.cpu_count(),
       'ram_total_mb':None,'ram_available_mb':None,'gpus':[],'warnings':[]}
    try:
        mem={line.split(':')[0]:int(line.split()[1])/1024 for line in Path('/proc/meminfo').read_text().splitlines()}
        r.update(ram_total_mb=round(mem['MemTotal']),ram_available_mb=round(mem['MemAvailable']))
    except (OSError,ValueError,KeyError): r['warnings'].append('Объём RAM недоступен')
    try:
        p=subprocess.run(['nvidia-smi','--query-gpu=name,memory.total,memory.free','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=2)
        if p.returncode==0:
            for line in p.stdout.splitlines():
                name,total,free=line.rsplit(',',2)
                r['gpus'].append(dict(name=name.strip(),backend='cuda',total_mb=int(total),available_mb=int(free),supported=False))
    except (OSError,ValueError,subprocess.TimeoutExpired): pass
    for card in glob.glob('/sys/class/drm/card[0-9]*/device/vendor'):
        try:
            vendor=Path(card).read_text().strip()
            if vendor=='0x10de' and any(g['backend']=='cuda' for g in r['gpus']): continue
            r['gpus'].append(dict(name={'0x8086':'Intel GPU','0x1002':'AMD GPU','0x10de':'NVIDIA GPU'}.get(vendor,'GPU'),backend='unverified',total_mb=None,available_mb=None,supported=False))
        except OSError: pass
    return r
