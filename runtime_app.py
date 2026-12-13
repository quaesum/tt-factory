"""Bind the generic manager to TT Factory without importing server."""
from pathlib import Path
import shutil
from urllib.parse import urlparse
from model_manager import ModelManager
from runtime_config import validate_runtime_config
from runtime_adapters import ServiceAdapter,WorkerAdapter,FunctionAdapter
from runtime_hardware import detect_hardware


def discover_services(settings):
    """First-run defaults only when the installed executable/entrypoint is verified."""
    services={}
    url=urlparse(settings['llm_url'])
    binary=shutil.which('ollama')
    if binary and url.hostname in ('127.0.0.1','localhost') and (url.port or 80)==11434:
        services['llm']={'argv':[binary,'serve'],'backend':'ollama'}
    if settings.get('tts_adapter')=='gradio':
        reference=Path(settings['reference_audio']).expanduser()
        python=Path(settings['gradio_python']).expanduser()
        if reference.is_absolute() and python.is_absolute() and len(reference.parents)>1:
            entrypoint=reference.parents[1]/'app.py'
            endpoint=urlparse(settings['tts_url'])
            if python.is_file() and entrypoint.is_file() and endpoint.hostname in ('127.0.0.1','localhost') and endpoint.port==7865:
                content=entrypoint.read_text()
                if 'qwen_tts' in content and 'server_port=7865' in content.replace(' ',''):
                    services['tts']={'argv':[str(python),'-u',str(entrypoint)],'cwd':str(entrypoint.parent),'start_timeout':180}
    return services


def build_runtime(root: Path,data: Path,settings: dict,request,run=None):
    c=validate_runtime_config(settings.get('runtime',{}))
    def callback(operation,payload): return payload['call']()
    discovered=discover_services(settings)
    services={key:discovered.get(key,{})|c['services'].get(key,{}) for key in discovered.keys()|c['services'].keys()}
    adapters={}
    for key,url in (('llm',settings['llm_url']),('tts',settings['tts_url'])):
        cfg={'endpoint':url}|services.get(key,{})
        if not cfg.get('enabled',True): continue
        if key=='llm':
            def chat(operation,payload):
                if 'call' in payload: return payload['call']()
                import os
                headers={'Authorization':'Bearer '+os.environ['LLM_API_KEY']} if os.environ.get('LLM_API_KEY') else {}
                return request(settings['llm_url'].rstrip('/')+'/chat/completions',{'model':settings.get('clip_llm_model') or settings['llm_model']}|payload,headers=headers,timeout=600)
            invoke=chat
        else: invoke=callback
        if key=='tts' and settings.get('tts_adapter') in ('openai','openrouter'):
            adapters[key]=FunctionAdapter(key,callback)
        else:
            def health(url,timeout=3,service=key):
                import os
                name='LLM_API_KEY' if service=='llm' else 'TTS_API_KEY'
                headers={'Authorization':'Bearer '+os.environ[name]} if os.environ.get(name) else {}
                return request(url,headers=headers,timeout=timeout)
            adapters[key]=ServiceAdapter(key,cfg,transport=health,invoke=invoke)
    cfg={'model':settings['whisper_model'],'cache':str(data/'models'),'allow_model_download':c['allow_model_download']}|services.get('asr',{})
    if cfg.get('enabled',True):
        if settings['asr_adapter']=='local':
            python=Path(cfg.get('python',settings['asr_python'])).expanduser()
            if not python.is_absolute(): python=root/python
            cfg.setdefault('argv',[str(python),'-u',str(root/'asr_worker.py')]);cfg.setdefault('cwd',str(root))
            adapters['asr']=WorkerAdapter('asr',cfg)
        else:
            def http_asr(operation,payload):
                if 'call' in payload: return payload['call']()
                from http_asr import transcribe_source_http
                def media_command(args):
                    if run is not None:return run(args)
                    import subprocess
                    p=subprocess.run(args,capture_output=True,timeout=1800)
                    if p.returncode:raise RuntimeError('Не удалось извлечь аудио для HTTP ASR')
                    return p.stdout
                return transcribe_source_http(settings,payload,media_command,data/'tmp')
            adapters['asr']=FunctionAdapter('asr',http_asr)
    if services.get('cv',{}).get('enabled',False):
        cfg=dict(services['cv']);cfg.setdefault('argv',[cfg.get('python',str(root/'tools/cv/bin/python')),'-u',str(root/'cv_worker.py')])
        cfg.setdefault('model','opencv-haar');cfg.setdefault('cwd',str(root))
        adapters['cv']=WorkerAdapter('cv',cfg)
    adapters['ffmpeg']=FunctionAdapter('ffmpeg',callback)
    manager=ModelManager(c,adapters,detect_hardware(),hardware_probe=detect_hardware)
    manager.analysis_identity={'model':settings.get('clip_llm_model') or settings['llm_model'],'endpoint':settings['llm_url']}
    manager.suggestion_format=settings.get('llm_format','schema')
    return manager
