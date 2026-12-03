"""Executed with Voice Studio's Python so gradio_client needn't be installed here."""
import json
import re
import signal
import shutil
import sys
import time
from pathlib import Path


def synthesize(c, client_factory=None, file_handler=None):
    try:
        return _synthesize_once(c,client_factory,file_handler)
    except Exception as exc:
        if c.get('gradio_device')!='GPU' or 'Iris Xe недоступна' not in str(exc):
            raise
        if c.get('progress_file'):
            Path(c['progress_file']).write_text(json.dumps({
                'status':'STARTING','message':'Iris Xe недоступна. Запускаем озвучку на CPU.',
                'updated':time.time()},ensure_ascii=False))
        result=_synthesize_once(c|{'gradio_device':'CPU'},client_factory,file_handler)
        result['status']+=' · CPU (Iris Xe недоступна)'
        return result


def _synthesize_once(c, client_factory=None, file_handler=None):
    if client_factory is None:
        from gradio_client import Client, handle_file
        client_factory, file_handler = Client, handle_file
    reference = Path(c['reference_audio']).expanduser()
    if not reference.is_absolute():
        reference = Path(c['root']) / reference
    if not reference.is_file():
        raise ValueError('Не найден файл образца голоса. Укажите абсолютный путь в настройках.')
    spoken_text = c['text']
    if c['gradio_model'] == 'Base 1.7B · по образцу':
        # The approved Russian reading joins the particle only in the synthesis input.
        spoken_text = re.sub(r'\b(как)[-‐‑](то)\b', r'\1\2', spoken_text, flags=re.IGNORECASE)
    client = client_factory(c['tts_url'], verbose=False)
    job = client.submit(
        spoken_text, c['voice'], c['gradio_device'], int(c['gradio_seed']),
        c['gradio_mode'], c['gradio_profile'], c['gradio_model'],
        c['instructions'], c['voice_description'], file_handler(str(reference)),
        c['reference_text'], api_name='/synthesize',
    )
    deadline = time.monotonic() + 1740
    try:
        while not job.done():
            if time.monotonic() > deadline:
                raise TimeoutError('Qwen не завершил задачу за 29 минут. Проверьте очередь Voice Studio.')
            if c.get('progress_file'):
                state = job.status()
                details = [p.desc for p in state.progress_data or [] if p.desc]
                report = {'status': str(state.code), 'message': details[-1] if details else 'Ожидаем Qwen Voice Studio',
                          'rank': state.rank, 'updated': time.time()}
                Path(c['progress_file']).write_text(json.dumps(report, ensure_ascii=False))
            time.sleep(1)
        wav, status = job.result()
    finally:
        if not job.done():
            job.cancel()  # Cancels only this request, never another user's /stop.
    if isinstance(wav, dict):
        wav = wav.get('path') or wav.get('name')
    if not wav or not Path(wav).is_file():
        raise ValueError('Voice Studio не вернула WAV. ' + str(status)[:300])
    shutil.copyfile(wav, c['output'])
    return {'output': c['output'], 'status': str(status)}


if __name__ == '__main__':
    def terminate(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, terminate)
    try:
        print(json.dumps(synthesize(json.load(sys.stdin))))
    except KeyboardInterrupt:
        print('Клиент озвучки остановлен', file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        # Avoid dumping a stack trace with request internals.
        print(str(exc)[:700], file=sys.stderr)
        sys.exit(1)
