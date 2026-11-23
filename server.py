"""Local content workflow studio. Python 3.11+, no Python dependencies."""
import argparse
import base64
import binascii
from contextlib import contextmanager
import difflib
import hashlib
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ['PATH'] = str(ROOT / 'tools' / 'bin') + os.pathsep + os.environ.get('PATH', '')
DATA = Path(os.environ.get('TT_DATA_DIR', ROOT / 'data')).resolve()
LOCK = threading.RLock()
ACTIVE = set()
VOICE_ACTIVE = set()
SESSION = secrets.token_urlsafe(32)
DEFAULTS = {
    'llm_url': 'http://127.0.0.1:11434/v1', 'llm_model': 'qwen3:8b', 'llm_format': 'schema',
    'tts_url': 'http://127.0.0.1:7865/', 'tts_adapter': 'gradio',
    'gradio_python': 'work/qwen3-venv/bin/python', 'gradio_device': 'GPU',
    'gradio_seed': 137, 'gradio_mode': 'continuous', 'gradio_profile': 'eco',
    'gradio_model': 'Base 1.7B · по образцу',
    'reference_audio': 'outputs/qwen-studio/references/control-female.wav',
    'reference_text': 'Сегодня я вернулась домой раньше обычного. На кухне горел свет.',
    'voice_description': '',
    'tts_model': 'Qwen3-TTS-12Hz-1.7B-Base', 'voice': 'vivian',
    'speed': 1.0, 'instructions': '',
    'asr_url': 'http://127.0.0.1:8000/v1/audio/transcriptions', 'asr_model': 'whisper-1',
    'asr_adapter': 'local', 'asr_python': 'tools/asr/bin/python', 'whisper_model': 'small',
    'language': 'ru', 'wer_threshold': 0.12,
}


class AppError(Exception):
    pass


@contextmanager
def db():
    con = sqlite3.connect(DATA / 'studio.sqlite3', timeout=30)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / 'media').mkdir(exist_ok=True)
    with db() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS transfers(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS voices(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        ''')
    # A killed process must never leave work displayed as running.
    for w in workflows():
        if w.get('running'):
            w['running'] = False
            w['error'] = 'Обработка прервана перезапуском. Запустите этап повторно.'
            save(w)
    for t in transfers():
        if t['status'] not in ('ready', 'failed'):
            update_transfer(t['id'], status='failed', error='Загрузка прервана перезапуском сервера. Повторите её.')
    for v in voices():
        if v.get('status') == 'running':
            v.update(status='failed', error='Пробная озвучка прервана перезапуском. Запустите её повторно.')
            save_voice(v)


def uid():
    return secrets.token_hex(8)


def transfers():
    with db() as con:
        return [json.loads(r['body']) for r in con.execute('SELECT body FROM transfers ORDER BY rowid DESC LIMIT 30')]


def create_transfer(tid, name, kind, total=None):
    tid = tid or uid()
    if not isinstance(tid, str) or not re.fullmatch(r'[a-f0-9]{16}', tid):
        raise AppError('Некорректный ID загрузки')
    t = {'id': tid, 'name': name, 'kind': kind, 'status': 'uploading' if kind == 'file' else 'preparing',
         'downloaded': 0, 'total': total, 'speed': None, 'eta': None, 'error': '', 'created': time.time()}
    try:
        with db() as con:
            con.execute('INSERT INTO transfers VALUES (?,?)', (tid, json.dumps(t, ensure_ascii=False)))
    except sqlite3.IntegrityError:
        raise AppError('Такая загрузка уже существует. Обновите страницу и повторите.') from None
    return t


def update_transfer(tid, **fields):
    with db() as con:
        row = con.execute('SELECT body FROM transfers WHERE id=?', (tid,)).fetchone()
        if not row:
            return
        t = json.loads(row['body']) | fields | {'updated': time.time()}
        con.execute('UPDATE transfers SET body=? WHERE id=?', (json.dumps(t, ensure_ascii=False), tid))


def download_progress(tid, line):
    if not line.startswith('TT_PROGRESS:'):
        return
    try:
        p = json.loads(line[len('TT_PROGRESS:'):])
        def positive(value):
            return value if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0 else None
        update_transfer(tid, status='downloading', downloaded=positive(p.get('downloaded_bytes')) or 0,
                        total=positive(p.get('total_bytes')) or positive(p.get('total_bytes_estimate')),
                        speed=positive(p.get('speed')), eta=positive(p.get('eta')))
    except (ValueError, TypeError, AttributeError):
        pass


def download_asset(body):
    url = validate_url(body.get('url', ''))
    title = text(body.get('name') or 'Видео по ссылке', 'Название видео', 180)
    category = body.get('category', 'unboxing')
    if category not in ('unboxing', 'repair'):
        raise AppError('Неизвестная категория')
    t = create_transfer(body.get('transfer_id'), title, 'url')
    target = media_path(uid() + '.mp4')
    try:
        try:
            process = subprocess.Popen(['yt-dlp', '--no-playlist', '--max-filesize', '1G', '--socket-timeout', '30',
                '--restrict-filenames', '--newline', '--no-colors', '--progress', '--progress-template',
                'download:TT_PROGRESS:%(progress)j', '-f', 'bv[ext=mp4]/bv', '--merge-output-format', 'mp4',
                '-o', str(target), '--', url], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        except FileNotFoundError:
            raise AppError('Не установлен yt-dlp. См. README → зависимости.') from None
        expired = threading.Event()
        def timeout():
            expired.set()
            process.kill()
        timer = threading.Timer(600, timeout)
        timer.start()
        output = ''
        try:
            for line in process.stdout:
                if line.startswith('TT_PROGRESS:'):
                    download_progress(t['id'], line)
                else:
                    output = (output + line)[-1200:]
            code = process.wait()
        finally:
            timer.cancel()
            process.stdout.close()
            if process.poll() is None:
                process.kill()
            process.wait()
        if expired.is_set():
            raise AppError('Превышено время скачивания видео (10 минут). Повторите загрузку.')
        if code:
            raise AppError('Не удалось скачать видео: ' + output.strip())
        update_transfer(t['id'], status='checking', speed=None, eta=None)
        a = make_asset(target, title, category)
        update_transfer(t['id'], status='ready', asset_id=a['id'], downloaded=target.stat().st_size,
                        total=target.stat().st_size)
        return a
    except Exception as exc:
        target.unlink(missing_ok=True)
        update_transfer(t['id'], status='failed', error=str(exc) if isinstance(exc, AppError) else 'Не удалось обработать видео')
        raise


def workflows():
    with db() as con:
        return [json.loads(r['body']) for r in con.execute('SELECT body FROM workflows ORDER BY rowid DESC')]


def load(wid):
    with db() as con:
        row = con.execute('SELECT body FROM workflows WHERE id=?', (wid,)).fetchone()
    if not row:
        raise AppError('Workflow не найден')
    return json.loads(row['body'])


def save(w):
    w['updated'] = time.time()
    with db() as con:
        con.execute('INSERT OR REPLACE INTO workflows VALUES (?,?)', (w['id'], json.dumps(w, ensure_ascii=False)))
    return w


def settings():
    with db() as con:
        row = con.execute('SELECT body FROM settings WHERE id=1').fetchone()
    return DEFAULTS | (json.loads(row['body']) if row else {})


def assets():
    with db() as con:
        return [json.loads(r['body']) for r in con.execute('SELECT body FROM assets ORDER BY rowid DESC')]


def voices():
    with db() as con:
        return [json.loads(r['body']) for r in con.execute('SELECT body FROM voices ORDER BY rowid DESC')]


def load_voice(vid):
    with db() as con:
        row = con.execute('SELECT body FROM voices WHERE id=?', (vid,)).fetchone()
    if not row:
        raise AppError('Голос не найден')
    return json.loads(row['body'])


def save_voice(v):
    with db() as con:
        con.execute('INSERT OR REPLACE INTO voices VALUES (?,?)', (v['id'], json.dumps(v, ensure_ascii=False)))
    return v


def create_voice(source, name, reference_text):
    name = text(name, 'Название голоса', 100)
    reference_text = text(reference_text, 'Точная расшифровка', 2000)
    d = duration(source)
    if not 3 <= d <= 30:
        raise AppError('Образец голоса должен длиться от 3 до 30 секунд')
    target = media_path(uid() + '.wav')
    try:
        command(['ffmpeg', '-y', '-v', 'error', '-i', str(source), '-vn', '-ar', '24000', '-ac', '1', '-c:a', 'pcm_s16le', str(target)])
        v = {'id': uid(), 'name': name, 'reference_file': target.name, 'reference_text': reference_text,
             'reference_seconds': d, 'model': 'Base 1.7B · по образцу', 'status': 'reference_ready',
             'preview': None, 'words_per_minute': 132, 'error': '', 'created': time.time()}
        return save_voice(v)
    except Exception:
        target.unlink(missing_ok=True)
        raise


def assign_voice(w, vid):
    v = load_voice(vid)
    w['voice'] = {'voice': 'vivian', 'speed': 1.0, 'instructions': '', 'profile_id': vid,
                  'profile_name': v['name'], 'reference_file': v['reference_file'],
                  'reference_text': v['reference_text'], 'words_per_minute': v['words_per_minute']}


def preview_voice(vid, body):
    content = text(body.get('text'), 'Текст пробы', 1200)
    with LOCK:
        if vid in VOICE_ACTIVE:
            raise AppError('Пробная озвучка уже выполняется')
        v = load_voice(vid)
        v.update(status='running', error='', progress_file=uid() + '.json')
        save_voice(v)
        VOICE_ACTIVE.add(vid)
    def run():
        path = media_path(uid() + '.wav')
        try:
            voice = {'voice': 'vivian', 'speed': 1, 'instructions': '',
                     'reference_file': v['reference_file'], 'reference_text': v['reference_text']}
            d = synthesize_audio(content, voice, path, media_path(v['progress_file']))
            words = story_word_count(content)
            rate = round(words / d * 60)
            v.update(status='ready', preview={'audio': path.name, 'text': content, 'duration': d})
            if words >= 20 and 40 <= rate <= 260:
                v['words_per_minute'] = rate
        except Exception as exc:
            path.unlink(missing_ok=True)
            v.update(status='failed', error=str(exc) if isinstance(exc, AppError) else 'Не удалось создать пробную озвучку')
        finally:
            with LOCK:
                save_voice(v)
                VOICE_ACTIVE.discard(vid)
    threading.Thread(target=run, daemon=True).start()
    return v


def validate_url(url):
    p = urllib.parse.urlparse(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise AppError('Нужен URL http:// или https:// без пароля')
    return url


def number(value, low, high, name):
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise AppError(f'{name}: укажите число')
    if not math.isfinite(result) or not low <= result <= high:
        raise AppError(f'{name}: допустимо от {low} до {high}')
    return result


def text(value, name, limit=20000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise AppError(f'{name}: нужен текст длиной до {limit} символов')
    return value.strip()


def update_settings(body):
    s = settings()
    for k, v in body.items():
        if k not in DEFAULTS:
            raise AppError(f'Неизвестная настройка: {k}')
        if k.endswith('_url'):
            v = validate_url(v)
        elif k == 'speed':
            v = number(v, 0.5, 2, 'Скорость')
        elif k == 'wer_threshold':
            v = number(v, 0, 0.5, 'Порог WER')
        elif k == 'gradio_seed':
            v = int(number(v, 0, 2147483647, 'Seed'))
        elif k in ('instructions', 'voice_description'):
            if not isinstance(v, str) or len(v) > 2000:
                raise AppError('Инструкция должна быть текстом до 2000 символов')
        elif k in ('tts_adapter', 'asr_adapter'):
            if v not in (('gradio', 'openai') if k == 'tts_adapter' else ('local', 'http')):
                raise AppError('Неизвестный адаптер TTS')
        elif k == 'llm_format':
            if v not in ('schema', 'json', 'text'):
                raise AppError('Неизвестный формат ответа LLM')
        else:
            v = text(v, k, 2000)
        s[k] = v
    with db() as con:
        con.execute('INSERT OR REPLACE INTO settings VALUES (1,?)', (json.dumps(s),))
    return s


def create(body):
    raw_count = number(body.get('count', 3), 1, 20, 'Части')
    if not raw_count.is_integer():
        raise AppError('Число частей должно быть целым')
    count = int(raw_count)
    w = {'id': uid(), 'title': text(body.get('title'), 'Название', 140),
         'prompt': text(body.get('prompt'), 'Идея'), 'count': count,
         'seconds': int(number(body.get('seconds', 45), 10, 180, 'Длительность')),
         'category': body.get('category', 'unboxing'), 'asset_id': '',
         'story_provider': body.get('story_provider', 'local'),
         'parts': [], 'running': False, 'stage': '', 'error': '', 'events': [],
         'created': time.time(), 'voice': {k: settings()[k] for k in ('voice', 'speed', 'instructions')}}
    if w['category'] not in ('unboxing', 'repair'):
        raise AppError('Неизвестная категория фона')
    if w['story_provider'] not in ('local', 'chatgpt'):
        raise AppError('Неизвестный генератор истории')
    if body.get('voice_profile_id'):
        assign_voice(w, body['voice_profile_id'])
    return save(w)


def event(w, message):
    w['events'] = (w['events'] + [{'time': time.time(), 'message': message}])[-80:]
    save(w)


def request(url, payload=None, *, raw=None, headers=None, method=None, timeout=300):
    h = dict(headers or {})
    if payload is not None:
        raw = json.dumps(payload).encode()
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(validate_url(url), data=raw, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            return json.loads(data) if 'json' in r.headers.get('Content-Type', '') else data
    except urllib.error.HTTPError as e:
        # Do not leak bearer credentials, provider bodies or signed URLs to the UI.
        raise AppError(f'Сервис ответил HTTP {e.code}. Проверьте настройки и журнал сервиса.') from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise AppError('Сервис недоступен. Проверьте адрес, запуск модели и соединение.') from None


def auth(env):
    token = os.environ.get(env)
    return {'Authorization': f'Bearer {token}'} if token else {}


def command(args, timeout=600):
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise AppError(f'Не установлен {args[0]}. См. README → зависимости.') from None
    except subprocess.TimeoutExpired:
        raise AppError('Превышено время обработки файла') from None
    if r.returncode:
        raise AppError('Ошибка обработки медиа: ' + r.stderr.decode(errors='replace')[-1200:])
    return r.stdout


def duration(path):
    value = command(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(path)])
    return number(value.decode().strip(), 0.05, 86400, 'Длительность медиа')


def media_path(name):
    if not isinstance(name, str) or Path(name).name != name or name.startswith('.'):
        raise AppError('Недопустимое имя файла')
    return DATA / 'media' / name


def make_asset(path, title, category):
    d = duration(path)
    # Reject audio masquerading as a video.
    probe = command(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', str(path)])
    if b'video' not in probe:
        raise AppError('В файле нет видеодорожки')
    a = {'id': uid(), 'name': title[:180], 'file': path.name, 'duration': d,
         'category': category, 'created': time.time()}
    with db() as con:
        con.execute('INSERT INTO assets VALUES (?,?)', (a['id'], json.dumps(a)))
    return a


def normalize(s):
    s = re.sub(r'\[pause\s+\d+(?:ms|s)\]', '', s, flags=re.I)
    return re.findall(r'[\w]+', s.lower().replace('ё', 'е'), re.UNICODE)


def compare(expected, actual):
    a, b = normalize(expected), normalize(actual)
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return round(prev[-1] / max(len(a), 1), 4)


def story_word_count(value):
    value = re.sub(r'\[[^\]\r\n]{1,100}\]', '', value)
    return len(re.findall(r"[^\W_]+(?:[-’'][^\W_]+)*", value, re.UNICODE))


def story_limits(w):
    rate = float(w['voice'].get('words_per_minute', 132))
    speed = w['voice']['speed'] if settings()['tts_adapter'] == 'openai' else 1
    target = max(1, round(w['seconds'] * rate * speed / 60))
    return {'target_words': target, 'min_words': max(1, math.ceil(target * .85)),
            'max_words': math.floor(target * 1.15), 'words_per_minute': rate * speed}


def story_timing(w, value):
    limits = story_limits(w)
    words = story_word_count(value)
    return limits | {'words': words, 'estimated_seconds': round(words / limits['words_per_minute'] * 60),
                     'status': 'short' if words < limits['min_words'] else 'long' if words > limits['max_words'] else 'ok'}


def request_story(w, prompt, count):
    s, limits = settings(), story_limits(w)
    paragraph_count = max(1, math.ceil(limits['target_words'] / 50))
    min_chars = max(30, math.ceil(limits['target_words'] * 6 / paragraph_count))
    max_chars = max(min_chars + 20, math.ceil(limits['target_words'] * 7 / paragraph_count))
    schema = {'type': 'object', 'properties': {'parts': {'type': 'array', 'minItems': count, 'maxItems': count,
              'items': {'type': 'object', 'properties': {
                  'title': {'type': 'string'},
                  'paragraphs': {'type': 'array', 'minItems': paragraph_count, 'maxItems': paragraph_count,
                                 'items': {'type': 'string', 'minLength': min_chars, 'maxLength': max_chars}},
                  'caption': {'type': 'string'}},
                  'required': ['title', 'paragraphs', 'caption'], 'additionalProperties': False}}},
              'required': ['parts'], 'additionalProperties': False}
    prompt += (f'\nФормат ответа: JSON с parts; у каждой части title, paragraphs и caption. '
               f'paragraphs — массив ровно из {paragraph_count} полноценных связанных абзацев, '
               f'по {min_chars}–{max_chars} символов каждый. Суммарно {limits["min_words"]}–{limits["max_words"]} слов В КАЖДОЙ части. '
               'Не нумеруй абзацы, не пиши план и служебные пояснения; это готовая речь рассказчика.')
    payload = {'model': s['llm_model'], 'messages': [
        {'role': 'system', 'content': 'Ты сценарист русскоязычных историй для озвучки. Пиши полноценные сцены с действиями, диалогами и деталями. Соблюдай заданное количество СЛОВ в КАЖДОЙ части. Не выдавай план или пересказ вместо истории. Разделяй текст каждой части на полноценные связанные абзацы. Используй естественные диалоги и описания. Верни только JSON.'},
        {'role': 'user', 'content': prompt}], 'temperature': 0.7,
        'max_tokens': min(24000, max(1800, count * limits['max_words'] * 7 + 300))}
    if s['llm_format'] == 'schema':
        payload['response_format'] = {'type': 'json_schema', 'json_schema': {'name': 'story_parts', 'strict': True, 'schema': schema}}
    elif s['llm_format'] == 'json':
        payload['response_format'] = {'type': 'json_object'}
    result = request(s['llm_url'].rstrip('/') + '/chat/completions', payload, headers=auth('LLM_API_KEY'), timeout=600)
    try:
        choice = result['choices'][0]
        if choice.get('finish_reason') == 'length':
            raise AppError('Модель исчерпала лимит ответа. Уменьшите число частей или выберите другую модель.')
        content = re.sub(r'<think>.*?</think>', '', choice['message']['content'], flags=re.S).strip()
        content = re.sub(r'^```(?:json)?\s*|\s*```$', '', content)
        parts = json.loads(content)['parts']
        if not isinstance(parts, list) or len(parts) != count:
            raise ValueError()
        return [{'title': text(p['title'], 'Заголовок', 200), 'text': text(p['text'] if 'text' in p else '\n\n'.join(p['paragraphs']), 'Текст части', 10000),
                 'caption': text(p['caption'], 'Подпись', 2200)} for p in parts]
    except (KeyError, TypeError, ValueError):
        raise AppError('Модель вернула неверный JSON или число частей. Повторите генерацию.') from None


def fit_story_part(w, parts, index):
    p = dict(parts[index])
    limits = story_limits(w)
    for attempt in range(3):
        timing = story_timing(w, p['text'])
        if timing['status'] == 'ok':
            return p
        if attempt == 2:
            raise AppError(f"Часть {index + 1}: модель вернула {timing['words']} слов, нужно {limits['min_words']}–{limits['max_words']} для ~{w['seconds']} с. Короткий текст не принят; повторите исправление длины.")
        event(w, f"Часть {index + 1}: {timing['words']} слов вместо {limits['min_words']}–{limits['max_words']}. Переписываем текст, попытка {attempt + 1}/2.")
        context = json.dumps([{'part': i + 1, 'title': q['title'], 'text': q['text']} for i, q in enumerate(parts)], ensure_ascii=False)
        prompt = (f"Перепиши ТОЛЬКО часть {index + 1} из {w['count']}. В ней СТРОГО {limits['min_words']}–{limits['max_words']} слов "
                  f"(цель {limits['target_words']} слов, около {w['seconds']} секунд при темпе {limits['words_per_minute']:g} слов/мин). "
                  f"Сейчас в ней {timing['words']} слов. {'Разверни в полноценную сцену: действия, детали, диалоги и развитие конфликта.' if timing['status'] == 'short' else 'Сократи, сохранив основные события и смысл.'} "
                  'Сохрани персонажей, события, начало и конец этой части, связь с соседними частями. Без повторов и искусственного заполнения. '
                  'Не добавляй другие части. Верни JSON {"parts":[{"title":"...","paragraphs":["..."],"caption":"..."}]}. '
                  f"Исходная идея: {w['prompt']}\nКонтекст истории: {context}\nТекущая редакция части: {p['text']}\n"
                  f"{'Добавь ещё примерно ' + str(limits['target_words'] - timing['words']) + ' слов к текущей редакции.' if timing['status'] == 'short' else 'Убери лишние слова из текущей редакции.'}")
        p = request_story(w, prompt, 1)[0]
    raise AssertionError('unreachable')


def generate(w):
    if w['parts']:
        raise AppError('История уже создана. Используйте исправление длины частей или создайте новый workflow.')
    limits = story_limits(w)
    drafts = list(w.get('generation_drafts', []))
    if any(story_timing(w, p['text'])['status'] != 'ok' for p in drafts):
        drafts = []
    for i in range(len(drafts), w['count']):
        context = json.dumps([{'part': k + 1, 'title': p['title'], 'text': p['text']} for k, p in enumerate(drafts[-2:], max(0, len(drafts) - 2))], ensure_ascii=False)
        prompt = (f"Напиши ТОЛЬКО часть {i + 1} из {w['count']} цельной истории на русском. Эта часть должна содержать "
                  f"{limits['min_words']}–{limits['max_words']} слов, цель {limits['target_words']} слов, "
                  f"около {w['seconds']} секунд чтения при {limits['words_per_minute']:g} слов/мин. "
                  'Это объём ОДНОЙ части. Не выдавай аннотацию или план вместо полноценной сцены. '
                  'Развивай сюжет, добавляй действия, диалоги и детали. Сохраняй персонажей и непрерывность с предыдущими частями. '
                  + ('Заверши интригой для следующей части. ' if i + 1 < w['count'] else 'Это последняя часть: дай истории убедительную развязку. ')
                  + f"Идея: {w['prompt']}\nПредыдущие части: {context}")
        event(w, f"Генерация части {i + 1}/{w['count']}: цель {limits['target_words']} слов")
        candidate = request_story(w, prompt, 1)[0]
        fitted = fit_story_part(w, drafts + [candidate], i)
        drafts.append(fitted)
        w['generation_drafts'] = drafts
        event(w, f"Часть {i + 1}/{w['count']} подготовлена: {story_word_count(fitted['text'])} слов")
    w['parts'] = [p | {'id': uid(), 'index': i + 1, 'audio': '', 'check': None, 'video': '', 'draft': None, 'clip': None}
                  for i, p in enumerate(drafts)]
    w.pop('generation_drafts', None)
    event(w, f"История создана: {len(drafts)} части. Объём каждой части проверен.")


def repair_story(w):
    if not w['parts']:
        raise AppError('Сначала создайте историю')
    bad = [i for i, p in enumerate(w['parts']) if story_timing(w, p['text'])['status'] != 'ok']
    if any(w['parts'][i].get('draft') and w['parts'][i]['draft']['status'] != 'local' for i in bad):
        raise AppError('Нельзя переписать уже отправленную публикацию. Создайте копию workflow.')
    # Save originals before replacing any narration; each successful part can resume independently.
    if bad:
        w['story_revisions'] = (w.get('story_revisions', []) + [{'time': time.time(), 'parts': json.loads(json.dumps(w['parts']))}])[-5:]
        save(w)
    for i in bad:
        p = w['parts'][i]
        expanded = fit_story_part(w, w['parts'], i)
        p.update(text=expanded['text'], audio='', check=None, video='', draft=None, clip=None)
        for key in ('duration', 'subtitles', 'speech_progress', 'cover'):
            p.pop(key, None)
        event(w, f"Часть {i + 1}: длина исправлена, {story_word_count(p['text'])} слов")
    event(w, 'Длина всех частей проверена')


def synthesize_audio(content, voice, path, progress_file=None):
    s = settings()
    if voice.get('reference_file'):
        if s['tts_adapter'] != 'gradio':
            raise AppError('Для голосов Base выберите адаптер Gradio и адрес Voice Studio в подключениях')
        s = s | {'tts_adapter': 'gradio', 'gradio_model': 'Base 1.7B · по образцу',
                 'reference_audio': str(media_path(voice['reference_file'])), 'reference_text': voice['reference_text']}
    if s['tts_adapter'] == 'gradio':
        python = Path(s['gradio_python']).expanduser()
        if not python.is_absolute():
            python = ROOT / python
        if not python.is_file():
            raise AppError('Укажите путь к Python окружения Qwen Voice Studio в настройках подключения')
        config = s | {'voice': voice['voice'], 'instructions': voice['instructions'],
                      'text': content, 'output': str(path), 'root': str(ROOT)}
        if progress_file:
            config['progress_file'] = str(progress_file)
        try:
            proc = subprocess.run([str(python), str(ROOT / 'qwen_bridge.py')], input=json.dumps(config).encode(),
                                  capture_output=True, timeout=1800)
        except subprocess.TimeoutExpired:
            raise AppError('Qwen не завершил озвучку за 30 минут. Проверьте Voice Studio.') from None
        if proc.returncode:
            raise AppError('Qwen Gradio: ' + proc.stderr.decode(errors='replace')[-700:])
    else:
        response = request(s['tts_url'], {'model': s['tts_model'], 'input': content,
                           'voice': voice['voice'], 'speed': voice['speed'],
                           'instructions': voice['instructions'], 'response_format': 'wav'}, headers=auth('TTS_API_KEY'))
        if not isinstance(response, bytes) or len(response) < 44:
            raise AppError('Qwen должен вернуть аудиофайл, а не JSON. Проверьте endpoint.')
        path.write_bytes(response)
    try:
        d = duration(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return d


def speech(w, p):
    if p['audio']:
        return
    path = media_path(uid() + '.wav')
    p['speech_progress'] = uid() + '.json'
    save(w)
    d = synthesize_audio(p['text'], w['voice'], path, media_path(p['speech_progress']))
    p.update(audio=path.name, duration=d, check=None, video='', clip=None, draft=None)
    event(w, f"Часть {p['index']}: озвучка готова, {d:.1f} с")


def check(w, p):
    if p['check'] and p['check'].get('words'):
        return
    if not p['audio']:
        raise AppError('Сначала создайте озвучку')
    s = settings()
    if s['asr_adapter'] == 'local':
        python = Path(s['asr_python']).expanduser()
        if not python.is_absolute():
            python = ROOT / python
        if not python.is_file():
            raise AppError('Для локальной проверки и субтитров выполните bash scripts/setup-asr.sh с Python 3.11. См. README.')
        config = {'audio': str(media_path(p['audio'])), 'model': s['whisper_model'],
                  'language': s['language'], 'cache': str(DATA / 'models')}
        try:
            process = subprocess.run([str(python), str(ROOT / 'asr_bridge.py')], input=json.dumps(config).encode(),
                                     capture_output=True, timeout=1800)
        except subprocess.TimeoutExpired:
            raise AppError('Превышено время локального распознавания') from None
        if process.returncode:
            raise AppError('Whisper: ' + process.stderr.decode(errors='replace')[-700:])
        try:
            result = json.loads(process.stdout)
        except ValueError:
            raise AppError('Whisper вернул некорректный результат') from None
    else:
        result = transcribe_http(s, p)
    if not isinstance(result, dict) or not isinstance(result.get('text'), str):
        raise AppError('ASR должен вернуть JSON с полем text')
    wer = compare(p['text'], result['text'])
    approved = bool(p['check'] and p['check'].get('approved'))
    p['check'] = {'transcript': result['text'], 'wer': wer, 'passed': wer <= s['wer_threshold'],
                  'approved': approved, 'words': result.get('words', []), 'segments': result.get('segments', [])}
    event(w, f"Часть {p['index']}: ASR WER {wer:.1%}; временных меток: {len(p['check']['words'])}")


def transcribe_http(s, p):
    boundary = 'ttstudio' + uid()
    body = b''
    for name, value in [('model', s['asr_model']), ('language', s['language']),
                        ('response_format', 'verbose_json'), ('timestamp_granularities[]', 'word')]:
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    body += f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
    body += media_path(p['audio']).read_bytes() + f'\r\n--{boundary}--\r\n'.encode()
    return request(s['asr_url'], raw=body, headers=auth('ASR_API_KEY') | {'Content-Type': f'multipart/form-data; boundary={boundary}'})


def ass_time(seconds):
    cs = max(0, round(seconds * 100))
    return f'{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}'


def subtitles(p):
    raw = (p.get('check') or {}).get('words') or []
    if not raw:
        raise AppError('Для обязательных субтитров запустите ASR с временными метками слов перед монтажом')
    words = []
    for word in raw:
        try:
            start, end = float(word['start']), float(word['end'])
            value = str(word.get('word', '')).strip()
            if not value or not 0 <= start < end <= p['duration'] + .5:
                continue
            if words and start < words[-1]['start']:
                raise ValueError()
            words.append({'start': start, 'end': min(end, p['duration']), 'word': value})
        except (KeyError, TypeError, ValueError):
            raise AppError('Некорректные временные метки ASR') from None
    if not words:
        raise AppError('ASR не распознал слова для субтитров. Проверьте запись и повторите проверку.')
    # Keep the author's words and punctuation; use ASR only for timing.
    original = re.sub(r'\[pause\s+\d+(?:ms|s)\]', '', p['text'], flags=re.I).split()
    recognized = [x['word'] for x in words]
    a = [' '.join(normalize(x)) for x in original]
    b = [' '.join(normalize(x)) for x in recognized]
    aligned = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == 'equal':
            aligned.extend(words[j1 + k] | {'word': original[i1 + k]} for k in range(i2 - i1))
        elif i2 > i1:
            left = words[j1]['start'] if j1 < len(words) else words[-1]['end']
            right = words[j2 - 1]['end'] if j2 > j1 else min(p['duration'], left + .2 * (i2 - i1))
            width = max(.01, right - left) / (i2 - i1)
            aligned.extend({'word': original[i], 'start': left + width * (i - i1),
                            'end': min(p['duration'], left + width * (i - i1 + 1))} for i in range(i1, i2))
    words = [x for x in aligned if x['end'] > x['start']]
    groups, group = [], []
    for word in words:
        if group and (len(group) >= 6 or sum(len(x['word']) + 1 for x in group) + len(word['word']) > 38
                      or word['start'] - group[-1]['end'] > .65):
            groups.append(group)
            group = []
        group.append(word)
    if group:
        groups.append(group)
    header = '''[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,60,&H00FFFFFF,&H00FFFFFF,&H00202020,&H80000000,-1,0,0,0,100,100,0,0,1,4,1,2,100,150,400,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    lines = []
    for group in groups:
        value = ' '.join(x['word'] for x in group)
        # ASR/user text must never become ASS formatting commands.
        value = value.replace('\\', '／').replace('{', '(').replace('}', ')').replace('\n', ' ').replace('\r', ' ')
        lines.append(f"Dialogue: 0,{ass_time(group[0]['start'])},{ass_time(group[-1]['end'])},Default,,0,0,0,,{value}")
    path = media_path(uid() + '.ass')
    path.write_text(header + '\n'.join(lines) + '\n', encoding='utf-8')
    return path


def allocate(w, p, asset, d):
    # Account for every reserved range in every workflow, also unfinished renders.
    ranges = []
    for other in workflows():
        for q in other['parts']:
            c = q.get('clip')
            if c and c['asset_id'] == asset['id'] and q['id'] != p['id']:
                ranges.append((c['start'], c['start'] + c['duration']))
    start = 0.0
    for left, right in sorted(ranges):
        start = math.ceil(start * 30 - 1e-7) / 30
        if start + d <= left:
            break
        start = max(start, right)
    start = math.ceil(start * 30 - 1e-7) / 30
    if start + d > asset['duration']:
        raise AppError('Недостаточно уникального фона. Выберите более длинное видео или загрузите новое.')
    return {'asset_id': asset['id'], 'start': start, 'duration': d}


def render(w, p):
    if p['video']:
        return
    if not p['check'] or not p['check'].get('approved'):
        raise AppError(f"Часть {p['index']}: прослушайте и подтвердите произношение перед монтажом")
    asset = next((a for a in assets() if a['id'] == w['asset_id']), None)
    if not asset:
        raise AppError('Выберите видео из медиатеки')
    d = p['duration']
    captions = subtitles(p)
    with LOCK:
        p['clip'] = allocate(w, p, asset, d)
        save(w)
    output = media_path(uid() + '.mp4')
    try:
        command(['ffmpeg', '-y', '-ss', str(p['clip']['start']), '-i', str(media_path(asset['file'])),
                 '-i', str(media_path(p['audio'])), '-t', str(d), '-map', '0:v:0', '-map', '1:a:0',
                 '-vf', 'scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,ass=' + captions.as_posix().replace(':', '\\:'),
                 '-r', '30', '-c:v', 'libx264', '-preset', 'veryfast', '-threads', '2', '-crf', '22', '-pix_fmt', 'yuv420p',
                 '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', '-shortest', str(output)])
        if abs(duration(output) - d) > 1:
            raise AppError('Длительность итогового видео не совпала с озвучкой')
    except Exception:
        output.unlink(missing_ok=True)
        p['clip'] = None
        save(w)
        raise
    p['video'] = output.name
    p['subtitles'] = captions.name
    event(w, f"Часть {p['index']}: видео 1080 × 1920 готово; субтитры вшиты, звук фона удалён")


def prepare_draft(w, p):
    if not p['video']:
        raise AppError('Сначала смонтируйте видео')
    if not p['draft']:
        p['draft'] = {'status': 'local', 'caption': p['caption'], 'created': time.time()}
        event(w, f"Часть {p['index']}: локальная публикация подготовлена")


def tiktok(payload, endpoint):
    if not os.environ.get('TIKTOK_ACCESS_TOKEN'):
        raise AppError('Задайте TIKTOK_ACCESS_TOKEN со scope video.upload и перезапустите сервер')
    result = request('https://open.tiktokapis.com/v2/post/publish/' + endpoint, payload, headers=auth('TIKTOK_ACCESS_TOKEN'))
    if not isinstance(result, dict) or result.get('error', {}).get('code') != 'ok':
        code = result.get('error', {}).get('code', 'invalid_response') if isinstance(result, dict) else 'invalid_response'
        raise AppError(f'TikTok: {code}')
    return result['data']


def upload_draft(w, p):
    prepare_draft(w, p)
    if p['draft']['status'] != 'local':
        raise AppError('Отправка уже начата. Обновите статус; повторная загрузка заблокирована.')
    path = media_path(p['video'])
    size = path.stat().st_size
    chunk = min(size, 10 * 1024 * 1024)
    count = max(1, size // chunk)
    data = tiktok({'source_info': {'source': 'FILE_UPLOAD', 'video_size': size, 'chunk_size': chunk,
                                  'total_chunk_count': count}}, 'inbox/video/init/')
    url = data['upload_url']
    host = urllib.parse.urlparse(url).hostname or ''
    if urllib.parse.urlparse(url).scheme != 'https' or not host.endswith('.tiktokapis.com'):
        raise AppError('TikTok вернул неожиданный адрес загрузки')
    p['draft'].update(status='uploading', publish_id=data['publish_id'])
    save(w)  # Persist before network side effects. Never auto-retry an uncertain upload.
    with path.open('rb') as f:
        for i in range(count):
            start = f.tell()
            blob = f.read(size - start if i == count - 1 else chunk)
            request(url, raw=blob, method='PUT', headers={'Content-Type': 'video/mp4',
                    'Content-Range': f'bytes {start}-{start + len(blob) - 1}/{size}'})
    p['draft']['status'] = 'processing'
    event(w, f"Часть {p['index']}: файл передан TikTok; ожидает обработки")


def refresh_draft(w, p):
    if not p['draft'] or not p['draft'].get('publish_id'):
        raise AppError('Публикация ещё не отправлялась в TikTok')
    result = tiktok({'publish_id': p['draft']['publish_id']}, 'status/fetch/')
    status = result.get('status', 'UNKNOWN')
    p['draft'].update(remote_status=status, status={'SEND_TO_USER_INBOX': 'inbox', 'PUBLISH_COMPLETE': 'inbox',
                                                 'FAILED': 'failed'}.get(status, 'processing'))
    if result.get('fail_reason'):
        p['draft']['fail_reason'] = result['fail_reason']
    event(w, f"Часть {p['index']}: TikTok {status}")


STAGES = {'generate': generate, 'speech': speech, 'check': check, 'render': render,
          'draft': prepare_draft, 'upload': upload_draft, 'refresh': refresh_draft}


def store_cover(p, raw):
    if not 0 < len(raw) <= 8 * 1024 * 1024 or not (raw.startswith(b'\x89PNG\r\n\x1a\n') or raw.startswith(b'\xff\xd8\xff')):
        raise AppError('Нужен PNG или JPEG до 8 МБ')
    source, target = media_path(uid()+'.image'), media_path(uid()+'.cover.jpg')
    try:
        source.write_bytes(raw)
        command(['ffmpeg', '-v', 'error', '-i', str(source), '-vf',
                 'scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x101820,setsar=1',
                 '-frames:v', '1', '-q:v', '2', '-y', str(target)])
        p['cover'] = target.name
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        source.unlink(missing_ok=True)


def upload_cover(wid, pid, raw):
    with LOCK:
        w = load(wid)
        if wid in ACTIVE:
            raise AppError('Дождитесь завершения обработки')
        p = next((p for p in w['parts'] if p['id'] == pid), None)
        if not p:
            raise AppError('Часть не найдена')
        store_cover(p, raw)
        event(w, f"Часть {p['index']}: пользовательская обложка загружена")
        return {'workflow_id': wid, 'part_id': pid, 'cover': p['cover']}


def export_materials(wid, open_folder=False):
    with LOCK:
        w = load(wid)
        if wid in ACTIVE:
            raise AppError('Дождитесь завершения обработки')
        files = []
        for p in w['parts']:
            for key, name in (('audio','voice.wav'), ('video','video.mp4'), ('cover','cover.jpg'), ('subtitles','subtitles.ass')):
                if p.get(key):
                    files.append((f"part-{p['index']:02d}/{name}", media_path(p[key])))
        if w['voice'].get('reference_file'):
            files.append(('voice-reference.wav', media_path(w['voice']['reference_file'])))
        asset = next((a for a in assets() if a['id'] == w['asset_id']), None)
        if asset:
            files.append(('background'+Path(asset['file']).suffix, media_path(asset['file'])))
        snapshot = {'title': w['title'], 'prompt': w['prompt'], 'seconds': w['seconds'], 'voice': w['voice'],
                    'parts': [{k:v for k,v in p.items() if k not in ('speech_progress','timing')} for p in w['parts']]}
        for _, source in files:
            if not source.is_file():
                raise AppError(f'Материал не найден: {source.name}')
        signature = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode() +
                      str([(name, str(src), src.stat().st_size, src.stat().st_mtime_ns) for name,src in files]).encode()).hexdigest()[:16]
        parent = DATA / 'exports' / wid
        parent.mkdir(parents=True, exist_ok=True)
        target = parent / signature
        if not target.exists():
            staging = Path(tempfile.mkdtemp(prefix='.preparing-', dir=parent))
            try:
                (staging/'story.json').write_text(json.dumps(snapshot, ensure_ascii=False, indent=2))
                (staging/'story.txt').write_text(w['title']+'\n\n'+ '\n\n'.join(f"Часть {p['index']}. {p['title']}\n\n{p['text']}" for p in w['parts']))
                (staging/'idea.txt').write_text(w['prompt'])
                for p in w['parts']:
                    folder = staging/f"part-{p['index']:02d}"
                    folder.mkdir(exist_ok=True)
                    (folder/'narration.txt').write_text(p['text'])
                    (folder/'caption.txt').write_text(p['caption'])
                for name, source in files:
                    shutil.copy2(source, staging/name)
                staging.rename(target)
            except Exception:
                shutil.rmtree(staging)
                raise
    opened, error = False, ''
    if open_folder:
        opener = shutil.which('xdg-open')
        if not opener:
            error = 'Файловый менеджер недоступен. Скопируйте путь к папке.'
        else:
            try:
                result = subprocess.run([opener, str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=5)
                opened = result.returncode == 0
                if not opened:
                    error = 'Не удалось открыть файловый менеджер. Скопируйте путь к папке.'
            except subprocess.TimeoutExpired:
                opened = True  # Some file managers retain the launcher process.
            except OSError:
                error = 'Не удалось открыть файловый менеджер. Скопируйте путь к папке.'
    return {'path': str(target), 'opened': opened, 'error': error}


def chat_snapshot(w, kind):
    if kind == 'story':
        return {'prompt': w['prompt'], 'count': w['count'], 'limits': story_limits(w)}
    return [{'id': p['id'], 'title': p['title'], 'text': p['text']} for p in w['parts']]


def prepare_chat_job(wid, kind):
    with LOCK:
        w = load(wid)
        if wid in ACTIVE:
            raise AppError('Дождитесь завершения обработки')
        if kind not in ('story', 'covers'):
            raise AppError('Неизвестный тип задания')
        if kind == 'story' and w['parts']:
            raise AppError('История уже создана. Создайте копию workflow для новой истории.')
        if kind == 'covers' and not w['parts']:
            raise AppError('Сначала создайте историю')
        snapshot = chat_snapshot(w, kind)
        jobs = w.setdefault('chat_jobs', {})
        old = jobs.get(kind)
        if old and old['status'] == 'waiting' and old['snapshot'] == snapshot:
            return w
        limits = story_limits(w)
        if kind == 'story':
            prompt = (f"Напиши цельную историю на русском по идее: {w['prompt']}\n"
                      f"Ровно {w['count']} частей. В КАЖДОЙ {limits['min_words']}–{limits['max_words']} слов "
                      f"(цель {limits['target_words']}, ~{w['seconds']} секунд). Полноценные сцены, действия, диалоги; "
                      'не план или краткое содержание. Общие персонажи, развитие конфликта, интрига между частями, развязка в последней. '
                      'Верни JSON {"parts":[{"title":"...","text":"...","caption":"..."}]}. Проверь число слов каждой части.')
        else:
            prompt = ('Создай отдельную обложку 9:16, 1080×1920, для КАЖДОЙ части этой истории. '
                      'Общий визуальный стиль и постоянная внешность персонажей; разные сцены. '
                      'Выразительная композиция, короткий читаемый русский заголовок, номер части, важные детали ближе к центру. '
                      'Не выдавай коллаж. Используй инструмент генерации изображений.\n' +
                      json.dumps(snapshot, ensure_ascii=False))
        jobs[kind] = {'id': uid(), 'kind': kind, 'status': 'waiting', 'created': time.time(),
                      'snapshot': snapshot, 'prompt': prompt}
        event(w, 'Задание для ChatGPT подготовлено: ' + ('история' if kind == 'story' else 'обложки') + '. Ожидает команды в чате.')
        return w


def complete_chat_job(wid, body):
    with LOCK:
        w = load(wid)
        if wid in ACTIVE:
            raise AppError('Дождитесь завершения обработки')
        kind = body.get('kind')
        job = w.get('chat_jobs', {}).get(kind)
        if not job or job['id'] != body.get('job_id') or job['status'] != 'waiting':
            raise AppError('Задание больше не ожидает результат. Прочитайте состояние студии.')
        if job['snapshot'] != chat_snapshot(w, kind):
            raise AppError('История или её настройки изменились. Подготовьте новое задание.')
        if kind == 'story':
            parts = body.get('parts')
            if w['parts'] or not isinstance(parts, list) or len(parts) != w['count']:
                raise AppError('Нужно вернуть все части новой истории одним запросом')
            accepted = []
            for i, p in enumerate(parts):
                if not isinstance(p, dict):
                    raise AppError('Неверный формат части')
                item = {'title': text(p.get('title'), 'Заголовок', 200), 'text': text(p.get('text'), 'Текст', 10000),
                        'caption': text(p.get('caption'), 'Подпись', 2200)}
                timing = story_timing(w, item['text'])
                if timing['status'] != 'ok':
                    raise AppError(f"Часть {i+1}: {timing['words']} слов, нужно {timing['min_words']}–{timing['max_words']}. Результат не сохранён.")
                accepted.append(item | {'id': uid(), 'index': i+1, 'audio': '', 'check': None, 'video': '', 'draft': None, 'clip': None})
            w['parts'] = accepted
            w.pop('generation_drafts', None)
            job['status'] = 'completed'
        else:
            p = next((p for p in w['parts'] if p['id'] == body.get('part_id')), None)
            if not p:
                raise AppError('Часть не найдена')
            try:
                raw = base64.b64decode(body.get('image_base64', ''), validate=True)
            except (ValueError, TypeError, binascii.Error):
                raise AppError('Нужен PNG или JPEG в base64 без префикса data:') from None
            store_cover(p, raw)
            completed = set(job.get('completed_parts', [])) | {p['id']}
            job['completed_parts'] = sorted(completed)
            job['status'] = 'completed' if len(completed) == len(w['parts']) else 'waiting'
        job['updated'] = time.time()
        w['error'] = ''
        event(w, 'Результат ChatGPT сохранён: ' + ('история, объём проверен' if kind == 'story' else f"обложка части {p['index']}"))
        return w


def start(wid, stage, ids=None):
    if stage not in STAGES and stage not in ('pipeline', 'repair_story'):
        raise AppError('Неизвестный этап')
    with LOCK:
        w = load(wid)
        if wid in ACTIVE:
            raise AppError('Workflow уже выполняется')
        if stage in ('generate', 'pipeline') and not w['parts'] and w.get('story_provider') == 'chatgpt':
            return prepare_chat_job(wid, 'story')
        if ids is not None and (not isinstance(ids, list) or not ids or not set(ids) <= {p['id'] for p in w['parts']}):
            raise AppError('Укажите существующие части')
        w.update(running=True, error='', stage=stage)
        ACTIVE.add(wid)
        save(w)

    def run():
        try:
            if stage == 'generate':
                generate(w)
            elif stage == 'repair_story':
                repair_story(w)
            else:
                if not w['parts']:
                    if stage == 'pipeline':
                        generate(w)
                    else:
                        raise AppError('Сначала создайте историю')
                if stage == 'pipeline' and any(story_timing(w, p['text'])['status'] != 'ok' for p in w['parts']):
                    raise AppError('Объём текста не соответствует длительности. Сначала нажмите «Исправить длину частей» или отредактируйте текст.')
                for step in (['speech', 'check', 'render', 'draft'] if stage == 'pipeline' else [stage]):
                    for p in w['parts']:
                        if ids is not None and p['id'] not in ids:
                            continue
                        w['stage'] = step
                        save(w)
                        STAGES[step](w, p)
                event(w, 'Выбранные этапы завершены')
        except Exception as e:
            w['error'] = str(e) if isinstance(e, AppError) else 'Неожиданный ответ сервиса. Проверьте конфигурацию и повторите этап.'
            event(w, w['error'])
        finally:
            with LOCK:
                w['running'] = False
                save(w)
                ACTIVE.discard(wid)
    threading.Thread(target=run, daemon=True).start()
    return w


def edit(wid, body):
    with LOCK:
        w = load(wid)
        if wid in ACTIVE:
            raise AppError('Дождитесь завершения обработки')
        if 'story_provider' in body:
            if body['story_provider'] not in ('local', 'chatgpt'):
                raise AppError('Неизвестный генератор истории')
            w['story_provider'] = body['story_provider']
        if 'asset_id' in body:
            if body['asset_id'] and body['asset_id'] not in {a['id'] for a in assets()}:
                raise AppError('Видео не найдено')
            if any(p['video'] for p in w['parts']):
                raise AppError('Фон уже использован в монтаже. Создайте копию workflow для другого фона.')
            w['asset_id'] = body['asset_id']
        if 'voice_profile_id' in body:
            if any(p['audio'] for p in w['parts']):
                raise AppError('Озвучка уже создана. Выберите другой голос в копии workflow.')
            if body['voice_profile_id']:
                assign_voice(w, body['voice_profile_id'])
            else:
                w['voice'] = {k: settings()[k] for k in ('voice', 'speed', 'instructions')}
        if 'voice' in body:
            if any(p['audio'] for p in w['parts']):
                raise AppError('Озвучка уже создана. Для другого голоса создайте новый workflow.')
            v = body['voice']
            if w['voice'].get('reference_file') and str(v.get('instructions', '')).strip():
                raise AppError('Base 1.7B берёт подачу из образца: отдельная инструкция для сохранённого голоса не поддерживается')
            w['voice'] = w['voice'] | {'voice': text(v.get('voice'), 'Голос', 100),
                          'speed': number(v.get('speed'), 0.5, 2, 'Скорость'),
                          'instructions': str(v.get('instructions', ''))[:2000]}
        if 'story_parts' in body:
            if w['parts']:
                raise AppError('История уже создана')
            parts = body['story_parts']
            if not isinstance(parts, list) or len(parts) != w['count']:
                raise AppError('Число частей должно совпадать с настройками workflow')
            w['parts'] = [{'id': uid(), 'index': i + 1, 'title': text(p.get('title', f'Часть {i + 1}'), 'Заголовок', 200),
                           'text': text(p.get('text'), 'Текст', 10000), 'caption': text(p.get('caption', f"{w['title']} · часть {i + 1}"), 'Подпись', 2200),
                           'audio': '', 'check': None, 'video': '', 'draft': None, 'clip': None}
                          for i, p in enumerate(parts)]
        if 'part_id' in body:
            p = next((p for p in w['parts'] if p['id'] == body['part_id']), None)
            if not p:
                raise AppError('Часть не найдена')
            if 'approve' in body:
                if body['approve'] is not True or not p['audio']:
                    raise AppError('Сначала прослушайте озвучку')
                p['check'] = (p['check'] or {}) | {'approved': True, 'reviewed_at': time.time()}
                event(w, f"Часть {p['index']}: произношение подтверждено пользователем")
            else:
                if p['draft'] and p['draft']['status'] != 'local':
                    raise AppError('Отправленную публикацию нельзя изменить')
                if body.get('reset_audio') is True:
                    p.update(audio='', check=None, video='', draft=None, clip=None)
                if 'text' in body and body['text'].strip() != p['text']:
                    p['text'] = text(body['text'], 'Текст', 10000)
                    p.update(audio='', check=None, video='', draft=None, clip=None)
                    p.pop('cover', None)
                if 'caption' in body:
                    p['caption'] = text(body['caption'], 'Подпись', 2200)
                    if p['draft']:
                        p['draft']['caption'] = p['caption']
        w['error'] = ''
        return save(w)


def clone(wid):
    with LOCK:
        old = load(wid)
        w = create({k: old[k] for k in ('title', 'prompt', 'count', 'seconds', 'category')} | {'title': old['title'][:125] + ' · копия'})
        w['voice'] = old['voice'].copy()
        w['story_provider'] = old.get('story_provider', 'local')
        w['asset_id'] = old['asset_id']
        for p in old['parts']:
            w['parts'].append({k: p[k] for k in ('index', 'title', 'text', 'caption')} |
                              {'id': uid(), 'audio': '', 'check': None, 'video': '', 'clip': None, 'draft': None})
        return save(w)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Signed URLs and secrets are never part of access logs.
        if args and str(args[1] if len(args) > 1 else '').startswith('5'):
            super().log_message(fmt, *args)

    def send_json(self, value, status=200):
        blob = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(blob)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(blob)

    def same_origin(self):
        host = self.headers.get('Host', '')
        if host not in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'):
            raise AppError('Недопустимый Host')
        origin = self.headers.get('Origin')
        if origin and origin not in ('http://' + host, 'http://localhost:' + str(self.server.server_port),
                                     'http://127.0.0.1:' + str(self.server.server_port)):
            raise AppError('Недопустимый Origin')

    def do_GET(self):
        try:
            self.same_origin()
            path = urllib.parse.urlparse(self.path).path
            if path == '/api/state':
                items = workflows()
                for w in items:
                    w['story_limits'] = story_limits(w)
                    for p in w['parts']:
                        p['timing'] = story_timing(w, p['text'])
                    if w['running'] and w['stage'] == 'speech':
                        for p in w['parts']:
                            if p.get('speech_progress') and not p['audio']:
                                try:
                                    w['progress'] = json.loads(media_path(p['speech_progress']).read_text())
                                except (OSError, ValueError):
                                    pass
                voice_items = voices()
                for v in voice_items:
                    if v.get('status') == 'running' and v.get('progress_file'):
                        try:
                            v['progress'] = json.loads(media_path(v['progress_file']).read_text())
                        except (OSError, ValueError):
                            pass
                return self.send_json({'workflows': items, 'assets': assets(), 'transfers': transfers(), 'voices': voice_items, 'settings': settings(),
                                      'csrf': SESSION, 'active': list(ACTIVE), 'dependencies':
                                      {k: bool(shutil.which(k)) for k in ('ffmpeg', 'ffprobe', 'yt-dlp')},
                                      'tiktok_configured': bool(os.environ.get('TIKTOK_ACCESS_TOKEN'))})
            if path.startswith('/media/'):
                file = media_path(urllib.parse.unquote(path[7:]))
            else:
                file = (ROOT / 'static' / ('index.html' if path == '/' else path.lstrip('/'))).resolve()
                if not file.is_relative_to(ROOT / 'static'):
                    raise AppError('Недопустимый путь')
            if not file.is_file():
                return self.send_json({'error': 'Файл не найден'}, 404)
            size = file.stat().st_size
            start, end, partial = 0, size - 1, False
            range_header = self.headers.get('Range')
            if range_header and (m := re.fullmatch(r'bytes=(\d+)-(\d*)', range_header)):
                start, end = int(m[1]), min(int(m[2]) if m[2] else end, end)
                if start > end:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.end_headers()
                    return
                partial = True
            self.send_response(206 if partial else 200)
            self.send_header('Content-Type', mimetypes.guess_type(file.name)[0] or 'application/octet-stream')
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(end - start + 1))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            if partial:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.end_headers()
            with file.open('rb') as f:
                f.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except AppError as e:
            self.send_json({'error': str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        try:
            self.same_origin()
            if self.headers.get('X-Studio-Token') != SESSION:
                raise AppError('Обновите страницу: сессия устарела')
            length = int(self.headers.get('Content-Length', 0))
            path = urllib.parse.urlparse(self.path).path
            cover_match = re.fullmatch(r'/api/workflows/([a-f0-9]{16})/parts/([a-f0-9]{16})/cover', path)
            if cover_match:
                if not 0 < length <= 8 * 1024 * 1024:
                    raise AppError('Обложка должна быть до 8 МБ')
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise AppError('Загрузка обложки прервана')
                return self.send_json(upload_cover(cover_match[1], cover_match[2], raw))
            if path == '/api/voices/upload':
                if not 0 < length <= 25 * 1024 * 1024:
                    raise AppError('Размер образца должен быть до 25 МБ')
                name = urllib.parse.unquote(self.headers.get('X-Voice-Name', ''))
                transcript = urllib.parse.unquote(self.headers.get('X-Reference-Text', ''))
                source = media_path(uid() + '.reference')
                try:
                    with source.open('wb') as f:
                        remaining = length
                        while remaining:
                            chunk = self.rfile.read(min(65536, remaining))
                            if not chunk:
                                raise AppError('Загрузка образца прервана')
                            f.write(chunk)
                            remaining -= len(chunk)
                    return self.send_json(create_voice(source, name, transcript), 201)
                finally:
                    source.unlink(missing_ok=True)
            if path == '/api/assets/upload':
                if not 0 < length <= 1024 ** 3:
                    raise AppError('Файл должен быть не больше 1 ГБ')
                category = self.headers.get('X-Category', 'unboxing')
                if category not in ('unboxing', 'repair'):
                    raise AppError('Неизвестная категория')
                name = urllib.parse.unquote(self.headers.get('X-Filename', 'video.mp4'))
                ext = Path(name).suffix.lower()
                if ext not in ('.mp4', '.mov', '.webm', '.mkv'):
                    raise AppError('Поддерживаются MP4, MOV, WebM и MKV')
                target = media_path(uid() + ext)
                t = create_transfer(self.headers.get('X-Transfer-Id'), name, 'file', length)
                try:
                    updated = 0
                    with target.open('wb') as f:
                        remaining = length
                        while remaining:
                            chunk = self.rfile.read(min(1024 * 1024, remaining))
                            if not chunk:
                                raise AppError('Загрузка прервана')
                            f.write(chunk)
                            remaining -= len(chunk)
                            if time.monotonic() - updated > .3 or not remaining:
                                update_transfer(t['id'], downloaded=length - remaining)
                                updated = time.monotonic()
                    update_transfer(t['id'], status='checking')
                    a = make_asset(target, name, category)
                except Exception as exc:
                    target.unlink(missing_ok=True)
                    update_transfer(t['id'], status='failed', error=str(exc) if isinstance(exc, AppError) else 'Не удалось обработать видео')
                    raise
                update_transfer(t['id'], status='ready', asset_id=a['id'])
                return self.send_json(a)
            if length > (12 * 1024 * 1024 if path.endswith('/chat-result') else 1024 * 1024):
                raise AppError('Слишком большой запрос')
            body = json.loads(self.rfile.read(length) or b'{}')
            if not isinstance(body, dict):
                raise AppError('Нужен JSON-объект')
            if path == '/api/voices/from-studio':
                s = settings()
                source = Path(s['reference_audio']).expanduser()
                if not source.is_absolute():
                    source = ROOT / source
                if not source.is_file():
                    raise AppError('Не найден текущий образец Voice Studio. Загрузите собственную запись.')
                return self.send_json(create_voice(source, body.get('name'), body.get('reference_text', s['reference_text'])), 201)
            vm = re.fullmatch(r'/api/voices/([a-f0-9]{16})/preview', path)
            if vm:
                return self.send_json(preview_voice(vm[1], body), 202)
            if path == '/api/workflows':
                return self.send_json(create(body), 201)
            if path == '/api/settings':
                return self.send_json(update_settings(body))
            if path == '/api/assets/download':
                return self.send_json(download_asset(body))
            folder_match = re.fullmatch(r'/api/workflows/([a-f0-9]{16})/materials', path)
            if folder_match:
                return self.send_json(export_materials(folder_match[1], body.get('open_folder') is True))
            cm = re.fullmatch(r'/api/workflows/([a-f0-9]{16})/(chat-job|chat-result|chat-cancel)', path)
            if cm:
                if cm[2] == 'chat-job':
                    return self.send_json(prepare_chat_job(cm[1], body.get('kind')))
                if cm[2] == 'chat-result':
                    return self.send_json(complete_chat_job(cm[1], body))
                with LOCK:
                    w = load(cm[1])
                    if cm[1] in ACTIVE:
                        raise AppError('Дождитесь завершения обработки')
                    job = w.get('chat_jobs', {}).get(body.get('kind'))
                    if job and job['status'] == 'waiting':
                        job['status'] = 'cancelled'
                        save(w)
                    return self.send_json(w)
            m = re.fullmatch(r'/api/workflows/([a-f0-9]+)/(?P<action>edit|run|clone)', path)
            if m:
                if m['action'] == 'clone':
                    return self.send_json(clone(m[1]), 201)
                return self.send_json(edit(m[1], body) if m['action'] == 'edit'
                                      else start(m[1], body.get('stage'), body.get('part_ids')))
            return self.send_json({'error': 'Маршрут не найден'}, 404)
        except (AppError, ValueError, TypeError) as e:
            self.send_json({'error': str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.send_json({'error': 'Ошибка сервера. Проверьте входные данные и доступность медиа.'}, 500)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8787)
    args = parser.parse_args()
    init()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print(f'TT Factory: http://127.0.0.1:{args.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
