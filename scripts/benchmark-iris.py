#!/usr/bin/env python3
"""Host-only, isolated Ollama Vulkan/CPU benchmark; leaves main service untouched."""
import copy
import argparse
import datetime
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def diagnostic_cases():
    """Same factual task, with format as the only plain/schema difference."""
    payload = {
        'model': 'qwen2.5-coder:7b', 'stream': True, 'keep_alive': 0,
        'messages': [
            {'role': 'system', 'content': 'Отвечай кратко по-русски, используя только данные задачи.'},
            {'role': 'user', 'content':
             'Анна купила 3 яблока. Борис дал ей ещё 2 яблока. Затем Анна съела 1 яблоко. '
             'Сколько яблок осталось у Анны? Укажи число и коротко объясни вычисление.'}],
        'options': {'num_ctx': 4096, 'num_predict': 96, 'temperature': 0, 'seed': 42}}
    schema = copy.deepcopy(payload)
    schema['format'] = {'type': 'object', 'properties': {
        'answer': {'type': 'string'}}, 'required': ['answer'], 'additionalProperties': False}
    return [('plain_1', payload), ('plain_2', copy.deepcopy(payload)), ('schema', schema)]


def request(base, route, payload=None, timeout=5):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(base + route, data=data,
                                 headers={'Content-Type': 'application/json'})
    return urllib.request.urlopen(req, timeout=timeout)


def measure(base, payload):
    started = time.monotonic()
    result = {'status': 'running', 'content': '', 'first_token_seconds': None}
    # A worker observes actual residency during streaming, before keep_alive=0 unload.
    import threading
    stopped = threading.Event()
    samples = []

    def observe():
        while not stopped.wait(1):
            try:
                with request(base, '/api/ps') as response:
                    models = json.load(response).get('models', [])
                if models:
                    samples.append({'seconds': round(time.monotonic()-started, 3),
                                    'models': models})
            except Exception:
                pass

    thread = threading.Thread(target=observe, daemon=True)
    thread.start()
    try:
        with request(base, '/api/chat', payload, timeout=600) as response:
            for line in response:
                row = json.loads(line)
                if row.get('error'):
                    raise RuntimeError(row['error'])
                content = row.get('message', {}).get('content', '')
                if content and result['first_token_seconds'] is None:
                    result['first_token_seconds'] = round(time.monotonic()-started, 3)
                    print('  Первый токен получен', flush=True)
                result['content'] += content
                if row.get('done'):
                    result['status'] = 'completed'
                    for key in ('total_duration', 'load_duration', 'prompt_eval_count',
                                'prompt_eval_duration', 'eval_count', 'eval_duration'):
                        result[key] = row.get(key)
        if result['status'] != 'completed':
            raise RuntimeError('Stream ended without done=true')
    except Exception as exc:
        result['status'] = 'error'
        result['error'] = str(exc)
    finally:
        stopped.set()
        thread.join(timeout=6)
    result['wall_seconds'] = round(time.monotonic()-started, 3)
    result['residency_samples'] = samples
    result['gpu_bytes_peak'] = max((m.get('size_vram', 0)
        for sample in samples for m in sample['models']), default=0)
    if result.get('eval_duration'):
        result['tokens_per_second'] = result['eval_count']*1e9/result['eval_duration']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--diagnose', action='store_true',
                        help='Короткий запрос: два повтора без схемы и один со схемой на каждом устройстве')
    args = parser.parse_args()
    if not Path('/dev/dri').is_dir():
        raise SystemExit('Нет /dev/dri. Запусти этот скрипт в обычном терминале ноутбука.')
    executable = shutil.which('ollama')
    if not executable:
        raise SystemExit('ollama не найден в PATH')
    store = Path('/usr/share/ollama/.ollama/models')
    manifest = store/'manifests/registry.ollama.ai/library/qwen2.5-coder/7b'
    if not manifest.is_file():
        raise SystemExit('Не найдены установленные веса qwen2.5-coder:7b; скачивание не выполнялось.')
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output = ROOT/'docs/benchmarks'/(('iris-7b-diagnostic-' if args.diagnose else 'iris-7b-')+stamp)
    output.mkdir(parents=True)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    env = os.environ.copy()
    env.update(OLLAMA_HOST=f'127.0.0.1:{port}', OLLAMA_MODELS=str(store),
               OLLAMA_VULKAN='1', OLLAMA_DEBUG='1', OLLAMA_MAX_LOADED_MODELS='1',
               OLLAMA_NUM_PARALLEL='1')
    # Never inherit a stale GPU selector from an unrelated shell experiment.
    env.pop('GGML_VK_VISIBLE_DEVICES', None)
    report = {'model': 'qwen2.5-coder:7b', 'timestamp_utc': stamp,
              'device_nodes': [str(p) for p in Path('/dev/dri').iterdir()],
              'main_service_modified': False, 'runs': {}}
    cases = diagnostic_cases() if args.diagnose else [('smart_clips', json.loads(
        (ROOT/'docs/benchmarks/2026-11-27-smart-clips-request.json').read_text()))]
    report['test_kind'] = 'short_fixed_seed' if args.diagnose else 'smart_clips'
    report['requests'] = dict(cases)
    if args.diagnose:
        report['expected_answer'] = '4 яблока: 3 + 2 - 1 = 4'
    process = None
    try:
        with (output/'ollama.log').open('w') as log:
            process = subprocess.Popen([executable, 'serve'], env=env, stdout=log,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            for _ in range(120):
                if process.poll() is not None:
                    raise RuntimeError('Тестовый Ollama завершился; смотри ollama.log')
                try:
                    with request(base, '/api/version') as response:
                        report['version'] = json.load(response)
                    break
                except Exception:
                    time.sleep(.5)
            else:
                raise RuntimeError('Тестовый Ollama не запустился за 60 секунд')
            for mode, case_name, payload in [(mode, name, body)
                    for mode in ('vulkan', 'cpu') for name, body in cases]:
                key = mode+'_'+case_name if args.diagnose else mode
                print(f'Проверка {key}: один запрос, до 10 минут ожидания ответа.', flush=True)
                body = copy.deepcopy(payload)
                if mode == 'cpu':
                    body['options']['num_gpu'] = 0
                result = measure(base, body)
                report['runs'][key] = result
                (output/'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
                print(f"  {result['status']}, {result['wall_seconds']} с, GPU bytes={result['gpu_bytes_peak']}", flush=True)
                if args.diagnose:
                    print('  Ответ: '+result['content'], flush=True)
                # Ensure the prior runner is gone even after a failed stream.
                with request(base, '/api/generate', {'model': payload['model'], 'keep_alive': 0}, timeout=60) as response:
                    response.read()
    except Exception as exc:
        report['error'] = str(exc)
        print(str(exc), flush=True)
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        (output/'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
        print(f'Результаты: {output}', flush=True)
    vulkan_runs = [run for name, run in report['runs'].items() if name.startswith('vulkan')]
    if not vulkan_runs or any(not run.get('gpu_bytes_peak') for run in vulkan_runs):
        print('GPU offload НЕ подтверждён. Этот запуск нельзя считать замером Iris.', flush=True)
    print('Для подтверждения Iris также проверь имя Intel GPU и offloaded layers в ollama.log.', flush=True)


if __name__ == '__main__':
    main()
