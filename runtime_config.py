"""Validated runtime configuration; no engine imports or side effects."""
import copy
import math
from urllib.parse import urlparse

DEFAULT_RUNTIME = dict(autostart=True, device='auto', idle_timeout_seconds=300,
    reuse_models=True, heavy_queue_enabled=True, max_heavy_tasks=1,
    queue_timeout_seconds=1800, restart_limit=3, restart_backoff_seconds=[1,2,4],
    restart_stable_seconds=60, stop_owned_on_exit=True, shutdown_grace_seconds=10,
    allow_model_download=False, ram_reserve_mb=2048, vram_reserve_mb=512, services={})
RANGES = dict(idle_timeout_seconds=(0,86400),max_heavy_tasks=(1,8),
    queue_timeout_seconds=(1,86400),restart_limit=(0,10),restart_stable_seconds=(1,3600),
    shutdown_grace_seconds=(1,120),ram_reserve_mb=(0,1048576),vram_reserve_mb=(0,1048576))
SERVICE_FIELDS={'enabled','argv','cwd','endpoint','health_timeout','start_timeout','model',
    'estimated_ram_mb','estimated_vram_mb','backend','python','cache','device','compute_type'}

def validate_runtime_config(body: dict) -> dict:
    if not isinstance(body,dict) or body.keys()-DEFAULT_RUNTIME.keys():
        raise ValueError('Неизвестные настройки Model Manager')
    c=copy.deepcopy(DEFAULT_RUNTIME | body)
    for key,default in DEFAULT_RUNTIME.items():
        value=c[key]
        if type(default) is bool and type(value) is not bool:
            raise ValueError(f'{key}: требуется boolean')
    for key,(low,high) in RANGES.items():
        if type(c[key]) is not int or not low<=c[key]<=high:
            raise ValueError(f'{key}: целое число {low}..{high}')
    if not isinstance(c['device'],str) or not c['device'].strip() or len(c['device'])>80:
        raise ValueError('Неверное устройство')
    bs=c['restart_backoff_seconds']
    if not isinstance(bs,list) or not bs or len(bs)>20 or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<v<=3600 for v in bs):
        raise ValueError('Неверные интервалы повторного запуска')
    if not isinstance(c['services'],dict) or c['services'].keys()-{'llm','tts','asr','cv'}:
        raise ValueError('Неизвестные сервисы')
    for key,s in c['services'].items():
        if not isinstance(s,dict) or s.keys()-SERVICE_FIELDS:
            raise ValueError(f'{key}: неизвестные параметры сервиса')
        if 'enabled' in s and type(s['enabled']) is not bool:
            raise ValueError('enabled: требуется boolean')
        if 'argv' in s and (not isinstance(s['argv'],list) or not s['argv'] or any(not isinstance(x,str) or not x or '\0' in x for x in s['argv'])):
            raise ValueError('Команда запуска должна быть непустым argv, не shell-строкой')
        for field in ('cwd','endpoint','model','backend','python','cache','device','compute_type'):
            if field in s and (not isinstance(s[field],str) or not s[field] or '\0' in s[field]):
                raise ValueError(f'{key}.{field}: требуется текст')
        if s.get('endpoint'):
            u=urlparse(s['endpoint'])
            if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:
                raise ValueError('Нужен URL http(s) без пароля')
        for field in ('health_timeout','start_timeout','estimated_ram_mb','estimated_vram_mb'):
            if field not in s or (s[field] is None and field.startswith('estimated_')): continue
            v=s[field]
            if type(v) not in (int,float) or not math.isfinite(v) or v<0 or (field.endswith('timeout') and not 0<v<=3600):
                raise ValueError(f'{key}.{field}: неверное число')
            if field.startswith('estimated_') and type(v) is not int:
                raise ValueError(f'{key}.{field}: требуется целое число')
    return c
