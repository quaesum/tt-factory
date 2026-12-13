"""Publication captions and immutable, easy-to-upload creation bundles."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile



def numbered_caption(value, index, total):
    body = re.sub(r'^\s*(?:(?:часть|part)\s*\d+\s*/\s*\d+|\d+\s*/\s*\d+)\s*[·.\-—:]*\s*',
                  '', value, flags=re.IGNORECASE).strip()
    return f'Часть {index}/{total}' + (' · ' + body if body else '')


GENRE_TAGS = (
    (('мам', 'пап', 'семь[яиюе]', 'семейн', 'брат', 'сестр', 'отец', 'родител', 'свекр', 'тещ', 'бабушк'), ['семейныеистории', 'семейныйконфликт']),
    (('любов', 'муж', 'жена', 'жен', 'отношен', 'измен', 'свадьб'), ['отношения', 'историиолюбви']),
)
BASE_TAGS = ['истории', 'жизненныеистории', 'storytime', 'рассказы', 'история']


def caption(value, story):
    """Caption body plus five hashtags: up to two Cyrillic topic tags from the text, the rest from the genre."""
    every = {t for _, tags in GENRE_TAGS for t in tags} | set(BASE_TAGS)
    own = [t.lower() for t in re.findall(r'#([\w]+)', value) if re.fullmatch(r'[а-яё]{3,30}', t.lower()) and t.lower() not in every]
    body = re.sub(r'#[\w]+', '', value).strip()
    body = re.sub(r'[ \t]+', ' ', body)
    theme = story.lower().replace('ё', 'е')
    genre = next((tags for words, tags in GENRE_TAGS
                  if any(re.search(r'(?<![а-я])' + w, theme) for w in words)), [])
    tags = list(dict.fromkeys(own[:2] + genre + BASE_TAGS))[:5]
    return body[:2050].rstrip() + '\n\n' + ' '.join('#' + x for x in tags)


def bundle(root, workflow, media):
    parts = sorted(workflow['parts'], key=lambda p: p['index'])
    if len(parts) != workflow['count'] or any(not p.get('video') for p in parts):
        raise ValueError('Сначала должны быть готовы видео всех частей')
    sources = [(p, media(p['video'])) for p in parts]
    for _, source in sources:
        if not source.is_file():
            raise ValueError('Готовое видео не найдено: ' + source.name)
    covers = {}
    for p in parts:
        if not p.get('cover'):
            continue
        source = media(p['cover'])
        if not source.is_file():
            raise ValueError('Обложка не найдена: ' + source.name)
        if source.suffix.lower() not in ('.jpg', '.jpeg', '.png'):
            raise ValueError('Обложка должна быть JPEG или PNG')
        covers[p['index']] = source
    snapshot = [(p['index'], numbered_caption(p['caption'], p['index'], workflow['count']), source.name, source.stat().st_size, source.stat().st_mtime_ns)
                for p, source in sources]
    snapshot.append(('covers-v1', [(index, source.name, hashlib.sha256(source.read_bytes()).hexdigest())
                                  for index, source in sorted(covers.items())]))
    signature = hashlib.sha256(json.dumps(snapshot, ensure_ascii=False).encode()).hexdigest()[:16]
    parent = Path(root) / workflow['id']
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / signature
    if not target.exists():
        staging = Path(tempfile.mkdtemp(prefix='.preparing-', dir=parent))
        try:
            for p, source in sources:
                shutil.copy2(source, staging / f"part {p['index']}.mp4")
                cover = covers.get(p['index'])
                if cover is not None:
                    shutil.copy2(cover, staging / f"part {p['index']}{cover.suffix.lower()}")
            descriptions = '\n\n' .join(f"part {p['index']}\n{numbered_caption(p['caption'], p['index'], workflow['count'])}" for p in parts)
            (staging / 'descriptions.txt').write_text(descriptions + '\n', encoding='utf-8-sig')
            staging.rename(target)
        except Exception:
            shutil.rmtree(staging)
            raise
    return str(target.resolve())
