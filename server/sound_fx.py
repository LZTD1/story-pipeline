"""Звуковые эффекты v2: реалистичные звуки по листу эффектов.

Лист эффектов составляет встроенный ИИ, автор вручную или внешняя нейросеть (кнопки «Экспорт» и
«Импорт» на шаге «Аудио»). Эффект — это описание настоящего звука (prompt и search по-английски),
время и длительность на итоговом таймлайне ролика после озвучки. Звук клипа создаёт движок:

* ElevenLabs Sound Effects — генерирует запись по описанию (ключ elevenLabsApiKey / ELEVENLABS_API_KEY);
* Freesound — находит реальную запись CC0 или CC BY (бесплатный ключ freesoundApiKey / FREESOUND_API_KEY);
* встроенный синтез — без сети и ключей: модели треска огня, дождя, шагов, стука, скрипа и т.д.

Клипы кэшируются по содержанию (generated_audio/<история>/<часть>/sfx-cache): время, громкость,
фейды и панорама меняются без повторной генерации. Браузер проигрывает клипы сам, экспорт сводит их FFmpeg.
"""
from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import random
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from array import array
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import prompts

AUDIO_ROOT = Path(__file__).resolve().parent / 'generated_audio'
RATE = 44100
ENGINE = 'sfx-v2'
RECIPE_VERSION = 1
KINDS = ('oneshot', 'ambience', 'transition')
ENGINES = ('elevenlabs', 'freesound', 'procedural')
CHOICES = ('auto',) + ENGINES
ENGINE_TITLES = {'elevenlabs': 'ElevenLabs', 'freesound': 'Freesound', 'procedural': 'встроенный синтез'}
CATEGORIES = ('fire', 'water', 'weather', 'nature', 'animals', 'footsteps', 'foley', 'impact', 'door', 'glass',
              'mechanical', 'vehicle', 'electric', 'crowd', 'household', 'alarm', 'transition', 'other')
LEVELS = {'low': 'sfxLevelLow', 'medium': 'sfxLevelMedium', 'high': 'sfxLevelHigh'}
MAX_EFFECTS = 150
MAX_LENGTH = {'oneshot': 15.0, 'transition': 8.0, 'ambience': 600.0}
DEFAULT_LENGTH = {'oneshot': 1.0, 'transition': 1.2, 'ambience': 8.0}
DEFAULT_VOLUME = {'oneshot': .5, 'transition': .4, 'ambience': .25}
REF_AMBIENCE_DB = -20.0      # средний уровень подложки при громкости 1
MAX_ONESHOT_MEAN_DB = -16.0  # плотные разовые звуки не громче этого среднего уровня
ELEVEN_URL = 'https://api.elevenlabs.io/v1/sound-generation'
FREESOUND_URL = 'https://freesound.org/apiv2/search/'
USER_AGENT = 'story-pipeline/2 (sound effects)'
CACHE_LIMIT = 400 * 1024 * 1024
MAX_CLIP = {'oneshot': 15.0, 'transition': 8.0, 'ambience': 120.0}  # длина клипа в кэше; подложку длиннее сведение зацикливает
CLIP_URL = re.compile(r'/api/stories/(\d+)/audio-files/(\d+)/(\d+)/sfx-cache/([a-f0-9]{16,64})\.(wav|mp3)')

_loader = None


def configure(loader):
    """app.py передаёт функцию чтения настроек: ключи ElevenLabs и Freesound."""
    global _loader
    _loader = loader


def keys() -> dict:
    data = {}
    if _loader:
        try:
            data = _loader() or {}
        except Exception:
            data = {}
    return {'elevenlabs': str(data.get('elevenLabsApiKey') or os.environ.get('ELEVENLABS_API_KEY') or '').strip(),
            'freesound': str(data.get('freesoundApiKey') or os.environ.get('FREESOUND_API_KEY') or '').strip()}


def available() -> dict:
    k = keys()
    return {'elevenlabs': bool(k['elevenlabs']), 'freesound': bool(k['freesound']), 'procedural': True}


# --------------------------------------------------------------------------- #
# Значения: время, громкость, панорама, текст
# --------------------------------------------------------------------------- #
def _line(value, limit) -> str:
    if value is None or isinstance(value, (dict, list, bool)):
        return ''
    text = re.sub(r'\s+', ' ', str(value)).strip().strip('"«»`*').strip()
    return text[:limit].strip()


def _num(value, default, lo, hi):
    if isinstance(value, bool) or value is None:
        return default
    try:
        v = float(value.strip().replace(',', '.')) if isinstance(value, str) else float(value)
    except (TypeError, ValueError, AttributeError):
        return default
    if not math.isfinite(v):
        return default
    return min(hi, max(lo, v))


def seconds(value):
    """12.4 | "12,4" | "0:12.4" | "1:02:03" | "12.4 с" | "12.4s" → секунды или None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    text = str(value).strip().lower().replace(',', '.')
    text = re.sub(r'\s*(?:s|sec|secs|seconds?|с|сек\.?|секунд[аы]?)$', '', text).strip()
    if not text or len(text) > 20:
        return None
    total = 0.0
    try:
        parts = text.split(':')
        if len(parts) > 3:
            return None
        for part in parts:
            total = total * 60 + float(part)
    except ValueError:
        return None
    return total if math.isfinite(total) and total >= 0 else None


_SPAN = re.compile(r'^\s*([\d:.,]+)\s*(?:s|sec|с|сек)?\s*(?:–|—|->|→|\.\.\.?|\bto\b|\bдо\b|-)\s*([\d:.,]+)\s*(?:s|sec|с|сек\.?)?\s*$')


def span(value):
    """«12.4–18», «0:12 → 0:18», «12.4-18 с» → (начало, конец)."""
    if not isinstance(value, str):
        return None
    m = _SPAN.match(value.strip().lower())
    if not m:
        return None
    a, b = seconds(m[1]), seconds(m[2])
    return (a, b) if a is not None and b is not None and b > a else None


def _volume(value, default):
    if value is None or value == '' or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        v = float(value)
    else:
        m = re.match(r'^\s*(-?\d+(?:[.,]\d+)?)\s*(%|db|дб)?\s*$', str(value).lower())
        if not m:
            return default
        v = float(m[1].replace(',', '.'))
        if m[2] == '%':
            v /= 100
        elif m[2]:
            v = 10 ** (min(0.0, v) / 20)
    if not math.isfinite(v):
        return default
    if 2 < v <= 100:
        v /= 100
    return round(min(1.0, max(0.0, v)), 3)


def _pan(value):
    if isinstance(value, str):
        low = value.strip().lower()
        for words, v in ((('left', 'слева', 'лев'), -.6), (('right', 'справа', 'прав'), .6), (('center', 'centre', 'центр', 'mid'), 0.0)):
            if any(w in low for w in words):
                return v
    return round(_num(value, 0.0, -1.0, 1.0), 3)


_KIND_WORDS = (
    ('ambience', ('ambien', 'ambian', 'background', 'room tone', 'atmos', 'bed', 'loop', 'фон', 'атмосфер', 'сред', 'подложк', 'эмбиент')),
    ('transition', ('transition', 'whoosh', 'swoosh', 'riser', 'переход', 'склейк')),
    ('oneshot', ('one', 'shot', 'event', 'hit', 'foley', 'событ', 'акцент', 'разов', 'точеч')),
)
_CATEGORY_WORDS = {
    'fire': ('огон', 'огн', 'пламя'), 'water': ('вода', 'вод'), 'weather': ('погод', 'дожд', 'ветер', 'гроза'),
    'nature': ('природ', 'лес'), 'animals': ('живот', 'птиц', 'animal', 'bird'), 'footsteps': ('шаг', 'step'),
    'foley': ('фоли', 'бытов', 'движен'), 'impact': ('удар', 'hit', 'punch'), 'door': ('двер',), 'glass': ('стекл',),
    'mechanical': ('механ', 'mechan'), 'vehicle': ('транспорт', 'машин', 'car', 'train'), 'electric': ('электр',),
    'crowd': ('толп', 'люд', 'people'), 'household': ('дом', 'кухн', 'house'), 'alarm': ('сигнал', 'тревог', 'звонок'),
    'transition': ('переход', 'whoosh'),
}


def kind_of(value, blob=''):
    text = str(value or '').strip().lower()
    if text:
        for kind, words in _KIND_WORDS:
            if text == kind or any(w in text for w in words):
                return kind
    blob = blob.lower()
    if any(w in blob for w in ('ambience', 'ambient', 'room tone', 'атмосфер', 'подложк')):
        return 'ambience'
    if any(w in blob for w in ('whoosh', 'swoosh', 'riser', 'transition', 'переход')):
        return 'transition'
    return 'oneshot'


def category_of(value):
    text = str(value or '').strip().lower()
    if text in CATEGORIES:
        return text
    for category, words in _CATEGORY_WORDS.items():
        if any(w in text for w in words):
            return category
    return 'other'


_STOP = {'a', 'an', 'the', 'of', 'with', 'and', 'in', 'on', 'at', 'to', 'into', 'from', 'by', 'for', 'sound', 'sounds',
         'effect', 'sfx', 'very', 'some', 'its', 'is', 'are', 'close', 'closeup', 'close-up', 'up'}


def _search_words(prompt):
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z'-]*", prompt.lower()) if w not in _STOP and not w.endswith('ly')]
    return ' '.join(words[:4])


def _source(raw):
    """Источник клипа приходит обратно из браузера: пропускаем только то, что выдал сервер."""
    if not isinstance(raw, dict) or raw.get('engine') not in ENGINES:
        return None
    key = raw.get('key')
    if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{16,64}', key):
        return None
    out = {'engine': raw['engine'], 'key': key}
    if isinstance(raw.get('sig'), str) and re.fullmatch(r'[a-f0-9]{8,64}', raw['sig']):
        out['sig'] = raw['sig']
    if raw.get('pref') in CHOICES:
        out['pref'] = raw['pref']
    for name, lo, hi in (('gain', 0.0, 64.0), ('length', 0.0, 3600.0)):
        v = _num(raw.get(name), None, lo, hi)
        if v is not None:
            out[name] = round(v, 4)
    for name in ('title', 'author', 'license', 'link', 'error', 'recipe'):
        text = _line(raw.get(name), 300)
        if text:
            out[name] = text
    for name in ('clip', 'preview'):
        if isinstance(raw.get(name), str) and CLIP_URL.fullmatch(raw[name]):
            out[name] = raw[name]
    if raw.get('fallback') is True:
        out['fallback'] = True
    if raw.get('attribution') is True:
        out['attribution'] = True
    return out


def clean(raw, duration, warnings=None, index=0):
    """Один эффект → проверенный словарь v2. ValueError — эффект пропускается с объяснением."""
    warnings = warnings if warnings is not None else []
    if not isinstance(raw, dict):
        raise ValueError(f'Эффект {index + 1}: ожидается объект с полями name, time, duration, prompt')
    name = _line(raw.get('name'), 80)
    prompt = _line(raw.get('prompt'), 450)
    search = _line(raw.get('search'), 100)
    label = f'Эффект {index + 1}' + (f' «{name}»' if name else '')
    if not prompt and not search:
        if not name:
            raise ValueError(f'{label}: нет описания звука (prompt)')
        prompt = name
    prompt = prompt or search
    search = search or _search_words(prompt) or prompt[:100]
    name = name or prompt[:60]
    start, end = seconds(raw.get('time')), seconds(raw.get('end'))
    whole = span(raw.get('time'))
    if whole:
        start, end = whole
    if start is None:
        raise ValueError(f'{label}: не указано время начала (time)')
    length = seconds(raw.get('duration'))
    if length is None and end is not None:
        length = end - start
    kind = kind_of(raw.get('kind'), ' '.join((prompt, search, name, str(raw.get('category') or ''))))
    if length is None or length <= 0:
        length = DEFAULT_LENGTH[kind]
    if start >= duration - .05:
        raise ValueError(f'{label}: начало {start:.1f} с за концом ролика ({duration:.1f} с)')
    limit = min(MAX_LENGTH[kind], duration - start)
    if length > limit + 1e-6:
        if length > MAX_LENGTH[kind]:
            warnings.append(f'{label}: длительность сокращена до {limit:.1f} с')
        length = limit
    if length < .1:
        raise ValueError(f'{label}: слишком короткий звук')
    volume = _volume(raw.get('volume'), DEFAULT_VOLUME[kind])
    fade_in = _num(raw.get('fadeIn'), {'ambience': 1.0, 'transition': .05}.get(kind, 0.0), 0.0, 10.0)
    fade_out = _num(raw.get('fadeOut'), {'ambience': 1.5, 'transition': .3}.get(kind, .05), 0.0, 10.0)
    fade_in = min(fade_in, length / 2)
    fade_out = min(fade_out, length / 2)
    effect = {'id': raw['id'] if isinstance(raw.get('id'), str) and re.fullmatch(r'[A-Za-z0-9_-]{1,40}', raw['id']) else secrets.token_hex(6),
              'name': name, 'time': round(start, 3), 'duration': round(length, 3), 'kind': kind, 'prompt': prompt,
              'search': search, 'category': category_of(raw.get('category')), 'volume': volume,
              'fadeIn': round(fade_in, 3), 'fadeOut': round(fade_out, 3), 'pan': _pan(raw.get('pan')),
              'variant': int(_num(raw.get('variant'), 0, 0, 9999))}
    cue = raw.get('cue')
    if isinstance(cue, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,40}', cue.strip()):
        effect['cue'] = cue.strip()
        offset = _num(raw.get('offset'), None, -3600.0, 3600.0)
        if offset is not None:
            effect['offset'] = round(offset, 3)
    reason = _line(raw.get('reason'), 240)
    if reason:
        effect['reason'] = reason
    source = _source(raw.get('source'))
    if source:
        effect['source'] = source
    return effect


def clean_all(effects, duration):
    if not isinstance(effects, list):
        raise ValueError('Эффекты должны быть списком')
    out, warnings, seen = [], [], set()
    for index, raw in enumerate(effects[:MAX_EFFECTS * 2]):
        try:
            effect = clean(raw, duration, warnings, index)
        except ValueError as error:
            warnings.append(str(error))
            continue
        if effect['id'] in seen:
            effect['id'] = secrets.token_hex(6)
        seen.add(effect['id'])
        out.append(effect)
    if len(out) > MAX_EFFECTS:
        warnings.append(f'Оставлены первые {MAX_EFFECTS} эффектов из {len(out)}')
        out = out[:MAX_EFFECTS]
    out.sort(key=lambda e: e['time'])
    return out, warnings


def cue_starts(cues):
    starts = {}
    for cue in cues or []:
        if isinstance(cue, dict) and isinstance(cue.get('key'), str):
            start = seconds(cue.get('start'))
            if start is not None:
                starts[cue['key']] = start
    return starts


def anchor(effects, cues, duration):
    """Эффект с cue следует за своей репликой: после переозвучки время = начало реплики + offset."""
    starts = cue_starts(cues)
    for effect in effects:
        key = effect.get('cue')
        if not key or key not in starts:
            continue
        if effect.get('offset') is None:
            effect['offset'] = round(effect['time'] - starts[key], 3)
            continue
        moved = min(max(0.0, starts[key] + effect['offset']), max(0.0, duration - .1))
        effect['time'] = round(moved, 3)
        effect['duration'] = round(max(.1, min(effect['duration'], duration - moved)), 3)
    return effects


def forward(t, segments):
    """Время исходной анимации → время итогового таймлайна (карта STA_TIME_MAP)."""
    offset = 0.0
    for s in segments or []:
        if t < s['oldStart']:
            return t + offset
        if t < s['oldEnd']:
            old = s['oldEnd'] - s['oldStart']
            return s['start'] + (t - s['oldStart']) * (s['end'] - s['start']) / old if old > 0 else s['start']
        offset = s['end'] - s['oldEnd']
    return t + offset


def _segments(value):
    out = []
    for s in value if isinstance(value, list) else []:
        if not isinstance(s, dict):
            continue
        try:
            item = {k: float(s[k]) for k in ('oldStart', 'oldEnd', 'start', 'end')}
        except (KeyError, TypeError, ValueError):
            continue
        if all(math.isfinite(v) for v in item.values()):
            out.append(item)
    return out[:500]


def _cues(value, duration):
    out = []
    for c in value if isinstance(value, list) else []:
        if not isinstance(c, dict) or not isinstance(c.get('key'), str):
            continue
        start, end = seconds(c.get('start')), seconds(c.get('end'))
        if start is None:
            continue
        out.append({'key': c['key'][:40], 'start': round(min(start, duration), 2),
                    'end': round(min(end if end is not None else start, duration), 2),
                    'text': _line(c.get('text'), 600)})
    return out[:400]


# --------------------------------------------------------------------------- #
# Данные ролика: раскадровка, реплики, сценарий
# --------------------------------------------------------------------------- #
def _timings(html):
    m = re.search(r'const TIMINGS\s*=\s*(\[.*?\]);', html or '', re.S)
    if not m:
        return []
    try:
        data = json.loads(m[1])
    except ValueError:
        return []
    return [{'start': float(t['start']), 'end': float(t['end'])} for t in data
            if isinstance(t, dict) and isinstance(t.get('start'), (int, float)) and isinstance(t.get('end'), (int, float))]


def storyboard(api, sid, aid, html, segments):
    """Сцены с названиями, постановкой и beats — из плана генерации анимации; иначе только тайминги."""
    timings = _timings(html)
    plan = None
    for job in list((getattr(api, 'ANIMATION_JOBS', None) or {}).values()):
        candidate = job.get('plan') if isinstance(job, dict) else None
        if job.get('storyId') != sid or not isinstance(candidate, dict) or not isinstance(candidate.get('scenes'), list):
            continue
        if (job.get('result') or {}).get('id') == aid:
            plan = candidate
            break
        try:
            same = timings and [(round(float(s['start']), 2), round(float(s['end']), 2)) for s in candidate['scenes']] == \
                [(round(t['start'], 2), round(t['end'], 2)) for t in timings]
        except (KeyError, TypeError, ValueError):
            same = False
        if same:
            plan = candidate
    scenes = []
    for index, scene in enumerate((plan['scenes'] if plan else timings)[:80]):
        try:
            start, end = float(scene['start']), float(scene['end'])
        except (KeyError, TypeError, ValueError):
            continue
        item = {'scene': index + 1, 'start': round(forward(start, segments), 2), 'end': round(forward(end, segments), 2)}
        if plan:
            item['title'] = _line(scene.get('title'), 120)
            item['direction'] = _line(scene.get('direction'), 700)
            beats = []
            for beat in (scene.get('beats') or [])[:8]:
                at = seconds(beat.get('time')) if isinstance(beat, dict) else None
                if at is not None:
                    beats.append({'time': round(forward(start + at, segments), 2), 'action': _line(beat.get('action'), 200)})
            if beats:
                item['beats'] = beats
        scenes.append(item)
    return scenes


def context(api, sid, part, animation, data, duration, code=False):
    segments = _segments(data.get('timeMap'))
    story = api.story_row(sid)
    final = api.latest_final(sid, part)
    result = {'duration': round(duration, 2), 'title': (story['title'] if story else '') or '',
              'wishes': str(data.get('direction') or '').strip()[:2000],
              'scenes': storyboard(api, sid, animation['id'], animation['html'], segments),
              'cues': _cues(data.get('cues'), duration), 'script': (final['body'] if final else '')[:12000]}
    if code and not any(s.get('title') for s in result['scenes']):
        m = re.search(r'const SCENES = \[(.*)\];\s*window\.STA_DURATION', animation['html'] or '', re.S)
        if m:
            result['animationCode'] = m[1][:12000]
    return result


def level_key(value):
    value = value or 'medium'
    if value not in LEVELS:
        raise ValueError('Неизвестный уровень эффектов')
    return LEVELS[value]


def instructions(level, answer):
    return '\n\n'.join(prompts.text(k).strip() for k in ('sfxPlanPrompt', level_key(level), 'sfxPromptRules', answer))


def _cell(text):
    return str(text).replace('|', '/').replace('\n', ' ').strip()


def export_task(api, sid, part, animation, data, duration):
    """Markdown-задание для внешней нейросети: инструкции, данные ролика и формат ответа для «Импорта»."""
    ctx = context(api, sid, part, animation, data, duration)
    meta = {'story': sid, 'part': part, 'animationId': animation['id'], 'duration': ctx['duration'], 'format': ENGINE}
    title = ctx['title'] or f'История {sid}'
    rules = '\n\n'.join(prompts.text(k).strip() for k in ('sfxPlanPrompt', level_key(data.get('effectsLevel')), 'sfxPromptRules'))
    lines = [f'<!-- story-pipeline-sfx {json.dumps(meta, ensure_ascii=False)} -->',
             f'# Звуковые эффекты: «{title}», часть {part}', '', rules, '', '## Ролик',
             f'- Длительность: {ctx["duration"]:g} с. Все времена ниже — секунды от начала итогового ролика.']
    if ctx['wishes']:
        lines.append(f'- Пожелания автора: {ctx["wishes"]}')
    lines += ['', '## Сцены']
    if not ctx['scenes']:
        lines.append('Раскадровка недоступна — ориентируйся на реплики и сценарий.')
    for scene in ctx['scenes']:
        head = f'### Сцена {scene["scene"]} · {scene["start"]:g}–{scene["end"]:g} с'
        lines.append(head + (f' · {scene["title"]}' if scene.get('title') else ''))
        if scene.get('direction'):
            lines.append(scene['direction'])
        for beat in scene.get('beats', []):
            lines.append(f'- {beat["time"]:g} с — {beat["action"]}')
        lines.append('')
    lines += ['## Реплики диктора', '| cue | начало, с | конец, с | текст |', '|---|---|---|---|']
    lines += [f'| {c["key"]} | {c["start"]:g} | {c["end"]:g} | {_cell(c["text"])} |' for c in ctx['cues']]
    if ctx['script']:
        lines += ['', '## Сценарий', ctx['script'].strip()]
    lines += ['', prompts.text('sfxExportFormat').strip(), '']
    return {'markdown': '\n'.join(lines), 'filename': f'sfx-task-story{sid}-part{part}.md'}


# --------------------------------------------------------------------------- #
# Импорт: JSON, Markdown-секции, таблицы и строки «время — звук»
# --------------------------------------------------------------------------- #
_KEYS = {
    'name': ('name', 'title', 'название', 'имя', 'звук', 'эффект'),
    'time': ('time', 'start', 'starttime', 'at', 'начало', 'время', 'старт', 'момент', 'когда'),
    'end': ('end', 'endtime', 'конец', 'окончание', 'до'),
    'duration': ('duration', 'dur', 'length', 'длительность', 'длина', 'продолжительность'),
    'kind': ('kind', 'type', 'тип', 'вид'),
    'prompt': ('prompt', 'description', 'desc', 'sounddescription', 'описание', 'промпт', 'prompten', 'english'),
    'search': ('search', 'query', 'keywords', 'tags', 'поиск', 'запрос', 'ключевыеслова', 'теги'),
    'category': ('category', 'группа', 'категория'),
    'volume': ('volume', 'gain', 'level', 'loudness', 'громкость', 'уровень'),
    'fadeIn': ('fadein', 'fadeinsec', 'вход', 'нарастание', 'фейдвход', 'плавныйвход'),
    'fadeOut': ('fadeout', 'fadeoutsec', 'выход', 'затухание', 'фейдвыход', 'плавныйвыход'),
    'pan': ('pan', 'panning', 'stereo', 'панорама', 'стерео'),
    'cue': ('cue', 'cuekey', 'реплика', 'репликаkey'),
    'reason': ('reason', 'why', 'comment', 'note', 'notes', 'event', 'причина', 'зачем', 'комментарий', 'событие'),
    'id': ('id',), 'variant': ('variant',), 'offset': ('offset',),
}
_ALIASES = {alias: field for field, aliases in _KEYS.items() for alias in aliases}


def _field(key):
    return _ALIASES.get(re.sub(r'[\s_*`\-.()]+', '', str(key).lower()))


def _canonical(item):
    out = {}
    for key, value in item.items():
        field = _field(key)
        if field and field not in out and value not in (None, ''):
            out[field] = value.strip() if isinstance(value, str) else value
    return out


def _json_items(text):
    candidates = [text]
    candidates += re.findall(r'```(?:json)?\s*\n(.*?)```', text, re.S)
    for opener, closer in (('{', '}'), ('[', ']')):
        a, b = text.find(opener), text.rfind(closer)
        if 0 <= a < b:
            candidates.append(text[a:b + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            data = next((data[k] for k in ('effects', 'sfx', 'sounds', 'эффекты') if isinstance(data.get(k), list)), None)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
    return None


_KV = re.compile(r'^\s*(?:[-*•+]\s*)?(?:\*\*|__)?([A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё _\-()]{0,30}?)(?:\*\*|__)?\s*(?::|：|=|\s—\s|\s–\s)\s*(.+?)\s*$')
_TIME_IN_TEXT = re.compile(r'(\d{1,2}:\d{1,2}(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:с|s|сек)\b)')
_LINE_EFFECT = re.compile(r'^\s*(?:[-*•+]|\d+[.)])?\s*\[?(\d{1,2}:\d{1,2}(?:[.,]\d+)?|\d+(?:[.,]\d+)?)\s*(?:с|s|сек)?\]?'
                          r'(?:\s*(?:–|—|-|→)\s*(\d{1,2}:\d{1,2}(?:[.,]\d+)?|\d+(?:[.,]\d+)?)\s*(?:с|s|сек)?)?'
                          r'\s*(?:\(([^)]*)\))?\s*[—–:\-]\s*(.+)$')
_HEADS = (re.compile(r'^\s*#{2,6}\s+(.+?)\s*#*\s*$'), re.compile(r'^\s*\d+[.)]\s+(.+?)\s*$'), re.compile(r'^\s*\*\*(.+?)\*\*'))


def _sections(text):
    """Секции «## SFX n» (или нумерованные пункты) со строками «- поле: значение»."""
    items, current = [], None
    for raw in text.split('\n'):
        line = raw.rstrip()
        kv = _KV.match(line)
        field = _field(kv[1]) if kv else None
        if field:
            if current is None or field in current:
                current = {'_head': '', '_kv': 0}
                items.append(current)
            current[field] = kv[2].strip().strip('`')
            current['_kv'] += 1
            continue
        head = next((m for m in (h.match(line) for h in _HEADS) if m), None)
        if head:
            current = {'_head': head[1].strip('*# ').strip(), '_kv': 0}
            items.append(current)
    out = []
    for item in items:
        head, count = item.pop('_head'), item.pop('_kv')
        if not count:
            continue
        if head and 'name' not in item:
            name = re.sub(r'^(?:sfx|эффект|звук|effect|sound)\s*#?\d*\s*[.:·—–-]*\s*', '', head, flags=re.I)
            name = _TIME_IN_TEXT.sub('', name).strip(' ·—–-:()[]*')
            if name:
                item['name'] = name
        if head and 'time' not in item:
            found = _TIME_IN_TEXT.search(head)
            if found:
                item['time'] = found[1]
        if any(k in item for k in ('time', 'prompt', 'search')):
            out.append(item)
    return out


def _table(text):
    rows = [r.strip() for r in text.split('\n') if r.strip().startswith('|')]
    if len(rows) < 3:
        return []
    split = lambda r: [c.strip() for c in r.strip('|').split('|')]
    header = [_field(h) for h in split(rows[0])]
    if 'time' not in header or not ({'prompt', 'name', 'search'} & set(header)):
        return []
    out = []
    for row in rows[1:]:
        cells = split(row)
        if all(re.fullmatch(r':?-{2,}:?', c) for c in cells if c):
            continue
        out.append({f: v for f, v in zip(header, cells) if f and v})
    return out


def _lines(text):
    """Строки «0:12.4 — Треск костра (6 с): dry wood campfire crackling»."""
    out = []
    for line in text.split('\n'):
        m = _LINE_EFFECT.match(line)
        if not m or not m[4].strip():
            continue
        rest = m[4].strip().strip('*')
        item = {'time': m[1]}
        if m[2]:
            item['end'] = m[2]
        for hint in filter(None, (m[3], rest)):
            length = re.search(r'\(?(\d+(?:[.,]\d+)?)\s*(?:с|s|сек)\.?\)', hint) if hint is rest else re.search(r'(\d+(?:[.,]\d+)?)\s*(?:с|s|сек)', hint)
            if length and 'duration' not in item:
                item['duration'] = length[1]
        rest = re.sub(r'\s*\(\d+(?:[.,]\d+)?\s*(?:с|s|сек)\.?\)', '', rest)
        if ':' in rest:
            name, prompt = rest.split(':', 1)
            item.update(name=name.strip(' *'), prompt=prompt.strip())
        else:
            item['prompt'] = rest
        out.append(item)
    return out


def parse(text):
    """Ответ внешней нейросети (Markdown, JSON или свой формат) → список эффектов для clean_all."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Вставьте ответ нейросети или выберите файл')
    if len(text) > 400_000:
        raise ValueError('Слишком большой текст: максимум 400 000 символов')
    body = re.sub(r'<!--.*?-->', '', text.replace('\r\n', '\n').replace('\r', '\n'), flags=re.S).strip()
    items = _json_items(body)
    if items is None:
        plain = re.sub(r'^\s*```[\w-]*\s*$', '', body, flags=re.M)
        items = _sections(plain) or _table(plain) or _lines(plain)
    items = [i for i in (_canonical(i) for i in items) if i]
    if not items:
        raise ValueError('Не найдено ни одного эффекта. Ожидается формат из задания: секции «## SFX 1» '
                         'со строками «- time: 12.4», «- duration: 2», «- prompt: …».')
    return items


# --------------------------------------------------------------------------- #
# Встроенный синтез: события на Python + фоновые шумы FFmpeg, без сети и ключей
# --------------------------------------------------------------------------- #
TAU = 2 * math.pi


def _norm(x, peak=1.0):
    top = max(max(x, default=0.0), -min(x, default=0.0))
    return [v * peak / top for v in x] if top > 0 else x


def _burst(rng, length, decay, hp=0.0, lp=0.0, attack=.0008):
    """Шумовой всплеск: щелчок, хруст, треск. Однополюсные фильтры, экспоненциальное затухание."""
    n = max(1, int(length * RATE))
    out = [0.0] * n
    a_lp = 1.0 - math.exp(-TAU * lp / RATE) if lp else 1.0
    c_hp = math.exp(-TAU * hp / RATE) if hp else 0.0
    k = math.exp(-1.0 / (max(decay, 1e-4) * RATE))
    att = max(1, int(attack * RATE))
    rnd = rng.random
    y = hy = px = 0.0
    env = 1.0
    for i in range(n):
        y += a_lp * (rnd() * 2 - 1 - y)
        if c_hp:
            hy = c_hp * (hy + y - px)
            px = y
            v = hy
        else:
            v = y
        if i < att:
            out[i] = v * i / att
        else:
            out[i] = v * env
            env *= k
    return out


def _bandpass(x, freq, q):
    """Резонатор (биквад RBJ, 0 дБ в пике): корпус двери, стекло, металл."""
    w = TAU * min(freq, RATE * .45) / RATE
    alpha = math.sin(w) / (2 * q)
    a0 = 1 + alpha
    b0, b2, a1, a2 = alpha / a0, -alpha / a0, -2 * math.cos(w) / a0, (1 - alpha) / a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(x)
    for i, v in enumerate(x):
        y = b0 * v + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, y
        out[i] = y
    return out


def _tone(length, partials, attack=.002, glide=1.0):
    """Сумма затухающих синусов: колокол, стекло, глухой удар (с понижением тона)."""
    n = max(1, int(length * RATE))
    out = [0.0] * n
    att = max(1, int(attack * RATE))
    step = glide ** (1.0 / n) if glide != 1 else 1.0
    for freq, amp, decay in partials:
        if freq >= RATE * .45 or amp <= 0:
            continue
        k = math.exp(-1.0 / (max(decay, 1e-4) * RATE))
        env, phase, f = amp, 0.0, freq * TAU / RATE
        for i in range(n):
            phase += f
            f *= step
            out[i] += math.sin(phase) * env * (i / att if i < att else 1.0)
            env *= k
            if env < 1e-5:
                break
    return out


def _chirp(length, f0, f1, fm=0.0, depth=0.0, shape=2.0):
    """Птичья трель, сверчок, пузырёк: синус с изменением частоты и мягкой огибающей."""
    n = max(1, int(length * RATE))
    out = [0.0] * n
    phase = 0.0
    for i in range(n):
        p = i / n
        f = f0 * (f1 / f0) ** p + (depth * math.sin(TAU * fm * i / RATE) if depth else 0.0)
        phase += TAU * f / RATE
        out[i] = math.sin(phase) * math.sin(math.pi * p) ** shape
    return out


def _sweep(rng, length, lo, hi, peak=.6, q=1.2, rise=2.0, fall=1.6):
    """Свист пролёта: шум через полосовой фильтр с бегущей частотой (Chamberlin SVF)."""
    n = max(1, int(length * RATE))
    out = [0.0] * n
    low = band = 0.0
    damp = 1.0 / q
    rnd = rng.random
    for i in range(n):
        p = i / n
        if p < peak:
            x = p / peak
            f, env = lo + (hi - lo) * x * x, x ** rise
        else:
            x = (1 - p) / (1 - peak)
            f, env = lo + (hi - lo) * x, x ** fall
        c = 2 * math.sin(math.pi * min(f, RATE * .2) / RATE)
        high = rnd() * 2 - 1 - low - damp * band
        band += c * high
        low += c * band
        out[i] = band * env
    return out


def _creak_wave(rng, length, rate0, rate1, res):
    """Скрип: «прилипание-срыв» — серия импульсов с плавающим темпом через резонансы дерева."""
    n = max(1, int(length * RATE))
    x = [0.0] * n
    phase = drift = 0.0
    for i in range(n):
        p = i / n
        drift = drift * .9995 + (rng.random() - .5) * .004
        phase += (rate0 + (rate1 - rate0) * (.5 - .5 * math.cos(math.pi * p))) * (1 + drift * 8) / RATE
        if phase >= 1:
            phase -= 1
            x[i] = (.6 + .4 * rng.random()) * math.sin(math.pi * p) ** .5
    out = [0.0] * n
    for freq, q, gain in res:
        for i, v in enumerate(_bandpass(x, freq, q)):
            out[i] += v * gain
    return out


def _lfo(freq, depth, phase=0.0):
    """Медленная модуляция громкости (tremolo в FFmpeg не принимает частоты ниже 0.1 Гц и всегда стартует с одной фазы)."""
    return f"volume='{1 - depth / 2:.3f}+{depth / 2:.3f}*sin(2*PI*{freq:.4f}*t+{phase:.2f})':eval=frame"


def _slow_lfos(chain, seed):
    """Медленные tremolo (< 1 Гц) → _lfo со случайной фазой: фоны не «дышат» одинаково с первой секунды."""
    rng = random.Random(seed)
    return re.sub(r'tremolo=f=([\d.]+):d=([\d.]+)',
                  lambda m: _lfo(float(m[1]), float(m[2]), rng.uniform(0, TAU)) if float(m[1]) < 1 else m[0], chain)


class _Synth:
    def __init__(self, text, length, kind, seed):
        self.text, self.length, self.kind = text, length, kind
        self.rng = random.Random(seed)
        self.n = max(1, int(round(length * RATE)))
        self.left = array('f', bytes(4 * self.n))
        self.right = array('f', bytes(4 * self.n))
        self.beds, self.post, self.events = [], [], 0

    def has(self, *words):
        return _matches(self.text, words)

    def put(self, at, samples, gain=1.0, pan=0.0):
        start = int(at * RATE)
        if start >= self.n or gain <= 0 or not samples:
            return
        angle = (max(-1.0, min(1.0, pan)) + 1) * math.pi / 4
        gl, gr = gain * math.cos(angle) * 1.41421356, gain * math.sin(angle) * 1.41421356
        left, right = self.left, self.right
        first = max(0, -start)
        for j in range(first, min(len(samples), self.n - start)):
            v = samples[j]
            left[start + j] += v * gl
            right[start + j] += v * gr
        self.events += 1

    def bed(self, color, db, chain=''):
        """Фоновый шум FFmpeg (стерео, независимые сиды) с целевым средним уровнем db."""
        self.beds.append(('noise', color, db, chain, self.rng.randrange(1, 2 ** 30)))

    def hum(self, expr, db, chain=''):
        self.beds.append(('expr', expr, db, chain, self.rng.randrange(1, 2 ** 30)))

    def times(self, rate, start=0.0, end=None, jitter=None):
        """Пуассоновский поток событий со «сгущениями»."""
        end = self.length if end is None else end
        t, phase, out = start, self.rng.random() * TAU, []
        while len(out) < 20000:
            dens = rate * (.45 + .55 * (.5 + .5 * math.sin(phase + t * TAU * (jitter or .17))))
            t += self.rng.expovariate(max(dens, .05))
            if t >= end - .02:
                break
            out.append(t)
        return out

    # --- общие звуки ---------------------------------------------------- #
    def crackle(self, rate, start=0.0, end=None, hp=(900, 2200), lp=(5000, 11000), decay=(.0012, .006), pop=.1, spread=.6, level=1.0):
        rng = self.rng
        for t in self.times(rate, start, end):
            amp = level * (.06 + .94 * rng.random() ** 3)
            if rng.random() < pop:
                b = _bandpass(_burst(rng, .07, rng.uniform(.006, .016), hp=250, lp=4000), rng.uniform(500, 1500), 1.4)
                self.put(t, _norm(b), min(1.0, amp * 1.4), rng.uniform(-spread, spread))
            else:
                d = rng.uniform(*decay)
                b = _burst(rng, min(.05, d * 7), d, hp=rng.uniform(*hp), lp=rng.uniform(*lp))
                self.put(t, _norm(b), amp, rng.uniform(-spread, spread))

    def thud(self, at, freq=70.0, amp=1.0, decay=.09, pan=0.0, noise=.6):
        rng = self.rng
        self.put(at, _tone(decay * 5, [(freq, 1, decay), (freq * 2.1, .25, decay * .5)], attack=.001, glide=.6), amp, pan)
        if noise:
            self.put(at, _norm(_burst(rng, decay * 3, decay * .5, lp=1400)), amp * noise, pan)

    def click(self, at, freq=3000.0, q=4.0, amp=1.0, pan=0.0, decay=.003):
        b = _bandpass(_burst(self.rng, max(.02, decay * 8), decay, hp=600, lp=12000), freq, q)
        self.put(at, _norm(b), amp, pan)

    def metal(self, at, base, amp=1.0, decay=.6, pan=0.0, ratios=(1, 2.76, 5.4, 8.93)):
        rng = self.rng
        partials = [(base * r * rng.uniform(.99, 1.01), 1 / (i + 1) ** .7, decay / (1 + i * .6)) for i, r in enumerate(ratios)]
        self.put(at, _norm(_tone(min(decay * 4, 6.0), partials, attack=.0008)), amp, pan)
        self.click(at, min(9000, base * 2), 2, amp * .4, pan, .002)

    def bubble(self, at, f0, amp=1.0, pan=0.0):
        rng = self.rng
        length = rng.uniform(.02, .07)
        self.put(at, _chirp(length, f0, f0 * rng.uniform(1.25, 1.9), shape=.8), amp, pan)

    def rustle(self, at, length, hp=1500, lp=8000, amp=1.0, pan=0.0):
        rng = self.rng
        b = _burst(rng, length, length * rng.uniform(.25, .5), hp=hp, lp=lp, attack=length * .3)
        flutter = rng.uniform(9, 22)
        b = [v * (.55 + .45 * math.sin(TAU * flutter * i / RATE + 1.3) ** 2) for i, v in enumerate(b)]
        self.put(at, _norm(b), amp, pan)

    def step(self, at, surface, amp=1.0, pan=0.0):
        rng = self.rng
        if surface in ('snow', 'gravel', 'leaves', 'sand'):
            count, length, hp, lp, d = {'snow': (34, .17, 1700, 9000, (.0008, .003)), 'gravel': (24, .14, 700, 6500, (.002, .006)),
                                        'leaves': (18, .22, 1400, 9000, (.002, .008)), 'sand': (26, .16, 1000, 7000, (.001, .004))}[surface]
            for _ in range(count):
                x = rng.random() ** .8 * length
                b = _burst(rng, .03, rng.uniform(*d), hp=hp, lp=lp)
                self.put(at + x, _norm(b), amp * math.sin(math.pi * x / length) * rng.uniform(.3, 1) * .8, pan + rng.uniform(-.08, .08))
            self.thud(at, rng.uniform(60, 80), amp * .45, .025, pan, noise=0)
            return
        body, ring, q = {'wood': (115, 420, 4), 'metal': (150, 900, 14), 'stone': (90, 2300, 2.5), 'water': (80, 900, 1)}.get(surface, (95, 1800, 2.5))
        for delay, gain in ((0, 1.0), (rng.uniform(.045, .075), .55)):
            self.click(at + delay, ring * rng.uniform(.9, 1.1), q, amp * gain * .9, pan, rng.uniform(.004, .008))
            self.thud(at + delay, body * rng.uniform(.92, 1.08), amp * gain * .55, .03, pan, noise=.3)
        if surface == 'metal':
            self.metal(at, rng.uniform(380, 520), amp * .25, .35, pan, (1, 2.4, 4.1))
        if surface == 'water':
            for k in range(5):
                self.bubble(at + rng.uniform(0, .12), rng.uniform(400, 1200), amp * .4, pan)

    def space(self):
        if self.has('cave', 'tunnel', 'cathedral', 'church', 'hall', 'warehouse', 'stairwell', 'basement', 'parking garage',
                    'пещер', 'тоннел', 'туннел', 'собор', 'храм', 'зал', 'склад', 'подвал', 'подъезд', 'колодец'):
            self.post.append('aecho=0.8:0.55:67|113|167|229:0.32|0.24|0.17|0.11')
        elif self.has('room', 'indoor', 'inside', 'kitchen', 'corridor', 'hallway', 'bathroom', 'apartment', 'office',
                      'комнат', 'внутри', 'кухн', 'коридор', 'ванн', 'квартир', 'офис', 'в доме', 'помещени'):
            self.post.append('aecho=0.85:0.35:23|41|59:0.22|0.14|0.08')
        if self.has('distant', 'far away', 'in the distance', 'далек', 'вдалек', 'издалек', 'вдали'):
            self.post += ['lowpass=f=2600', 'aecho=0.8:0.4:90|160:0.25|0.15']
        if self.has('muffled', 'behind the wall', 'through the wall', 'приглуш', 'за стеной', 'за дверью'):
            self.post.append('lowpass=f=900')
        if self.has('radio', 'walkie', 'phone speaker', 'по телефону', 'рация', 'радио'):
            self.post.append('highpass=f=400,lowpass=f=3200')


@functools.lru_cache(maxsize=4096)
def _pattern(word):
    w = word.strip().replace('ё', 'е')
    return re.compile(r'(?<!\w)' + re.escape(w) + (r'(?!\w)' if word.endswith(' ') else ''))


def _matches(text, words):
    return any(_pattern(w).search(text) for w in words)


# --- рецепты ------------------------------------------------------------- #
def _fire(s):
    rng = s.rng
    if s.has('match', 'спичк'):
        s.rustle(0.02, .22, 1800, 10000, 1.0)
        s.put(.12, _norm(_sweep(rng, min(.9, s.length * .8), 400, 2600, .25, 1.0)), .5)
        s.crackle(5, .5, None, level=.4)
        s.bed('pink', -40, 'highpass=f=2500,lowpass=f=9000')
        return
    big = s.has('roar', 'big', 'large', 'bonfire', 'blaze', 'inferno', 'burning house', 'wildfire', 'пожар', 'больш', 'бушу')
    small = s.has('candle', 'small', 'tiny', 'свеч', 'маленьк', 'небольш')
    s.bed('brown', -21 if big else -27, f'lowpass=f={480 if big else 360},tremolo=f=0.23:d=0.4,' + _lfo(.07, .3, rng.uniform(0, 6.28)))
    s.bed('pink', -34 if big else -39, 'highpass=f=2800,lowpass=f=9500,tremolo=f=1.7:d=0.5')
    s.crackle(26 if big else 6 if small else 15, pop=.16 if big else .1)
    for _ in range(int(s.length / (3 if big else 5))):
        t = rng.uniform(0, max(.01, s.length - .3))
        for k in range(rng.randint(3, 6)):
            s.click(t + k * rng.uniform(.008, .03), rng.uniform(900, 2200), 1.5, rng.uniform(.6, 1), rng.uniform(-.4, .4), .004)


def _rain(s):
    rng = s.rng
    heavy = s.has('heavy', 'downpour', 'storm', 'pouring', 'ливень', 'ливн', 'сильн', 'гроз')
    light = s.has('light', 'drizzle', 'gentle', 'морос', 'слаб', 'мелк', 'тих')
    s.bed('pink', -25 if heavy else -36 if light else -30, 'highpass=f=500,lowpass=f=9000')
    s.bed('white', -40 if heavy else -46, 'highpass=f=5000,lowpass=f=14000')
    if heavy:
        s.bed('brown', -34, 'lowpass=f=300')
    for t in s.times(14 if light else 32 if not heavy else 50, jitter=.05):
        b = _burst(rng, .012, rng.uniform(.001, .0028), hp=rng.uniform(1500, 4000), lp=12000)
        s.put(t, _norm(b), .15 + .85 * rng.random() ** 2, rng.uniform(-.9, .9))
    if s.has('window', 'roof', 'umbrella', 'tin', 'gutter', 'окн', 'стекл', 'крыш', 'зонт', 'подоконн', 'карниз'):
        for t in s.times(5):
            s.click(t, rng.uniform(1500, 4200), 8, rng.uniform(.3, .8), rng.uniform(-.7, .7), .006)
    if s.has('thunder', 'гром') and s.length > 6:
        _thunder_at(s, rng.uniform(1, s.length * .5), not s.has('distant', 'далек', 'вдалек'))


def _thunder_at(s, at, close):
    rng = s.rng
    length = min(s.length - at, rng.uniform(4, 7))
    if length <= .5:
        return
    n = int(length * RATE)
    swells = [(rng.uniform(.0, .5) * length, rng.uniform(.3, 1.2), rng.uniform(.5, 1.0)) for _ in range(rng.randint(3, 6))]
    for channel, pan in ((0, -.5), (1, .5)):
        out, y, y2 = [0.0] * n, 0.0, 0.0
        a = 1 - math.exp(-TAU * (160 if close else 90) / RATE)
        for i in range(n):
            t = i / RATE
            y += a * (rng.random() * 2 - 1 - y)
            y2 += a * (y - y2)
            env = sum(g * math.exp(-((t - c) / w) ** 2) for c, w, g in swells) * math.exp(-t / (length * .45))
            out[i] = y2 * env
        s.put(at, _norm(out), .9, pan)
    if close:
        s.put(at, _norm(_burst(rng, .5, .12, hp=700, lp=9000, attack=.002)), .55)
        s.crackle(70, at, at + .35, hp=(1500, 3000), decay=(.002, .006), pop=.05, level=.5)


def _thunder(s):
    s.bed('brown', -40, 'lowpass=f=200')
    at = 0.0
    while at < s.length - 1:
        _thunder_at(s, at, not s.has('distant', 'далек', 'вдалек', 'far'))
        at += s.rng.uniform(8, 15) if s.kind == 'ambience' else s.length


def _wind(s):
    rng = s.rng
    strong = s.has('strong', 'storm', 'howl', 'blizzard', 'gust', 'gale', 'сильн', 'вьюг', 'метел', 'бур', 'вой', 'порыв', 'ураган')
    s.bed('pink', -24 if strong else -30, f'highpass=f=120,lowpass=f=900,tremolo=f={rng.uniform(.1, .16):.3f}:d=0.7,' + _lfo(.043, .5, rng.uniform(0, 6.28)))
    s.bed('pink', -32 if strong else -39, f'highpass=f=500,lowpass=f=2600,tremolo=f={rng.uniform(.17, .25):.3f}:d=0.85')
    s.bed('brown', -30, 'lowpass=f=160,' + _lfo(.08, .5, rng.uniform(0, 6.28)))
    if strong or s.has('whistl', 'chimney', 'вой', 'свист', 'труб', 'щел'):
        s.bed('white', -33, f'bandpass=f={rng.uniform(600, 1100):.0f}:width_type=q:w=14,tremolo=f=0.13:d=0.9')
    if s.has('leaves', 'trees', 'forest', 'листв', 'деревь', 'лес'):
        for t in s.times(1.5):
            s.rustle(t, rng.uniform(.3, .9), 1500, 8000, rng.uniform(.3, .7), rng.uniform(-.7, .7))
    if s.kind != 'ambience' and s.length < 5:
        s.post.append(f'afade=t=in:d={s.length * .4:.2f},afade=t=out:st={s.length * .45:.2f}:d={s.length * .55:.2f}')


def _water(s):
    rng = s.rng
    if s.has('pour', 'fill', 'налива', 'льет', 'льёт', 'налил'):
        s.bed('pink', -26, 'highpass=f=400,lowpass=f=3500,tremolo=f=6:d=0.3')
        for t in s.times(40):
            s.bubble(t, 300 + 900 * t / s.length + rng.uniform(0, 300), rng.uniform(.2, .6), rng.uniform(-.2, .2))
    elif s.has('faucet', 'tap', 'shower', 'sink', 'кран', 'душ', 'раковин'):
        s.bed('white', -27, 'highpass=f=900,lowpass=f=6500')
        for t in s.times(25):
            s.bubble(t, rng.uniform(500, 1500), rng.uniform(.2, .5), rng.uniform(-.3, .3))
    elif s.has('boil', 'кипит', 'кипени', 'кипяч', 'бурл'):
        s.bed('pink', -34, 'highpass=f=1500,lowpass=f=6000')
        for t in s.times(30):
            s.bubble(t, rng.uniform(150, 500), rng.uniform(.3, .9), rng.uniform(-.4, .4))
    else:
        big = s.has('river', 'waterfall', 'рек', 'водопад')
        s.bed('pink', -26 if big else -31, f'highpass=f=250,lowpass=f={3000 if big else 2400},tremolo=f=0.4:d=0.2')
        s.bed('white', -40, 'highpass=f=2000,lowpass=f=6000,tremolo=f=5.3:d=0.3')
        for t in s.times(12 if big else 22):
            s.bubble(t, rng.uniform(300, 1400), rng.uniform(.15, .6), rng.uniform(-.8, .8))


def _waves(s):
    period, phase = s.rng.uniform(6.5, 9.5), s.rng.uniform(0, TAU)
    s.bed('brown', -23, 'lowpass=f=500,' + _lfo(1 / period, .8, phase))
    s.bed('pink', -30, 'highpass=f=1200,lowpass=f=9000,' + _lfo(1 / period, .95, phase - .7))
    s.bed('pink', -38, 'highpass=f=300,lowpass=f=1500')


def _splash(s):
    rng = s.rng
    big = s.has('big', 'dive', 'jump', 'plunge', 'body', 'cannonball', 'нырн', 'прыгн', 'больш', 'упал в вод')
    s.put(0.0, _norm(_burst(rng, .6 if big else .35, .13 if big else .07, hp=200, lp=6500, attack=.004)), 1.0)
    if big:
        s.thud(0.0, 60, .7, .1, noise=0)
    for _ in range(18 if big else 9):
        s.bubble(rng.uniform(.05, .7), rng.uniform(300, 1300), rng.uniform(.2, .5), rng.uniform(-.5, .5))
    for _ in range(14 if big else 6):
        s.click(rng.uniform(.2, 1.3), rng.uniform(1500, 4000), 3, rng.uniform(.1, .35), rng.uniform(-.8, .8), .004)


def _drip(s):
    rng = s.rng
    s.space()
    if not s.post:
        s.post.append('aecho=0.8:0.5:45|90|140:0.3|0.2|0.12')
    interval = .4 if s.has('fast', 'rapid', 'быстр', 'част') else .9
    t = .02
    while t < s.length - .05:
        s.put(t, _chirp(.035, rng.uniform(900, 1900), rng.uniform(1800, 3200), shape=.6), rng.uniform(.6, 1.0), rng.uniform(-.3, .3))
        s.click(t, 2500, 4, .25, 0, .002)
        if s.kind == 'oneshot' and s.length < 1.2:
            break
        t += interval * rng.uniform(.75, 1.3)


def _footsteps(s):
    rng = s.rng
    surface = ('snow' if s.has('snow', 'снег', 'снеж', 'сугроб') else
               'gravel' if s.has('gravel', 'pebble', 'гравий', 'гравию', 'щебен', 'камешк') else
               'leaves' if s.has('leaves', 'grass', 'forest floor', 'twigs', 'листь', 'листв', 'трав', 'ветк') else
               'sand' if s.has('sand', 'песк', 'песок') else
               'water' if s.has('puddle', 'mud', 'water', 'луж', 'гряз', 'воде') else
               'wood' if s.has('wood', 'floorboard', 'stairs', 'deck', 'дерев', 'паркет', 'половиц', 'лестниц', 'доск') else
               'metal' if s.has('metal', 'iron', 'grate', 'металл', 'желез') else
               'stone' if s.has('concrete', 'stone', 'tile', 'asphalt', 'pavement', 'marble', 'бетон', 'камн', 'камен', 'плитк', 'асфальт', 'мрамор') else 'default')
    pace = (.31 if s.has('run', 'sprint', 'rush', 'бег', 'бежит', 'убега', 'мчит') else
            .85 if s.has('slow', 'creep', 'sneak', 'tiptoe', 'cautious', 'медлен', 'крад', 'осторожн', 'цыпочк') else .53)
    soft = .6 if s.has('soft', 'quiet', 'sneak', 'creep', 'тих', 'осторожн', 'крад') else 1.0
    if s.length < pace * 1.3:
        s.step(0.02, surface, soft)
    else:
        t, i = .02, 0
        while t < s.length - .12:
            s.step(t, surface, soft * (1.0 if i % 2 else .86) * rng.uniform(.85, 1.0), -.08 if i % 2 else .08)
            t += pace * rng.uniform(.94, 1.06)
            i += 1
    if surface == 'wood' and s.has('creak', 'скрип'):
        s.put(rng.uniform(0, max(.01, s.length - 1)), _norm(_creak_wave(rng, min(1.0, s.length), 60, 110, ((480, 6, 1), (1300, 8, .5)))), .4)
    s.space()


def _knock(s):
    rng = s.rng
    metal = s.has('metal', 'iron', 'pipe', 'металл', 'желез', 'труб')
    count = max(1, min(6, int(round(min(s.length, 1.6) / .22))))
    gap = rng.uniform(.17, .23)
    for k in range(count):
        at = .01 + k * gap * rng.uniform(.95, 1.05)
        amp = rng.uniform(.8, 1.0) * (1.08 if k == count - 1 else 1)
        if metal:
            s.metal(at, rng.uniform(420, 560), amp * .7, .5)
        else:
            excite = _burst(rng, .09, .004, lp=6000)
            body = [a * .9 + b * .6 for a, b in zip(_bandpass(excite, rng.uniform(170, 230), 7), _bandpass(excite, rng.uniform(620, 820), 5))]
            s.put(at, _norm(body), amp)
            s.thud(at, rng.uniform(90, 110), amp * .5, .04, noise=.2)
            s.click(at, 2600, 2, amp * .25, 0, .002)
    if not s.has('outside', 'outdoor', 'улиц', 'снаружи'):
        s.post.append('aecho=0.85:0.3:19|37|53:0.2|0.12|0.07')


def _creak(s):
    rng = s.rng
    length = min(s.length, rng.uniform(.9, 2.2)) if s.kind != 'ambience' else 0
    if s.kind == 'ambience':
        t = rng.uniform(.2, 1.5)
        while t < s.length - 1:
            d = min(s.length - t, rng.uniform(.8, 2.0))
            s.put(t, _norm(_creak_wave(rng, d, rng.uniform(40, 80), rng.uniform(70, 140), ((rng.uniform(380, 650), 6, 1), (rng.uniform(1100, 1700), 9, .5)))), rng.uniform(.4, .9), rng.uniform(-.6, .6))
            t += d + rng.uniform(2, 6)
        s.bed('brown', -44, 'lowpass=f=200')
    else:
        high = s.has('squeak', 'rusty', 'hinge', 'писк', 'ржав', 'петл')
        r0, r1 = (rng.uniform(120, 200), rng.uniform(260, 420)) if high else (rng.uniform(35, 70), rng.uniform(80, 160))
        s.put(0.0, _norm(_creak_wave(rng, length, r0, r1, ((rng.uniform(420, 700), 7, 1), (rng.uniform(1200, 1900), 10, .6), (rng.uniform(2600, 3400), 12, .25)))), 1.0)
    s.space()


def _door(s):
    rng = s.rng
    if s.has('slam', 'bang', 'хлоп', 'захлоп', 'хлопн'):
        s.thud(0.0, rng.uniform(55, 70), 1.0, .14, noise=.8)
        s.put(0.0, _norm(_bandpass(_burst(rng, .3, .05, lp=4000), rng.uniform(140, 200), 4)), .7)
        s.click(.02, 2600, 6, .45, 0, .006)
        for k in range(4):
            s.click(.06 + k * rng.uniform(.03, .05), rng.uniform(2000, 3500), 8, .25 / (k + 1), 0, .004)
        s.post.append('aecho=0.8:0.45:31|57|89:0.3|0.2|0.12')
        return
    closing = s.has('close', 'shut', 'закры', 'закрыв')
    s.click(0.02, 2200, 6, .6, 0, .005)
    s.click(0.09, 1800, 6, .45, 0, .005)
    if s.length > .8:
        s.put(.15, _norm(_creak_wave(rng, min(1.2, s.length - .3), 45, 90, ((500, 6, 1), (1400, 9, .4)))), .35)
    if closing:
        at = max(.2, min(s.length - .3, s.length * .75))
        s.thud(at, 75, .8, .08, noise=.5)
        s.click(at + .02, 2400, 6, .5, 0, .005)
    s.space()


def _glass(s):
    rng = s.rng
    if s.has('clink', 'toast', 'cheers', 'чок', 'чока', 'бокалы', 'звяк'):
        for at in (0.01, rng.uniform(.12, .2)):
            base = rng.uniform(2300, 3100)
            s.put(at, _norm(_tone(1.2, [(base, 1, .45), (base * 2.32, .5, .25), (base * 4.25, .3, .15), (base * 6.63, .15, .08)], attack=.0005)), rng.uniform(.7, 1))
        return
    s.put(0.0, _norm(_burst(rng, .25, .03, hp=2500, lp=14000, attack=.0005)), .9)
    s.thud(0.0, 90, .35, .05, noise=.3)
    for _ in range(rng.randint(30, 55)):
        at = min(s.length - .05, rng.expovariate(4.0))
        base = rng.uniform(2000, 9000)
        s.put(at, _norm(_tone(.35, [(base, 1, rng.uniform(.03, .2)), (base * rng.uniform(1.4, 2.9), .5, .05)], attack=.0003)),
              rng.uniform(.1, .6) * math.exp(-at * 1.5), rng.uniform(-.8, .8))


def _explosion(s):
    rng = s.rng
    if s.has('gun', 'shot', 'pistol', 'rifle', 'shotgun', 'выстрел', 'пистолет', 'ружь', 'винтовк', 'стрел'):
        s.put(0.0, _norm(_burst(rng, .04, .006, hp=500, lp=12000, attack=.0002)), 1.0)
        s.put(0.0, _norm(_burst(rng, .4, .06, lp=1800, attack=.0005)), .8)
        s.thud(0.0, 110, .7, .07, noise=0)
        s.post.append('aecho=0.8:0.6:120|260|430:0.35|0.22|0.12')
        return
    length = min(s.length, 4.0)
    n = int(length * RATE)
    for pan in (-.4, .4):
        out, y, y2 = [0.0] * n, 0.0, 0.0
        a = 1 - math.exp(-TAU * 140 / RATE)
        for i in range(n):
            t = i / RATE
            y += a * (rng.random() * 2 - 1 - y)
            y2 += a * (y - y2)
            out[i] = y2 * min(1.0, t / .012) * math.exp(-t / (length * .3))
        s.put(0.0, _norm(out), .95, pan)
    s.put(0.0, _norm(_burst(rng, .4, .08, hp=300, lp=9000, attack=.001)), .7)
    s.thud(0.0, 45, .9, .3, noise=0)
    s.crackle(30, .1, min(s.length, 2.5), hp=(600, 2000), pop=.2, level=.5)
    s.post.append('aecho=0.8:0.5:90|200:0.3|0.18')


def _impact(s):
    rng = s.rng
    heavy = 1.0 if s.has('heavy', 'huge', 'massive', 'hard', 'тяжел', 'мощн', 'сильн', 'громк') else .8
    if s.has('punch', 'kick', 'slap', 'кулак', 'пощечин', 'пинок', 'пнул', 'ударил'):
        s.put(0.0, _norm(_burst(rng, .12, .025, lp=3000, attack=.0005)), heavy)
        s.thud(0.0, rng.uniform(85, 110), heavy * .8, .06, noise=0)
        s.rustle(0.0, .12, 1200, 7000, heavy * .3)
    elif s.has('table', 'desk', 'стол', 'парт'):
        s.thud(0.0, rng.uniform(120, 150), heavy, .07, noise=.4)
        s.put(0.0, _norm(_bandpass(_burst(rng, .2, .02, lp=5000), rng.uniform(350, 450), 5)), heavy * .7)
        for k in range(rng.randint(3, 6)):
            s.click(rng.uniform(.03, .25), rng.uniform(1800, 4500), 6, .25, rng.uniform(-.4, .4), .004)
    elif s.has('metal', 'clang', 'pipe', 'anvil', 'sword', 'металл', 'лязг', 'желез', 'труб', 'меч'):
        s.metal(0.0, rng.uniform(280, 420), heavy, 1.0, 0, (1, 2.72, 5.1, 8.3, 11.9))
    elif s.has('fall', 'body', 'collapse', 'drop', 'падени', 'упал', 'рухнул', 'тело', 'уронил', 'свалил'):
        s.thud(0.0, rng.uniform(55, 70), heavy, .15, noise=.7)
        s.rustle(0.0, .25, 900, 5000, .35)
        for k in range(rng.randint(2, 5)):
            s.click(rng.uniform(.05, .4), rng.uniform(900, 2500), 3, .2, rng.uniform(-.5, .5), .006)
    else:
        s.thud(0.0, rng.uniform(60, 80), heavy, .12, noise=.7)
        s.click(0.0, 1800, 2, heavy * .35, 0, .004)
    s.space()


def _whoosh(s):
    rng = s.rng
    length = min(s.length, 2.5) if s.kind != 'ambience' else s.length
    if s.has('riser', 'rise', 'build', 'нараст', 'подъем'):
        wave = _sweep(rng, length, 200, 6000, .97, 2.0, 1.5, .5)
    elif s.has('swish', 'sword', 'blade', 'whip', 'взмах', 'меч', 'хлыст'):
        wave = _sweep(rng, min(length, .45), 1200, 7000, .55, 1.5)
    else:
        wave = _sweep(rng, length, 250, rng.uniform(2200, 3800), rng.uniform(.5, .65), 1.2)
    wave = _norm(wave)
    chunk = 2048
    for start in range(0, len(wave), chunk):
        p = start / max(1, len(wave))
        s.put(start / RATE, wave[start:start + chunk], 1.0, -.7 + 1.4 * p if not s.has('center', 'центр') else 0)
    if s.has('impact', 'boom', 'hit', 'удар', 'бум'):
        s.thud(max(0.0, length - .05), 50, 1.0, .25, noise=.5)


def _bell(s):
    rng = s.rng
    if s.has('doorbell', 'door bell', 'дверной звонок'):
        for at, f in ((0.01, 659.0), (.5, 523.0)):
            s.put(at, _norm(_tone(1.6, [(f, 1, .9), (f * 2, .35, .5), (f * 3, .12, .3), (f * 4.2, .08, .15)])), .9)
        return
    if s.has('church', 'cathedral', 'big bell', 'tower', 'церк', 'колокол', 'храм', 'собор', 'набат'):
        base = rng.uniform(190, 260)
        ratios = ((.5, .6, 4.0), (1, 1, 3.0), (1.183, .5, 2.2), (1.506, .4, 1.8), (2.0, .45, 1.5), (2.514, .25, 1.0), (2.662, .2, .9), (3.011, .2, .8), (4.166, .12, .5))
        strikes = max(1, int(s.length / 2.4)) if s.kind == 'ambience' or s.length > 4 else 1
        for k in range(strikes):
            s.put(k * 2.4 + .01, _norm(_tone(min(6.0, s.length - k * 2.4), [(base * r, a, d) for r, a, d in ratios])), .9)
        s.post.append('aecho=0.8:0.5:110|230:0.3|0.18')
        return
    if s.has('chime', 'wind chime', 'колокольчик', 'музыка ветра'):
        notes = (1046.5, 1174.7, 1318.5, 1568.0, 1760.0, 2093.0)
        for t in s.times(2.2 if s.kind == 'ambience' else 6):
            f = rng.choice(notes)
            s.put(t, _norm(_tone(2.0, [(f, 1, 1.6), (f * 2.76, .4, .6), (f * 5.4, .2, .25), (f * 8.93, .1, .1)], attack=.0005)), rng.uniform(.3, .8), rng.uniform(-.7, .7))
        return
    if s.has('school', 'electric bell', 'fire bell', 'школ', 'электрическ', 'пожарн'):
        n = int(min(s.length, 4) * 22)
        for k in range(n):
            s.put(k / 22, _tone(.08, [(1450, 1, .05), (3900, .4, .02)], attack=.0005), .5)
        return
    base = rng.uniform(1250, 1450)
    s.put(0.01, _norm(_tone(min(s.length, 2.5), [(base, 1, 1.0), (base * 2.76, .35, .4), (base * 5.4, .15, .15)], attack=.001)), .9)


def _phone(s):
    rng = s.rng
    if s.has('vibrat', 'вибр'):
        t = .02
        while t < s.length - .4:
            for k in range(2):
                wave = [math.sin(TAU * 165 * i / RATE) * .6 + (rng.random() * 2 - 1) * .4 * math.sin(TAU * 165 * i / RATE) for i in range(int(.35 * RATE))]
                s.put(t + k * .55, _norm(_bandpass(wave, 900, 1.2)), .8)
            t += 2.2
        return
    old = s.has('old', 'rotary', 'vintage', 'landline', 'стар', 'дисков', 'стационар')
    t = .02
    while t < s.length - .3:
        if old:
            for k in range(int(1.6 * 20)):
                s.put(t + k / 20, _tone(.06, [(2350 if k % 2 else 3100, 1, .03), (5200, .3, .01)], attack=.0005), .5)
            t += 5.0
        else:
            for start in (0, .6):
                wave = [math.sin(TAU * 400 * i / RATE) + math.sin(TAU * 450 * i / RATE) for i in range(int(.4 * RATE))]
                s.put(t + start, _norm(wave), .6)
            t += 3.0
        if s.kind == 'oneshot' and t > 3.2:
            break


def _alarm(s):
    rng = s.rng
    if s.has('siren', 'police', 'ambulance', 'сирен', 'полиц', 'скорой', 'скорая'):
        fm, fc, dev = (2.8, 900, 450) if s.has('yelp', 'fast') else (.28, 950, 380)
        phase = f'2*PI*({fc}*t-{dev / (TAU * fm):.4f}*cos(2*PI*{fm}*t))'
        s.hum(f'sin({phase})+0.35*sin(2*{phase})+0.15*sin(3*{phase})', -20, 'lowpass=f=4500')
        s.post += ['aecho=0.8:0.4:150|330:0.25|0.15']
        return
    if s.has('alarm clock', 'будильник'):
        t = .02
        while t < s.length - .3:
            for k in range(4):
                s.put(t + k * .14, _tone(.07, [(2500, 1, 1), (7500, .3, 1)], attack=.001), .7)
            t += 1.0
        return
    if s.has('heart monitor', 'ecg', 'monitor', 'кардиомонитор', 'монитор'):
        t = .02
        while t < s.length - .1:
            s.put(t, _tone(.12, [(1050, 1, 1)], attack=.003), .6)
            t += .9
        return
    if s.has('alarm', 'тревог', 'сигнализац', 'klaxon'):
        t, k = .0, 0
        while t < s.length - .1:
            f = 760 if k % 2 else 960
            s.put(t, _tone(.48, [(f, 1, 9), (f * 3, .3, 9), (f * 5, .15, 9)], attack=.004), .6)
            t += .5
            k += 1
        return
    count = 2 if s.has('double', 'two', 'двойн', 'два') else 1
    for k in range(count):
        s.put(.01 + k * .18, _tone(.13, [(rng.choice((880.0, 988.0, 1175.0)), 1, .3), (2637, .1, .1)], attack=.004), .8)


def _heartbeat(s):
    bpm = 118 if s.has('fast', 'racing', 'pounding', 'panic', 'част', 'бешен', 'колот', 'быстр', 'паник') else 60 if s.has('slow', 'calm', 'медлен', 'спокойн') else 78
    period = 60 / bpm
    t = .02
    while t < s.length - .15:
        s.put(t, _norm(_tone(.25, [(48, 1, .06), (96, .3, .03)], attack=.004, glide=.8)), 1.0)
        s.put(t, _norm(_burst(s.rng, .1, .03, lp=180)), .5)
        if t + .3 * period < s.length - .1:
            s.put(t + .3 * period, _norm(_tone(.2, [(62, 1, .045), (124, .25, .02)], attack=.003, glide=.85)), .75)
        t += period
    s.post.append('lowpass=f=500')


def _clock(s):
    rng = s.rng
    interval = .5 if s.has('fast', 'stopwatch', 'timer', 'быстр', 'секундомер', 'таймер') else 1.0
    big = s.has('grandfather', 'wall clock', 'old clock', 'антиквар', 'старинн', 'напольн', 'стенн', 'больш')
    t, k = .05, 0
    while t < s.length - .05:
        s.click(t, (2100 if big else 3200) if k % 2 == 0 else (1700 if big else 2600), 6, .8, 0, .003 if not big else .006)
        s.click(t + .004, 900, 3, .3, 0, .004)
        t += interval
        k += 1
    if big:
        s.post.append('aecho=0.8:0.35:27|49:0.22|0.12')


def _typing(s):
    rng = s.rng
    machine = s.has('typewriter', 'машинк')
    t, k = .03, 0
    while t < s.length - .06:
        space = rng.random() < .15
        if machine:
            s.click(t, rng.uniform(1500, 2200), 3, rng.uniform(.7, 1), rng.uniform(-.2, .2), .008)
            s.thud(t, 140, .5, .02, noise=.4)
        else:
            s.click(t, rng.uniform(2200, 4200) * (.7 if space else 1), 3, rng.uniform(.45, .8) * (1.2 if space else 1), rng.uniform(-.25, .25), .004)
            s.put(t + .002, _norm(_bandpass(_burst(rng, .03, .008, lp=3000), rng.uniform(350, 500), 3)), .35)
        k += 1
        t += rng.uniform(.06, .18) + (rng.uniform(.25, .6) if rng.random() < .12 else 0)
    if machine and s.length > 3:
        s.put(s.length - 1.2, _norm(_tone(1.0, [(2600, 1, .6), (5400, .3, .2)])), .4)


def _click(s):
    rng = s.rng
    if s.has('lock', 'key turn', 'latch', 'bolt', 'замок', 'замк', 'засов', 'щеколд'):
        for k in range(rng.randint(2, 3)):
            s.click(.02 + k * rng.uniform(.08, .14), rng.uniform(2500, 3600), 7, rng.uniform(.6, 1), 0, .006)
        s.metal(.02, 3200, .2, .12, 0, (1, 2.4))
    elif s.has('cock', 'reload', 'slide', 'затвор', 'перезаряд', 'взвел'):
        for at in (.02, .22):
            s.click(at, rng.uniform(1600, 2000), 8, 1.0, 0, .01)
            s.metal(at, 1800, .25, .15, 0, (1, 2.7))
    elif s.has('camera', 'shutter', 'фотоаппарат', 'камер', 'снимок'):
        s.click(.02, 3000, 3, 1.0, 0, .004)
        s.put(.03, _norm(_bandpass(_burst(rng, .08, .04, lp=6000), 1600, 2)), .3)
        s.click(.11, 2500, 3, .8, 0, .004)
    else:
        s.click(.02, rng.uniform(2500, 3800), 4, 1.0, 0, .003)
        s.click(.02 + rng.uniform(.05, .09), rng.uniform(2200, 3200), 4, .6, 0, .003)
        s.put(.02, _norm(_bandpass(_burst(rng, .03, .006, lp=3000), 800, 2)), .3)


def _keys(s):
    rng = s.rng
    coins = s.has('coin', 'монет', 'мелоч')
    length = min(s.length, 1.4) if s.kind != 'ambience' else s.length
    for _ in range(int(max(8, length * 16))):
        at = rng.uniform(0, max(.01, length - .1))
        base = rng.uniform(4000, 8000) if coins else rng.uniform(2600, 6500)
        s.put(at, _norm(_tone(.4, [(base, 1, rng.uniform(.04, .2)), (base * 2.31, .4, .05), (base * 3.9, .2, .03)], attack=.0003)),
              rng.uniform(.25, .9), rng.uniform(-.4, .4))
    s.rustle(0.0, min(.5, length), 3000, 11000, .2)


def _paper(s):
    rng = s.rng
    if s.has('crumple', 'crinkle', 'scrunch', 'смина', 'мнет', 'мнёт', 'смят', 'скомк'):
        s.crackle(45, 0, min(s.length, 1.6), hp=(1500, 3000), lp=(7000, 12000), decay=(.002, .008), pop=0, spread=.3)
    elif s.has('writ', 'pen', 'pencil', 'scribbl', 'пишет', 'ручк', 'карандаш', 'запис'):
        t = .03
        while t < s.length - .1:
            d = rng.uniform(.08, .3)
            s.rustle(t, d, 2500, 7000, rng.uniform(.4, .8), .1)
            t += d + rng.uniform(.02, .2)
    else:
        t = .02
        while t < s.length - .1:
            d = rng.uniform(.25, .45)
            s.put(t, _norm(_sweep(rng, d, 1500, 7000, .5, .9)), .8, rng.uniform(-.3, .3))
            s.crackle(20, t, t + d, hp=(2000, 4000), pop=0, level=.35, spread=.3)
            if s.kind == 'oneshot' and s.length < 2:
                break
            t += d + rng.uniform(.6, 2.5)


def _rustle(s):
    rng = s.rng
    cloth = s.has('cloth', 'fabric', 'clothes', 'jacket', 'coat', 'blanket', 'ткан', 'одежд', 'куртк', 'пальто', 'одеял', 'плащ')
    hp, lp = (500, 4500) if cloth else (1500, 9000)
    if s.kind == 'ambience':
        s.bed('pink', -36, f'highpass=f={hp},lowpass=f={lp},tremolo=f=0.3:d=0.6')
    for t in s.times(4 if s.kind == 'ambience' else 9):
        s.rustle(t, rng.uniform(.05, .3), hp, lp, rng.uniform(.3, 1), rng.uniform(-.5, .5))
    if not cloth:
        s.crackle(6, hp=(2000, 4000), pop=0, level=.3)


def _crowd(s):
    rng = s.rng
    if s.has('applause', 'clapping', 'аплод', 'хлопают', 'овац'):
        length = s.length
        for t in s.times(55, jitter=.02):
            env = min(1.0, t / .4, (length - t) / 1.0)
            b = _bandpass(_burst(rng, .04, rng.uniform(.008, .018), hp=300), rng.uniform(800, 2400), 1.5)
            s.put(t, _norm(b), max(0.0, env) * rng.uniform(.4, 1), rng.uniform(-.9, .9))
        return
    s.bed('pink', -30, 'highpass=f=250,lowpass=f=2800')
    for i, (lo, hi, rate) in enumerate(((300, 1200, 3.3), (500, 2200, 4.7), (900, 3200, 6.1))):
        s.bed('pink', -33, f'highpass=f={lo},lowpass=f={hi},tremolo=f={rate}:d=0.6')
    s.bed('brown', -38, 'lowpass=f=200')
    if s.has('cafe', 'restaurant', 'bar', 'кафе', 'ресторан', 'бар', 'столов'):
        for t in s.times(.5):
            base = rng.uniform(2500, 4200)
            s.put(t, _norm(_tone(.5, [(base, 1, .15), (base * 2.4, .3, .06)], attack=.0005)), rng.uniform(.15, .4), rng.uniform(-.8, .8))
    s.post.append('aecho=0.85:0.35:29|47|71:0.2|0.12|0.07')


def _train(s):
    rng = s.rng
    subway = s.has('subway', 'metro', 'underground', 'метро', 'подземк')
    s.bed('brown', -22, 'lowpass=f=260,tremolo=f=0.3:d=0.2')
    s.bed('pink', -32, 'highpass=f=300,lowpass=f=2000')
    if subway:
        s.hum('0.5*sin(2*PI*120*t)+0.25*sin(2*PI*240*t)+0.1*sin(2*PI*360*t)', -40)
    t = rng.uniform(.2, .8)
    while t < s.length - .5:
        for k, at in enumerate((0, .11, .45, .56)):
            s.thud(t + at, rng.uniform(65, 80), .6 if k % 2 == 0 else .45, .04, noise=.4)
            s.click(t + at, rng.uniform(500, 800), 3, .3, 0, .01)
        t += rng.uniform(1.05, 1.3)


def _engine(s):
    rng = s.rng
    if s.has('plane', 'jet', 'aircraft', 'airplane', 'самолет', 'лайнер'):
        s.bed('pink', -24, 'highpass=f=200,lowpass=f=4000')
        s.bed('brown', -26, 'lowpass=f=300')
        s.hum('sin(2*PI*3100*t)+0.5*sin(2*PI*4650*t)', -46)
        return
    if s.has('helicopter', 'вертолет'):
        s.bed('brown', -28, 'lowpass=f=400')
        t = 0.0
        while t < s.length - .05:
            s.put(t, _norm(_burst(rng, .05, .02, lp=1500)), .8)
            t += 1 / 17
        s.hum('sin(2*PI*1800*t)', -44)
        return
    f0 = 55.0 if s.has('motorcycle', 'scooter', 'мотоцикл', 'мопед') else 44.0 if s.has('drive', 'driving', 'accelerat', 'едет', 'разгон') else 32.0
    harmonics = '+'.join(f'{1 / h ** .8:.3f}*sin(2*PI*{f0 * h:.2f}*(t+0.004*sin(2*PI*0.6*t))+{rng.uniform(0, 6):.2f})' for h in range(1, 11))
    s.hum(harmonics, -24, 'lowpass=f=1200')
    s.bed('brown', -30, 'lowpass=f=400')
    if s.has('traffic', 'road', 'street', 'city', 'трафик', 'дорог', 'улиц', 'город', 'шоссе'):
        s.bed('pink', -32, 'highpass=f=300,lowpass=f=2500,tremolo=f=0.11:d=0.5')
    if s.has('pass', 'pass by', 'passing', 'проезжа', 'промчал', 'пронос') and s.kind != 'ambience':
        mid = s.length / 2
        s.post.append(f"volume='0.15+0.85*exp(-pow((t-{mid:.2f})/{max(.3, s.length / 4):.2f},2))':eval=frame")


def _electric(s):
    rng = s.rng
    if s.has('spark', 'short circuit', 'zap', 'arc', 'искр', 'замыкан', 'разряд', 'коротит'):
        t = .02
        while t < s.length - .1:
            d = rng.uniform(.08, .4)
            s.crackle(90, t, t + d, hp=(2500, 5000), lp=(9000, 14000), decay=(.001, .004), pop=.05, level=.9, spread=.3)
            t += d + rng.uniform(.1, 1.2)
        s.hum('0.6*sin(2*PI*100*t)+0.3*sin(2*PI*200*t)+0.15*sin(2*PI*300*t)', -34)
        return
    if s.has('neon', 'fluorescent', 'flicker', 'неон', 'ламп', 'мерца'):
        s.hum('0.5*sin(2*PI*100*t)+0.4*sin(2*PI*200*t)+0.3*sin(2*PI*300*t)+0.2*sin(2*PI*400*t)+0.15*sin(2*PI*500*t)', -30, 'tremolo=f=7:d=0.25')
        s.bed('pink', -46, 'highpass=f=3000')
        return
    s.hum('0.5*sin(2*PI*50*t)+0.35*sin(2*PI*100*t)+0.2*sin(2*PI*150*t)+0.1*sin(2*PI*200*t)+0.06*sin(2*PI*250*t)', -28)
    s.bed('pink', -46, 'lowpass=f=1000')


def _birds(s):
    rng = s.rng
    if s.has('owl', 'сова', 'совы', 'филин', 'уханье', 'ухает'):
        t = rng.uniform(.2, 1)
        while t < s.length - 1:
            for k, d in enumerate((.35, .18, .45)):
                s.put(t, _chirp(d, 390, 360, 5, 6, .7), .8 if k != 1 else .5, -.3)
                t += d + .12
            t += rng.uniform(3, 6)
        s.post.append('aecho=0.8:0.4:120|260:0.3|0.15')
        s.bed('pink', -46, 'lowpass=f=900')
        return
    if s.has('crow', 'raven', 'ворон', 'карк'):
        t = rng.uniform(.1, .6)
        while t < s.length - .5:
            for k in range(rng.randint(2, 4)):
                wave = [(math.sin(TAU * 620 * i / RATE) * .5 + (rng.random() * 2 - 1) * .5) * math.sin(math.pi * i / (.28 * RATE)) for i in range(int(.28 * RATE))]
                s.put(t, _norm(_bandpass(wave, 1300, 2)), .8, .2)
                t += .4
            t += rng.uniform(2, 5)
        return
    species = [(rng.uniform(2500, 6000), rng.uniform(.6, 1.6), rng.uniform(20, 60), rng.uniform(.04, .12), rng.randint(3, 7),
                rng.uniform(1.5, 5), rng.uniform(-.8, .8), rng.uniform(.3, 1)) for _ in range(rng.randint(2, 4))]
    for f, ratio, fm, length, motif, gap, pan, amp in species:
        t = rng.uniform(0, gap)
        while t < s.length - .5:
            for k in range(motif):
                at = t + k * (length + rng.uniform(.03, .08))
                if at < s.length - .2:
                    s.put(at, _chirp(length, f * rng.uniform(.95, 1.05), f * ratio, fm, f * .05), amp * rng.uniform(.6, 1), pan)
            t += gap * rng.uniform(.7, 1.4) + motif * length
    if s.has('forest', 'park', 'лес', 'парк', 'сад') or s.kind == 'ambience':
        s.bed('pink', -40, 'highpass=f=150,lowpass=f=1200,tremolo=f=0.12:d=0.6')


def _crickets(s):
    rng = s.rng
    if s.has('cicada', 'цикад'):
        s.bed('white', -30, 'bandpass=f=5200:width_type=q:w=3,tremolo=f=24:d=0.7')
        return
    for _ in range(rng.randint(3, 5)):
        f, pulse, count, period, pan, amp = rng.uniform(4200, 4900), rng.uniform(.012, .018), rng.randint(3, 4), rng.uniform(.45, .9), rng.uniform(-.85, .85), rng.uniform(.3, 1)
        chirp = []
        for k in range(count):
            chirp += _chirp(pulse, f, f * .98, shape=1) + [0.0] * int(pulse * RATE)
        t = rng.uniform(0, period)
        while t < s.length - .2:
            s.put(t, chirp, amp * rng.uniform(.8, 1), pan)
            t += period * rng.uniform(.95, 1.05)
    s.bed('pink', -44, 'lowpass=f=800,tremolo=f=0.1:d=0.5')


def _magic(s):
    rng = s.rng
    length = min(s.length, 3.0) if s.kind != 'ambience' else s.length
    notes = [1046.5 * 2 ** (n / 12) for n in (0, 2, 4, 7, 9, 12, 14, 16, 19)]
    for k in range(int(length * 30)):
        at = rng.uniform(0, max(.01, length - .2))
        f = notes[min(len(notes) - 1, int(at / length * len(notes) + rng.uniform(-1.5, 1.5)))] * rng.choice((1, 2))
        s.put(at, _tone(.6, [(f, 1, rng.uniform(.08, .35)), (f * 2.76, .2, .05)], attack=.001), rng.uniform(.1, .45), rng.uniform(-.8, .8))
    if s.kind != 'ambience':
        s.put(0.0, _norm(_sweep(rng, length, 800, 6000, .5, 2)), .3)
    s.post.append('aecho=0.8:0.6:70|140|230:0.35|0.25|0.15')


def _drone(s):
    rng = s.rng
    f = 41.2 if s.has('deep', 'low', 'низк', 'глубок') else 55.0
    s.hum(f'sin(2*PI*{f}*t)+0.7*sin(2*PI*{f * 1.006:.3f}*t)+0.4*sin(2*PI*{f * 1.5:.2f}*t)+0.25*sin(2*PI*{f * 2.003:.3f}*t)', -26,
          'tremolo=f=0.11:d=0.35')
    s.bed('brown', -32, 'lowpass=f=220')
    if s.has('eerie', 'ominous', 'creepy', 'зловещ', 'жутк', 'тревожн'):
        s.bed('white', -40, f'bandpass=f={rng.uniform(1500, 2100):.0f}:width_type=q:w=20,' + _lfo(.07, .8, rng.uniform(0, 6.28)))


def _room(s):
    s.bed('brown', -30, 'lowpass=f=180')
    s.bed('pink', -46, 'highpass=f=200,lowpass=f=2500')
    if s.has('office', 'fridge', 'офис', 'холодильн'):
        s.hum('0.4*sin(2*PI*50*t)+0.2*sin(2*PI*100*t)', -44)


def _generic(s):
    if s.kind == 'ambience':
        return _room(s)
    if s.kind == 'transition':
        return _whoosh(s)
    s.thud(0.0, 70, .9, .1, noise=.6)
    s.click(0.0, 1800, 2, .3, 0, .004)
    s.space()


# Первое совпадение выигрывает: сначала узкие случаи («стук в дверь» раньше «двери»).
RECIPES = (
    ('fire', 'Треск огня', _fire, ('match strike', 'спичк', 'fire', 'campfire', 'bonfire', 'fireplace', 'flame', 'burning', 'crackl', 'embers', 'torch',
                                   'огон', 'огн', 'костер', 'камин', 'пламя', 'пожар', 'треск', 'трещ', 'тлеющ', 'факел', 'горит')),
    ('bell', 'Колокол и звон', _bell, ('doorbell', 'door bell', 'дверной звонок', 'wind chime', 'church bell')),
    ('thunder', 'Гром', _thunder, ('thunder', 'гром', 'грохот грозы')),
    ('rain', 'Дождь', _rain, ('rain', 'drizzle', 'downpour', 'raindrop', 'дожд', 'ливень', 'ливн', 'морос')),
    ('footsteps', 'Шаги', _footsteps, ('footstep', 'steps', 'walking', 'running feet', 'stomp', 'шаг', 'топот', 'ходьб', 'поступ', 'под ногами', 'хруст снега', 'скрип снега')),
    ('knock', 'Стук', _knock, ('knock', 'постуч', 'стук', 'стучит', 'стучат')),
    ('creak', 'Скрип', _creak, ('creak', 'squeak', 'скрип', 'скрежет')),
    ('door', 'Дверь', _door, ('door', 'gate', 'двер', 'калитк', 'ворот')),
    ('glass', 'Стекло', _glass, ('glass', 'shatter', 'window break', 'стекл', 'бокал', 'разбил', 'осколк')),
    ('explosion', 'Взрыв или выстрел', _explosion, ('explosion', 'explode', 'blast', 'detonat', 'gunshot', 'gun shot', 'gunfire', 'shot ',
                                                    'взрыв', 'выстрел', 'стрельб')),
    ('splash', 'Всплеск', _splash, ('splash', 'plunge', 'всплеск', 'плеск', 'брызг', 'плюх')),
    ('waves', 'Волны', _waves, ('waves', 'ocean', 'sea ', 'seashore', 'surf', 'shore', 'прибой', 'волн', 'море', 'морск', 'океан')),
    ('drip', 'Капли', _drip, ('drip', 'droplet', 'water drop', 'капл', 'капает', 'капа')),
    ('water', 'Вода', _water, ('water', 'stream', 'river', 'brook', 'creek', 'pour', 'faucet', 'bubbl', 'boil', 'вода', 'воды', 'воду', 'водой',
                               'ручей', 'ручь', 'река', 'реки', 'журч', 'льет', 'кран', 'пузыр', 'кипит', 'бурл', 'водопад')),
    ('wind', 'Ветер', _wind, ('wind', 'gust', 'breeze', 'storm', 'blizzard', 'howl', 'ветер', 'ветр', 'вьюг', 'метел', 'буря', 'бури', 'шторм', 'ураган')),
    ('heartbeat', 'Сердцебиение', _heartbeat, ('heartbeat', 'heart beat', 'heart pounding', 'сердц', 'пульс')),
    ('clock', 'Часы', _clock, ('clock', 'tick', 'часы', 'часов', 'тикань', 'тика', 'тикают')),
    ('phone', 'Телефон', _phone, ('phone', 'telephone', 'ringtone', 'cellphone', 'смартфон', 'телефон', 'мобильн')),
    ('bell', 'Колокол и звон', _bell, ('bell', 'chime', 'ding', 'gong', 'колокол', 'звон', 'гонг', 'динь')),
    ('alarm', 'Сигнал', _alarm, ('alarm', 'siren', 'beep', 'buzzer', 'notification', 'тревог', 'сирен', 'сигнал', 'будильник', 'писк', 'уведомлен', 'пищит')),
    ('typing', 'Клавиатура', _typing, ('typing', 'keyboard', 'typewriter', 'клавиатур', 'печата', 'клавиш')),
    ('click', 'Щелчок', _click, ('click', 'switch', 'button', 'lock', 'trigger', 'shutter', 'latch', 'щелч', 'щелк', 'клик', 'выключател', 'кнопк', 'замок', 'затвор')),
    ('keys', 'Ключи и монеты', _keys, ('keys', 'jingle', 'coins', 'chain', 'ключ', 'монет', 'цеп', 'звяк', 'бряца')),
    ('paper', 'Бумага', _paper, ('paper', 'page', 'book', 'letter', 'envelope', 'newspaper', 'бумаг', 'страниц', 'книг', 'письм', 'конверт', 'газет', 'листает')),
    ('rustle', 'Шорох', _rustle, ('rustl', 'leaves', 'cloth', 'fabric', 'clothes', 'bushes', 'grass', 'шорох', 'шурш', 'листь', 'листв', 'ткан', 'одежд', 'кусты', 'трав')),
    ('crowd', 'Толпа', _crowd, ('crowd', 'people', 'murmur', 'chatter', 'cafe', 'restaurant', 'market', 'applause', 'clapping',
                                'толп', 'люд', 'гомон', 'гул голосов', 'кафе', 'ресторан', 'рынок', 'аплод', 'зрител')),
    ('train', 'Поезд', _train, ('train', 'subway', 'metro', 'tram', 'railway', 'поезд', 'метро', 'электричк', 'трамва', 'вагон', 'рельс')),
    ('engine', 'Двигатель', _engine, ('engine', 'car ', 'cars', 'motor', 'truck', 'traffic', 'vehicle', 'bus ', 'plane', 'jet', 'helicopter',
                                      'двигател', 'мотор', 'машин', 'автомоб', 'трафик', 'грузовик', 'автобус', 'самолет', 'вертолет', 'мотоцикл')),
    ('electric', 'Электричество', _electric, ('electric', 'hum', 'buzz', 'spark', 'neon', 'transformer', 'static', 'жужж', 'искр', 'электр',
                                              'ламп', 'трансформатор', 'гуден', 'гудит')),
    ('birds', 'Птицы', _birds, ('owl', 'сова', 'совы', 'филин', 'crow', 'ворон', 'bird', 'chirp', 'tweet', 'птиц', 'щебет', 'чирик', 'пение птиц')),
    ('crickets', 'Сверчки', _crickets, ('cricket', 'insect', 'cicada', 'night', 'сверч', 'цикад', 'насеком', 'ночь', 'ночн')),
    ('birds', 'Птицы', _birds, ('forest', 'park', 'лес', 'парк')),
    ('impact', 'Удар', _impact, ('impact', 'hit', 'punch', 'slam', 'thud', 'thump', 'fall', 'drop', 'body', 'kick', 'smash', 'crash', 'bang',
                                 'удар', 'падени', 'упал', 'грох', 'бум', 'хлоп', 'рухнул', 'уронил')),
    ('whoosh', 'Пролёт', _whoosh, ('whoosh', 'swoosh', 'swish', 'swipe', 'fly by', 'flyby', 'riser', 'transition', 'свист', 'взмах', 'переход', 'пролет')),
    ('magic', 'Магия', _magic, ('magic', 'sparkle', 'shimmer', 'twinkle', 'fairy', 'маги', 'волшеб', 'искрящ', 'мерцан', 'сияни')),
    ('drone', 'Гул', _drone, ('drone', 'tension', 'ominous', 'eerie', 'rumble', 'гул', 'напряж', 'зловещ', 'тревожн', 'рокот')),
    ('room', 'Тишина помещения', _room, ('room tone', 'ambience', 'interior', 'silence', 'тишин', 'комнат', 'помещени')),
)


def recipe_for(effect):
    text = ' '.join(str(effect.get(k) or '') for k in ('prompt', 'search', 'name')).lower().replace('ё', 'е')
    for name, title, function, words in RECIPES:
        if _matches(text, words):
            return name, title, function, text
    return 'generic', 'Звук события', _generic, text


def _write_float_wav(path, left, right):
    inter = array('f', bytes(8 * len(left)))
    inter[0::2] = left
    inter[1::2] = right
    if sys.byteorder != 'little':
        inter.byteswap()
    data = inter.tobytes()
    header = b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVE' + b'fmt ' + \
        struct.pack('<IHHIIHH', 16, 3, 2, RATE, RATE * 8, 8, 32) + b'data' + struct.pack('<I', len(data))
    Path(path).write_bytes(header + data)


def _ffmpeg(args, timeout=300):
    run = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-y', *args], capture_output=True, text=True, timeout=timeout)
    if run.returncode:
        raise RuntimeError('FFmpeg: ' + (run.stderr.strip().splitlines() or ['ошибка'])[-1][:300])
    return run.stderr


def _mean_db(stderr):
    m = re.search(r'mean_volume:\s*(-?[\d.]+) dB', stderr)
    return float(m[1]) if m else None


def synthesize(effect, target):
    """Встроенный синтез: Python рисует события, FFmpeg — фоновые шумы; результат — float WAV."""
    name, title, function, text = recipe_for(effect)
    seed = int(hashlib.sha1(f'{text}|{effect.get("kind")}|{effect.get("variant", 0)}'.encode()).hexdigest()[:8], 16)
    length = max(.1, min(float(effect['duration']), 90.0))
    synth = _Synth(text, length, effect.get('kind', 'oneshot'), seed)
    function(synth)
    target = Path(target)
    work = Path(tempfile.mkdtemp(prefix='sfx-', dir=target.parent))
    try:
        inputs, chains, labels = [], [], []
        if synth.events:
            peak = max(max(synth.left), -min(synth.left), max(synth.right), -min(synth.right))
            events = work / 'events.wav'
            _write_float_wav(events, synth.left, synth.right)
            inputs += ['-i', str(events)]
            chains.append(f'[{len(labels)}:a]volume={0.9 / peak if peak > 0 else 1:.6f}[s{len(labels)}]')
            labels.append(f'[s{len(labels)}]')
        for index, (mode, source, db, chain, bed_seed) in enumerate(synth.beds):
            bed = work / f'bed{index}.wav'
            chain = _slow_lfos(chain, bed_seed)
            if mode == 'noise':
                graph = ';'.join(f'anoisesrc=d={length:.3f}:c={source}:r={RATE}:a=0.5:seed={bed_seed + side}' + (f',{chain}' if chain else '') + f'[{side}c]'
                                 for side in (0, 1)) + ';[0c][1c]join=inputs=2:channel_layout=stereo,volumedetect[out]'
            else:
                graph = f"aevalsrc=exprs='{source}':s={RATE}:d={length:.3f}" + (f',{chain}' if chain else '') + \
                    ',pan=stereo|c0=c0|c1=c0,volumedetect[out]'
            mean = _mean_db(_ffmpeg(['-filter_complex', graph, '-map', '[out]', '-c:a', 'pcm_f32le', str(bed)]))
            if mean is None:
                continue
            inputs += ['-i', str(bed)]
            chains.append(f'[{len(labels)}:a]volume={db - mean:.2f}dB[s{len(labels)}]')
            labels.append(f'[s{len(labels)}]')
        if not labels:
            raise RuntimeError('встроенный синтез не создал звук')
        mix = ''.join(labels) + (f'amix=inputs={len(labels)}:duration=longest:normalize=0' if len(labels) > 1 else 'anull')
        post = ','.join(synth.post + [f'atrim=0:{length:.3f}'])
        graph = ';'.join(chains + [f'{mix},{post}[out]'])
        _ffmpeg([*inputs, '-filter_complex', graph, '-map', '[out]', '-ar', str(RATE), '-ac', '2', '-c:a', 'pcm_f32le', str(target)])
    finally:
        for path in work.glob('*'):
            path.unlink(missing_ok=True)
        work.rmdir()
    return {'title': title, 'author': 'встроенный синтез', 'license': 'свободное использование', 'recipe': name}



# --------------------------------------------------------------------------- #
# Движки ElevenLabs и Freesound
# --------------------------------------------------------------------------- #
class EngineError(RuntimeError):
    """fatal=True — ключ не работает (нет кредитов, прав или ключ неверный): движок отключается до конца задачи."""

    def __init__(self, message, fatal=False):
        super().__init__(message)
        self.fatal = fatal


def _http(url, *, headers=None, body=None, timeout=60, limit=80 * 1024 * 1024):
    request = urllib.request.Request(url, data=body, headers={'User-Agent': USER_AGENT, **(headers or {})},
                                     method='POST' if body is not None else 'GET')
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise EngineError('файл слишком большой')
    return data


def _detail(error):
    """Причина из тела ошибки API: ElevenLabs {"detail": {"status", "message"}}, Freesound {"detail": "..."}."""
    try:
        body = error.read(8000).decode('utf-8', 'replace')
    except Exception:
        return ''
    try:
        data = json.loads(body)
    except ValueError:
        return _line(re.sub(r'<[^>]+>', ' ', body), 200)
    detail = data.get('detail') if isinstance(data, dict) else None
    if isinstance(detail, dict):
        return _line(' — '.join(str(detail[k]) for k in ('status', 'message') if detail.get(k)), 300)
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        return _line(detail[0].get('msg'), 300)
    if isinstance(detail, str):
        return _line(detail, 300)
    return _line(data.get('error') or data.get('message'), 300) if isinstance(data, dict) else ''


def _reason(error):
    return _line(getattr(error, 'reason', None) or error, 200)


def eleven_length(effect):
    """Длина генерации ElevenLabs (0.5–30 с). Подложка — бесшовная петля до 20 с, дальше её зацикливает сведение."""
    length = float(effect['duration'])
    if effect['kind'] == 'ambience':
        return float(min(20, max(5, math.ceil(length))))
    return min(30.0, max(.5, math.ceil(length * 2) / 2))


def _elevenlabs(effect, key, raw):
    body = json.dumps({'text': effect['prompt'][:450], 'duration_seconds': eleven_length(effect),
                       'prompt_influence': .35 if effect['kind'] == 'ambience' else .45,
                       'loop': effect['kind'] == 'ambience', 'model_id': 'eleven_text_to_sound_v2'}).encode()
    headers = {'xi-api-key': key, 'Content-Type': 'application/json', 'Accept': 'audio/mpeg'}
    data = b''
    for attempt in range(3):
        try:
            data = _http(ELEVEN_URL + '?output_format=mp3_44100_128', headers=headers, body=body, timeout=180)
            break
        except urllib.error.HTTPError as error:
            detail = _detail(error) or 'запрос отклонён'
            if error.code in (401, 402, 403):
                raise EngineError(f'ElevenLabs: {detail} (HTTP {error.code})', fatal=True)
            if error.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(4 * (attempt + 1))
                continue
            raise EngineError(f'ElevenLabs: {detail} (HTTP {error.code})', fatal=error.code == 429)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt < 1:
                time.sleep(2)
                continue
            raise EngineError(f'ElevenLabs недоступен: {_reason(error)}')
    if len(data) < 512:
        raise EngineError('ElevenLabs вернул пустой звук')
    Path(raw).write_bytes(data)
    return {'title': effect['prompt'][:160], 'author': 'ElevenLabs Sound Effects', 'license': 'сгенерировано по вашему ключу ElevenLabs'}


FREESOUND_FIELDS = 'id,name,username,license,duration,previews,url,avg_rating,num_downloads,tags'
_BAD_TAGS = ('music', 'melody', 'song', 'singing', 'vocal', 'voice', 'speech', 'talking', 'beat', 'synth')


def license_label(value):
    """Лицензия Freesound (название или URL) → ('CC0' | 'CC BY x.y', нужна ли атрибуция); некоммерческие — None."""
    text = str(value or '').lower()
    if not text or 'noncommercial' in text or 'by-nc' in text or 'sampling' in text:
        return None
    if 'creative commons 0' in text or 'zero' in text or 'cc0' in text or 'publicdomain' in text:
        return 'CC0', False
    if 'attribution' in text or '/by/' in text:
        version = re.search(r'/by/(\d\.\d)', text)
        return f'CC BY {version[1] if version else "4.0"}', True
    return None


def _fs_range(effect):
    length, kind = float(effect['duration']), effect['kind']
    if kind == 'ambience':
        return round(min(length, 10.0), 1), 900.0
    if kind == 'transition':
        return .2, round(max(2.0, min(20.0, 3 * length)), 1)
    return .1, round(max(1.5, min(30.0, 4 * length)), 1)


def _fs_queries(effect):
    words = effect['search'].lower().split()
    found = [' '.join(words), ' '.join(words[:2]), _search_words(effect['prompt']),
             (words[0] + (' ambience' if effect['kind'] == 'ambience' else '')) if words else '']
    out = []
    for query in found:
        query = query.strip()
        if query and query not in out:
            out.append(query)
    return out[:4]


def _fs_candidates(results, effect):
    need, kind, out = float(effect['duration']), effect['kind'], []
    for rank, item in enumerate(results if isinstance(results, list) else []):
        if not isinstance(item, dict):
            continue
        lic = license_label(item.get('license'))
        preview = item['previews'].get('preview-hq-mp3') if isinstance(item.get('previews'), dict) else None
        if not lic or not isinstance(preview, str) or not preview.startswith('https://'):
            continue
        host = urllib.parse.urlparse(preview).hostname or ''
        if host != 'freesound.org' and not host.endswith('.freesound.org'):
            continue
        length = _num(item.get('duration'), 0.0, 0.0, 1e6)
        score = -.35 * rank + (.5 if lic[0] == 'CC0' else 0) + .25 * math.log10(1 + _num(item.get('num_downloads'), 0, 0, 1e9)) \
            + .15 * _num(item.get('avg_rating'), 0, 0, 5)
        if kind != 'ambience' and length > need * 3:
            score -= .3 * math.log2(length / (need * 3))
        if kind == 'ambience' and length < need:
            score -= .4
        tags = ' '.join(str(t) for t in item.get('tags') or []).lower()
        if any(re.search(r'(?<![a-z])' + w + r'(?![a-z])', tags) for w in _BAD_TAGS):
            score -= 1.0
        out.append((score, rank, item, lic, preview))
    out.sort(key=lambda c: (-c[0], c[1]))
    return out[:6]


def _fs_search(key, query, low, high):
    params = {'query': f'{query} -music -melody -song', 'fields': FREESOUND_FIELDS, 'page_size': 15, 'sort': 'score',
              'filter': f'duration:[{low:g} TO {high:g}] license:("Creative Commons 0" OR "Attribution")'}
    for attempt in range(2):
        try:
            data = _http(FREESOUND_URL + '?' + urllib.parse.urlencode(params), headers={'Authorization': f'Token {key}'},
                         timeout=40, limit=4 * 1024 * 1024)
            return json.loads(data).get('results') or []
        except urllib.error.HTTPError as error:
            detail = _detail(error) or 'запрос отклонён'
            if error.code in (401, 403):
                raise EngineError(f'Freesound: {detail} (HTTP {error.code})', fatal=True)
            if error.code == 429:
                if attempt < 1:
                    time.sleep(6)
                    continue
                raise EngineError('Freesound: превышен лимит запросов (60 в минуту, 2000 в сутки)', fatal=True)
            if error.code >= 500 and attempt < 1:
                time.sleep(3)
                continue
            raise EngineError(f'Freesound: {detail} (HTTP {error.code})')
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, AttributeError) as error:
            if attempt < 1:
                time.sleep(2)
                continue
            raise EngineError(f'Freesound недоступен: {_reason(error)}')
    return []


def _freesound(effect, key, raw):
    low, high = _fs_range(effect)
    picked = None
    for query in _fs_queries(effect):
        for floor in ((low, 2.0) if effect['kind'] == 'ambience' and low > 2 else (low,)):
            candidates = _fs_candidates(_fs_search(key, query, floor, high), effect)
            if candidates:
                picked = candidates[int(effect.get('variant') or 0) % len(candidates)]
                break
        if picked:
            break
    if not picked:
        raise EngineError(f'Freesound: не нашлось записи CC0/CC BY по запросу «{effect["search"]}»')
    _, _, item, (label, attribution), preview = picked
    try:
        data = _http(preview, timeout=120, limit=40 * 1024 * 1024)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise EngineError(f'Freesound: не удалось скачать запись: {_reason(error)}')
    Path(raw).write_bytes(data)
    link = item.get('url') if isinstance(item.get('url'), str) and re.match(r'https://freesound\.org/', item['url']) else ''
    return {'title': _line(item.get('name'), 200) or effect['search'], 'author': _line(item.get('username'), 100),
            'license': label, 'link': link, 'attribution': attribution}


# --------------------------------------------------------------------------- #
# Кэш клипов: <история>/<часть>/sfx-cache/<ключ>.wav|.mp3|.json
# --------------------------------------------------------------------------- #
_KEY_LOCKS: dict = {}
_KEY_GUARD = threading.Lock()


def cache_dir(sid, part):
    return AUDIO_ROOT / str(int(sid)) / str(int(part)) / 'sfx-cache'


def clip_urls(sid, part, key):
    base = f'/api/stories/{int(sid)}/audio-files/{int(sid)}/{int(part)}/sfx-cache/{key}'
    return base + '.wav', base + '.mp3'


def cache_key(engine, effect):
    variant = int(effect.get('variant') or 0)
    if engine == 'elevenlabs':
        parts = (effect['prompt'], eleven_length(effect), effect['kind'], variant)
    elif engine == 'freesound':
        parts = (effect['search'], effect['prompt'], effect['kind'], _fs_range(effect), variant)
    else:
        parts = (RECIPE_VERSION, effect['prompt'], effect['search'], effect['name'], effect['kind'],
                 round(float(effect['duration']), 2), variant)
    return hashlib.sha1(json.dumps([engine, *parts], ensure_ascii=False).encode()).hexdigest()[:24]


def signature(effect, pref):
    """Что влияет на выбор звука сетевого движка; время, громкость и фейды — нет."""
    data = [pref, effect['prompt'], effect['search'], effect['kind'], int(effect.get('variant') or 0)]
    return hashlib.sha1(json.dumps(data, ensure_ascii=False).encode()).hexdigest()[:16]


def _key_lock(path):
    with _KEY_GUARD:
        if len(_KEY_LOCKS) > 5000:
            for name in [n for n, lock in _KEY_LOCKS.items() if not lock.locked()]:
                _KEY_LOCKS.pop(name, None)
        return _KEY_LOCKS.setdefault(str(path), threading.Lock())


def _cached(folder, key):
    return (folder / f'{key}.wav').is_file() and (folder / f'{key}.json').is_file()


def _meta(folder, key):
    try:
        meta = json.loads((folder / f'{key}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    try:
        os.utime(folder / f'{key}.wav')
    except OSError:
        pass
    return meta


def _probe_length(path):
    run = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(path)],
                         capture_output=True, text=True, timeout=60)
    try:
        return float(run.stdout.strip())
    except ValueError:
        raise RuntimeError('не удалось прочитать звук') from None


def finalize(raw, folder, key, kind, meta, limit):
    """Сырой звук → <key>.wav (стерео 44.1 кГц, пик −1 dBFS), <key>.mp3 для браузера и <key>.json с метаданными."""
    folder = Path(folder)
    work = folder / f'.{key}.{secrets.token_hex(4)}.work.wav'
    tmp_wav, tmp_mp3 = folder / f'.{key}.{secrets.token_hex(4)}.wav', folder / f'.{key}.{secrets.token_hex(4)}.mp3'
    try:
        lead = ',silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.01' if kind != 'ambience' else ''
        stderr = _ffmpeg(['-i', str(raw), '-vn', '-af',
                          f'aformat=sample_fmts=flt:sample_rates={RATE}:channel_layouts=stereo{lead},atrim=0:{limit:.3f},volumedetect',
                          '-c:a', 'pcm_f32le', str(work)])
        peak = re.search(r'max_volume:\s*(-?[\d.]+) dB', stderr)
        mean = _mean_db(stderr)
        if not peak or mean is None or mean < -75:
            raise EngineError('звук пустой или слишком тихий')
        length = _probe_length(work)
        if length < .05:
            raise EngineError('звук слишком короткий')
        loop = kind == 'ambience' and meta.get('engine') != 'elevenlabs' and length > 3
        gain = (-3.0 if loop else -1.0) - float(peak[1])
        chain = f'volume={gain:.2f}dB'
        if loop:
            # Бесшовная петля: хвост плавно перетекает в начало, сведение может крутить клип по кругу.
            x = min(1.0, length * .08)
            cut = length - x
            chain += (f',asplit=2[a][b];[a]atrim=0:{cut:.4f},asetpts=PTS-STARTPTS,afade=t=in:st=0:d={x:.4f}:curve=qsin[h];'
                      f'[b]atrim={cut:.4f},asetpts=PTS-STARTPTS,afade=t=out:st=0:d={x:.4f}:curve=qsin[t];'
                      f'[h][t]amix=inputs=2:duration=first:normalize=0')
            length = cut
        mp3 = True
        try:
            _ffmpeg(['-i', str(work), '-filter_complex', f'[0:a]{chain},asplit=2[w][m]',
                     '-map', '[w]', '-c:a', 'pcm_s16le', '-f', 'wav', str(tmp_wav),
                     '-map', '[m]', '-c:a', 'libmp3lame', '-b:a', '128k', '-f', 'mp3', str(tmp_mp3)])
        except RuntimeError:
            mp3 = False  # FFmpeg без libmp3lame: браузер загрузит WAV
            _ffmpeg(['-i', str(work), '-filter_complex', f'[0:a]{chain}[w]', '-map', '[w]', '-c:a', 'pcm_s16le', '-f', 'wav', str(tmp_wav)])
        info = {'engine': meta.get('engine'), 'length': round(length, 3), 'mean': round(mean + gain, 2),
                'peak': round(float(peak[1]) + gain, 2), 'mp3': mp3,
                'created': round(time.time())}
        for name in ('title', 'author', 'license', 'link', 'recipe'):
            if meta.get(name):
                info[name] = _line(meta[name], 300)
        if meta.get('attribution'):
            info['attribution'] = True
        os.replace(tmp_wav, folder / f'{key}.wav')
        if mp3:
            os.replace(tmp_mp3, folder / f'{key}.mp3')
        side = folder / f'.{key}.{secrets.token_hex(4)}.json'
        side.write_text(json.dumps(info, ensure_ascii=False), encoding='utf-8')
        os.replace(side, folder / f'{key}.json')
        return info
    finally:
        for path in (work, tmp_wav, tmp_mp3):
            path.unlink(missing_ok=True)


def mix_gain(meta, kind):
    """Множитель клипа при громкости 1: подложка в среднем −20 dB (тихие треск и капли поднимаются до +10 dB),
    плотные разовые звуки не громче −16 dB в среднем, остальные разовые — с пиком −1 dBFS."""
    mean = _num((meta or {}).get('mean'), None, -120.0, 6.0)
    if mean is None:
        return 1.0
    if kind == 'ambience':
        peak = _num((meta or {}).get('peak'), -1.0, -60.0, 0.0)
        db = max(-30.0, min(REF_AMBIENCE_DB - mean, 10.0, 6.0 - peak))
    else:
        db = min(0.0, MAX_ONESHOT_MEAN_DB - mean)
    return round(10 ** (db / 20), 4)


def engine_order(pref, k):
    """(движки по порядку, задуманный движок, проблема выбора)."""
    if pref in ('elevenlabs', 'freesound'):
        if k.get(pref):
            return [pref, 'procedural'], pref, ''
        return ['procedural'], pref, f'{ENGINE_TITLES[pref]}: не задан API-ключ (Настройки → Звуковые эффекты)'
    if pref == 'procedural':
        return ['procedural'], 'procedural', ''
    order = [e for e in ('elevenlabs', 'freesound') if k.get(e)] + ['procedural']
    return order, order[0], ''


def _make_source(sid, part, engine, key, sig, pref, meta, kind, fallback=False, error=''):
    clip, preview = clip_urls(sid, part, key)
    source = {'engine': engine, 'key': key, 'sig': sig, 'pref': pref, 'clip': clip, 'gain': mix_gain(meta, kind),
              'length': round(_num(meta.get('length'), 0.0, 0.0, 3600.0), 3)}
    if meta.get('mp3'):
        source['preview'] = preview
    for name in ('title', 'author', 'license', 'link', 'recipe'):
        if meta.get(name):
            source[name] = _line(meta[name], 300)
    if meta.get('attribution'):
        source['attribution'] = True
    if fallback:
        source['fallback'] = True
    if error:
        source['error'] = _line(error, 300)
    return source


def _build(sid, part, engine, key, effect, k):
    folder = cache_dir(sid, part)
    with _key_lock(folder / key):
        if _cached(folder, key):
            meta = _meta(folder, key)
            if meta:
                return meta
        raw = folder / f'.{key}.{secrets.token_hex(4)}.{"wav" if engine == "procedural" else "mp3"}'
        try:
            if engine == 'elevenlabs':
                info = _elevenlabs(effect, k['elevenlabs'], raw)
            elif engine == 'freesound':
                info = _freesound(effect, k['freesound'], raw)
            else:
                info = synthesize(effect, raw)
            return finalize(raw, folder, key, effect['kind'], dict(info, engine=engine), MAX_CLIP[effect['kind']])
        finally:
            raw.unlink(missing_ok=True)


def ensure(sid, part, effect, pref='auto', k=None, disabled=None, reuse_any=False):
    """Клип эффекта (из кэша или новый) → source. Время, громкость и фейды на клип не влияют."""
    k = keys() if k is None else k
    disabled = {} if disabled is None else disabled
    folder = cache_dir(sid, part)
    folder.mkdir(parents=True, exist_ok=True)
    sig, old = signature(effect, pref), effect.get('source') or {}
    if old.get('key') and _cached(folder, old['key']):
        short = old.get('engine') == 'elevenlabs' and effect['kind'] != 'ambience' and \
            float(effect['duration']) > float(old.get('length') or 0) + .3
        if reuse_any or (old.get('engine') != 'procedural' and old.get('sig') == sig and not old.get('fallback') and not short):
            meta = _meta(folder, old['key'])
            if meta:
                return _make_source(sid, part, old['engine'], old['key'], sig, pref, meta, effect['kind'],
                                    old.get('fallback'), old.get('error', ''))
    order, intended, problem = engine_order(pref, k)
    problems = [problem] if problem else []
    for engine in order:
        if engine in disabled:
            problems.append(disabled[engine])
            continue
        try:
            meta = _build(sid, part, engine, cache_key(engine, effect), effect, k)
        except EngineError as error:
            if error.fatal:
                disabled.setdefault(engine, str(error))
            problems.append(str(error))
            continue
        except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as error:
            problems.append(f'{ENGINE_TITLES[engine]}: {error}')
            continue
        return _make_source(sid, part, engine, cache_key(engine, effect), sig, pref, meta, effect['kind'],
                            engine != intended, '; '.join(dict.fromkeys(problems)))
    raise RuntimeError('; '.join(dict.fromkeys(problems)) or 'звук не создан')


def render_effects(sid, part, effects, pref='auto', progress=None, cancelled=None, reuse_any=False):
    """Клипы для всех эффектов (2 потока). Возвращает предупреждения; эффект без клипа остаётся без source."""
    k, disabled, warnings = keys(), {}, []
    total, done, lock = len(effects), 0, threading.Lock()
    if progress:
        progress(0, total)

    def work(effect):
        nonlocal done
        if cancelled and cancelled():
            return
        try:
            effect['source'] = ensure(sid, part, effect, pref, k, disabled, reuse_any)
        except Exception as error:
            effect.pop('source', None)
            with lock:
                warnings.append(f'«{effect["name"]}»: звук не создан — {str(error)[:200]}')
        with lock:
            done += 1
            if progress:
                progress(done, total)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, effects))
    return list(dict.fromkeys(disabled.values())) + warnings


def credits(effects):
    """Записи Freesound ролика; для CC BY автора нужно указать в описании видео."""
    out, seen = [], set()
    for effect in effects:
        source = effect.get('source') or {}
        if source.get('engine') != 'freesound' or not source.get('link') or source['link'] in seen:
            continue
        seen.add(source['link'])
        out.append({'title': source.get('title', ''), 'author': source.get('author', ''), 'license': source.get('license', ''),
                    'link': source['link'], 'attribution': bool(source.get('attribution'))})
    return out


def prune_cache(sid, part, keep=()):
    """Кэш части не больше CACHE_LIMIT: удаляем давно не использованные клипы, которых нет в текущем листе."""
    folder = cache_dir(sid, part)
    if not folder.is_dir():
        return
    now, groups = time.time(), {}
    for path in folder.iterdir():
        try:
            stat = path.stat()
        except OSError:
            continue
        if path.name.startswith('.'):
            if now - stat.st_mtime > 3600:
                path.unlink(missing_ok=True)
            continue
        groups.setdefault(path.name.split('.')[0], []).append((path, stat))
    size = sum(stat.st_size for files in groups.values() for _, stat in files)
    if size <= CACHE_LIMIT:
        return
    for _, key in sorted((max(stat.st_mtime for _, stat in files), key) for key, files in groups.items() if key not in keep):
        for path, stat in groups[key]:
            path.unlink(missing_ok=True)
            size -= stat.st_size
        if size <= CACHE_LIMIT * .8:
            break


# --------------------------------------------------------------------------- #
# Задачи: ИИ-план, импорт и пересоздание звуков
# --------------------------------------------------------------------------- #
def _plural(n, one, few, many):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def summary(effects):
    counts = {}
    for effect in effects:
        engine = (effect.get('source') or {}).get('engine')
        if engine:
            counts[engine] = counts.get(engine, 0) + 1
    text = f'Готово: {len(effects)} {_plural(len(effects), "эффект", "эффекта", "эффектов")}'
    if counts:
        text += ' (' + ', '.join(f'{ENGINE_TITLES[e]} — {n}' for e, n in counts.items()) + ')'
    missing = sum(1 for e in effects if not e.get('source'))
    fallback = sum(1 for e in effects if (e.get('source') or {}).get('fallback'))
    if fallback:
        text += f'; заменено встроенным синтезом или другим движком: {fallback}'
    if missing:
        text += f'; без звука: {missing}'
    return text


def _animation(api, sid, part, data):
    try:
        aid = int(data.get('animationId') or 0)
    except (TypeError, ValueError):
        aid = 0
    animation = api.store.one('SELECT * FROM animations WHERE id=? AND story_id=? AND part=?', (aid, sid, part))
    if not animation:
        raise ValueError('Сначала откройте сохранённый ролик этой части')
    return animation


def _duration(data):
    value = data.get('duration')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 1 <= value <= 3600:
        raise ValueError('Некорректная длительность ролика')
    return float(value)


def export(api, sid, part, data):
    """Кнопка «Экспорт»: Markdown-задание для внешней нейросети."""
    animation = _animation(api, sid, part, data)
    level_key(data.get('effectsLevel'))
    return export_task(api, sid, part, animation, data, _duration(data))


def _prune_jobs(jobs):
    now = time.time()
    for jid in [j for j, job in jobs.items() if str(job.get('mode', '')).startswith('sfx-') and
                job.get('status') not in ('queued', 'running') and now - job.get('createdAt', now) > 3600]:
        jobs.pop(jid, None)


def start(api, sid, part, action, data):
    """plan — ИИ составляет лист; import — ответ внешней нейросети; render — звуки для отредактированного листа."""
    import audio_ai
    if action not in ('plan', 'import', 'render'):
        raise ValueError('Неизвестное действие')
    animation = _animation(api, sid, part, data)
    duration = _duration(data)
    pref = data.get('engine') if data.get('engine') in CHOICES else 'auto'
    cues = _cues(data.get('cues'), duration)
    items = None
    if action == 'plan':
        level_key(data.get('effectsLevel'))
    elif action == 'import':
        items = parse(data.get('text'))
    else:
        items = data.get('effects')
        if not isinstance(items, list) or len(items) > MAX_EFFECTS * 2:
            raise ValueError('Некорректный лист эффектов')
    with audio_ai.LOCK:
        active = [j for j in audio_ai.JOBS.values() if j['storyId'] == sid and j['part'] == part and j['status'] in ('queued', 'running')]
        if action == 'plan':
            existing = next((j for j in active if j.get('mode') == 'sfx-plan'), None)
            if existing:
                return dict(existing)
        for old in active:
            if old.get('mode') in ('sfx-render', 'sfx-import') or (action != 'render' and old.get('mode') == 'sfx-plan'):
                old['cancel'] = True
        job = {'id': secrets.token_hex(12), 'storyId': sid, 'part': part, 'animationId': animation['id'], 'mode': f'sfx-{action}',
               'status': 'queued', 'message': 'Задача принята', 'createdAt': time.time()}
        if action == 'plan':
            job['model'] = str(data.get('model') or api.get_settings()['animModel'])
        _prune_jobs(audio_ai.JOBS)
        audio_ai.JOBS[job['id']] = job

    def progress(done, total):
        job.update(message=f'Создаём звуки: {done} из {total}', progress={'done': done, 'total': total})

    def run():
        try:
            if action == 'plan':
                job.update(status='running', message='ИИ составляет лист звуковых эффектов')
                ctx = context(api, sid, part, animation, data, duration, code=True)
                prompt = instructions(data.get('effectsLevel'), 'sfxJsonFormat')
                raw = api.call_sonnet([{'role': 'user', 'content': prompt + '\n\nДанные ролика (JSON):\n' + json.dumps(ctx, ensure_ascii=False)}],
                                      model=job['model'], max_tokens=8000, timeout=300)
                try:
                    found = parse(raw)
                except ValueError:
                    raise ValueError('Модель не вернула лист эффектов. Повторите или используйте «Экспорт» для внешней нейросети.') from None
            else:
                job.update(status='running', message='Проверяем лист эффектов')
                found = items
            if job.get('cancel'):
                return job.update(status='cancelled', message='Заменено новой задачей')
            effects, warnings = clean_all(found, duration)
            if not effects:
                raise ValueError('Нет ни одного корректного эффекта' + (': ' + '; '.join(warnings[:3]) if warnings else ''))
            anchor(effects, cues, duration)
            warnings += render_effects(sid, part, effects, pref, progress, lambda: job.get('cancel'))
            if job.get('cancel'):
                return job.update(status='cancelled', message='Заменено новой задачей')
            prune_cache(sid, part, {e['source']['key'] for e in effects if e.get('source')})
            result = {'effects': effects, 'warnings': warnings[:60], 'engines': available(), 'effectsEngine': ENGINE,
                      'sfxEngine': pref, 'stems': {}, 'duration': duration, 'animationId': animation['id'],
                      'credits': credits(effects), 'action': action}
            if action == 'plan':
                result.update(model=job['model'], effectsLevel=data.get('effectsLevel') or 'medium')
            job.update(status='done', message=summary(effects), result=result)
        except Exception as error:
            job.update(status='error', message=str(error)[:2000])

    threading.Thread(target=run, daemon=True).start()
    return dict(job)


# --------------------------------------------------------------------------- #
# Сведение для экспорта видео
# --------------------------------------------------------------------------- #
def is_v2(project):
    if not isinstance(project, dict):
        return False
    if project.get('effectsEngine') == ENGINE:
        return True
    effects = project.get('effects') or []
    return bool(effects) and all(isinstance(e, dict) and not e.get('layers') and e.get('type') is None and
                                 (e.get('prompt') or e.get('source')) for e in effects)


def _pan_filter(pan):
    """Как StereoPannerNode браузера для стерео-источника — предпросмотр и экспорт звучат одинаково."""
    pan = max(-1.0, min(1.0, float(pan or 0)))
    if pan <= 0:
        x = (pan + 1) * math.pi / 2
        return f'pan=stereo|c0=c0+{math.cos(x):.4f}*c1|c1={math.sin(x):.4f}*c1'
    x = pan * math.pi / 2
    return f'pan=stereo|c0={math.cos(x):.4f}*c0|c1=c1+{math.sin(x):.4f}*c0'


def mix(sid, part, effects, duration, out, check=None):
    """Все клипы на таймлайне → один WAV (48 кГц, float) длиной ролика. Возвращает число сведённых эффектов."""
    folder, items = cache_dir(sid, part), []
    for effect in effects:
        source = effect.get('source') or {}
        key = source.get('key')
        if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{16,64}', key) or not _cached(folder, key):
            continue
        meta = _meta(folder, key) or {}
        length = min(float(effect['duration']), duration - float(effect['time']))
        if length >= .05:
            items.append((effect, folder / f'{key}.wav', length, mix_gain(meta, effect['kind']), _num(meta.get('length'), 0.0, 0.0, 3600.0)))
    out = Path(out)
    if not items:
        _ffmpeg(['-f', 'lavfi', '-t', f'{duration:.3f}', '-i', 'anullsrc=r=48000:cl=stereo', '-c:a', 'pcm_f32le', str(out)])
        return 0
    chunks = [items[i:i + 40] for i in range(0, len(items), 40)]
    work = Path(tempfile.mkdtemp(prefix='sfx-mix-', dir=out.parent))
    try:
        parts = []
        for n, chunk in enumerate(chunks):
            if check:
                check()
            args, filters, labels = ['-f', 'lavfi', '-t', f'{duration:.3f}', '-i', 'anullsrc=r=48000:cl=stereo'], [], ['[0:a]']
            for i, (effect, path, length, gain, clip) in enumerate(chunk, 1):
                if effect['kind'] == 'ambience' and clip and clip + .01 < length:
                    args += ['-stream_loop', '-1']
                args += ['-i', str(path)]
                fade_in, fade_out = min(effect.get('fadeIn', 0), length / 2), min(effect.get('fadeOut', 0), length / 2)
                ms = round(float(effect['time']) * 1000)
                chain = ['aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo', f'atrim=0:{length:.3f}', 'asetpts=PTS-STARTPTS']
                if fade_in > 0:
                    chain.append(f'afade=t=in:st=0:d={fade_in:.3f}')
                if fade_out > 0:
                    chain.append(f'afade=t=out:st={length - fade_out:.3f}:d={fade_out:.3f}')
                chain += [f'volume={gain * float(effect.get("volume", .5)):.5f}', _pan_filter(effect.get('pan')), f'adelay={ms}|{ms}']
                filters.append(f'[{i}:a]' + ','.join(chain) + f'[e{i}]')
                labels.append(f'[e{i}]')
            filters.append(''.join(labels) + f'amix=inputs={len(labels)}:duration=first:normalize=0[out]')
            target = out if len(chunks) == 1 else work / f'part{n}.wav'
            _ffmpeg([*args, '-filter_complex', ';'.join(filters), '-map', '[out]', '-t', f'{duration:.3f}', '-c:a', 'pcm_f32le', str(target)], timeout=900)
            parts.append(target)
        if len(parts) > 1:
            args = [a for p in parts for a in ('-i', str(p))]
            graph = ''.join(f'[{i}:a]' for i in range(len(parts))) + f'amix=inputs={len(parts)}:duration=first:normalize=0[out]'
            _ffmpeg([*args, '-filter_complex', graph, '-map', '[out]', '-t', f'{duration:.3f}', '-c:a', 'pcm_f32le', str(out)], timeout=900)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return len(items)


def mix_for_export(sid, part, project, cues, duration, out, check=None):
    """Экспорт: лист из аудиопроекта, привязка к репликам, недостающие клипы создаются заново, затем сведение."""
    effects, _ = clean_all(project.get('effects') or [], duration)
    anchor(effects, _cues(cues, duration), duration)
    pref = project.get('sfxEngine') if project.get('sfxEngine') in CHOICES else 'auto'
    folder = cache_dir(sid, part)
    missing = [e for e in effects if not (e.get('source') and _cached(folder, e['source']['key']))]
    if missing:
        render_effects(sid, part, missing, pref, reuse_any=True)
    return mix(sid, part, effects, duration, out, check)
