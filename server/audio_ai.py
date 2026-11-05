"""Model-authored, validated Web Audio scores; no model code execution."""
import json
import math
import re
import secrets
import threading
import audio_render
import prompts

JOBS = {}
LOCK = threading.RLock()


def validate(score, duration):
    def num(v, lo, hi):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(f'Значение {v!r} вне диапазона {lo}–{hi}')
    variants = score.get('variants', [])
    if variants and len(variants) != 3:
        raise ValueError('Музыкальные варианты больше не генерируются автоматически')
    for v in variants:
        if not isinstance(v.get('name'), str) or not 1 <= len(v.get('notes', [])) <= 1200:
            raise ValueError('Нужны название и 1–1200 нот в каждом варианте')
        v['id'] = secrets.token_hex(8)
        for note in v['notes']:
            num(note.get('time'), 0, duration)
            num(note.get('duration'), .02, min(30, duration-note['time']))
            num(note.get('frequency'), 25, 4000)
            num(note.get('volume'), 0, .15)
            if note.get('wave') not in ('sine', 'triangle', 'square', 'sawtooth'):
                raise ValueError('Неизвестный тембр')
    if not isinstance(score.get('effects', []), list) or len(score.get('effects', [])) > 200:
        raise ValueError('Слишком много эффектов')
    for e in score.get('effects', []):
        if not e.get('layers') and e.get('type') not in ('hit', 'step', 'wind', 'bell', 'whoosh'):
            raise ValueError('Неизвестный эффект')
        num(e.get('time'), 0, duration)
        num(e.get('duration'), .05, min(15, duration-e['time']))
        num(e.get('volume'), 0, 1)
        if not isinstance(e.get('id'), int) or isinstance(e.get('id'), bool) or not 0 <= e['id'] <= 4294967295:
            e['id'] = secrets.randbelow(1000000)
        if 'layers' in e:
            if not isinstance(e['layers'], list) or not 1 <= len(e['layers']) <= 8:
                raise ValueError('Эффект должен содержать 1–8 слоёв')
            for layer in e['layers']:
                if layer.get('source') not in ('noise', 'sine', 'triangle', 'sawtooth'):
                    raise ValueError('Некорректный источник звука')
                for key, default, lo, hi in [('offset',0,0,e['duration']),('duration',e['duration'],.01,15),('frequency',220,20,16000),('endFrequency',220,20,16000),('gain',.2,0,1),('pan',0,-1,1),('attack',.01,.001,5),('release',.2,.005,15),('lowpass',12000,40,20000),('modRate',0,0,100),('modDepth',0,0,1),('echo',0,0,.7),('echoDelay',.12,.02,1)]:
                    num(layer.get(key,default),lo,hi)
                if layer.get('offset',0)+layer.get('duration',e['duration'])>e['duration']+1e-7:
                    raise ValueError('Слой выходит за длительность эффекта')
    return {'variants': variants, 'effects': score.get('effects', []), 'selected': None,
            'musicPrompt': str(score.get('musicPrompt') or '').strip()[:4000]}


# --------------------------------------------------------------------------- #
# Suno: Style of Music / Exclude styles / Title
# --------------------------------------------------------------------------- #
STYLE_LIMIT, EXCLUDE_LIMIT, TITLE_LIMIT = 1000, 300, 80
BASE_EXCLUDE = ('vocals', 'choir', 'spoken word')
_NEGATIVE = re.compile(r'^(?:no|without|avoid|avoiding|not|never|minus|exclude|excluding|free of)\s+(.+)$', re.I)
_ARTIST = re.compile(r'\b(?:in the style of|style of|inspired by|reminiscent of|similar to|sounds? like|à la|a la)\s+\S', re.I)
_NAME = re.compile(r'\b(?:[Ll]ike|[Bb]y)\s+[A-ZА-ЯЁ][\w\'’.-]*')  # «like Hans Zimmer», «by Enya»; «driven by soft piano» остаётся
_VOCAL = re.compile(r'\b(?:vocals?|vocalist|singers?|singing|sung|lyrics?|lyrical|voices?|choir|choral|rap|rapping|spoken|'
                    r'narrat\w*|acapella|a cappella|chant\w*|humming|duet)\b', re.I)
# Длительность («60 seconds», «2 min», «2:30»), но не десятилетия: «80s synthwave», «1960s soul» остаются.
_LENGTH = re.compile(r'\b\d+(?:[.,]\d+)?(?:\s*(?:sec|secs|seconds?|min|mins|minutes?)|\s+s)\b|\b\d{1,2}:\d{2}\b', re.I)


def _tags(value):
    if isinstance(value, list):
        value = ', '.join(str(v) for v in value if isinstance(v, (str, int, float)))
    if not isinstance(value, str):
        return []
    value = re.sub(r'[\[\]{}"«»`*]+', ' ', value.replace('\n', ',').replace(';', ','))
    return [re.sub(r'\s+', ' ', t).strip(' .-–—:') for t in value.split(',') if t.strip(' .-–—:')]


def _join(tags, limit):
    out, seen = [], set()
    for tag in tags:
        low = tag.lower()
        if low in seen or not tag:
            continue
        if len(', '.join(out + [tag])) > limit:
            break
        seen.add(low)
        out.append(tag)
    return ', '.join(out)


def suno_fields(data):
    """Ответ модели → поля Suno: в style только позитивные теги без артистов и вокала, отрицания уходят в exclude."""
    data = data if isinstance(data, dict) else {}
    style, exclude = [], list(BASE_EXCLUDE)
    for tag in _tags(data.get('style') or data.get('musicPrompt') or data.get('prompt')):
        negative = _NEGATIVE.match(tag)
        if negative:
            exclude += [t for t in re.split(r'\s+(?:or|and|nor)\s+|/', negative[1]) if t.strip()]
            continue
        if _ARTIST.search(tag) or _NAME.search(tag) or _LENGTH.search(tag):
            continue
        if _VOCAL.search(tag) and 'instrumental' not in tag.lower():
            continue
        style.append(tag[:120])
    if not any(t.lower() == 'instrumental' for t in style):
        style.append('instrumental')
    for tag in _tags(data.get('exclude') or data.get('excludeStyles') or data.get('negative')):
        negative = _NEGATIVE.match(tag)
        exclude.append((negative[1] if negative else tag)[:60])
    exclude = [t for t in exclude if t.lower() not in ('instrumental', 'music')]
    style_text = _join(style, STYLE_LIMIT)
    if len(style) <= 1:
        raise ValueError('Модель не вернула стиль музыки для Suno')
    title = re.sub(r'\s+', ' ', str(data.get('title') or '')).strip().strip('"«»\'`*.').strip()
    return {'style': style_text, 'exclude': _join(exclude, EXCLUDE_LIMIT), 'title': title[:TITLE_LIMIT].strip() or 'Story Theme'}


PROMPT_LIMIT = 1000


def music_prompt(data):
    """Ответ модели → один промпт музыки для Suno: описание трека одним абзацем, без названия и списков полей."""
    data = data if isinstance(data, dict) else {}
    text = data.get('prompt') or data.get('description') or data.get('musicPrompt') or data.get('style') or ''
    if isinstance(text, list):
        text = ', '.join(str(v) for v in text if isinstance(v, (str, int, float)))
    text = re.sub(r'```\w*|[`*«»]', ' ', str(text))
    text = re.sub(r'\s+', ' ', text).strip().strip('"\'').strip()
    if len(text) < 10:
        raise ValueError('Модель не вернула промпт музыки — повторите')
    if 'instrumental' not in text.lower():
        text = 'Instrumental. ' + text
    if len(text) > PROMPT_LIMIT:
        cut = text[:PROMPT_LIMIT]
        text = cut[:cut.rfind(' ')].rstrip(' ,;') if ' ' in cut else cut
    return text


def _decode(api, raw):
    try:
        return api.studio.decode(raw)
    except ValueError:
        a, b = raw.find('{'), raw.rfind('}')
        if 0 <= a < b:
            try:
                return json.loads(raw[a:b + 1])
            except ValueError:
                pass
    raise ValueError('Модель не вернула JSON для Suno')


def music_context(api, sid, part, animation, data, duration):
    import content_profiles
    import sound_fx
    story = api.story_row(sid)
    try:
        settings = json.loads(story['settings_json'] or '{}') if story else {}
    except (ValueError, TypeError, IndexError, KeyError):
        settings = {}
    final = api.latest_final(sid, part)
    context = {'title': (story['title'] if story else '') or '', 'durationSeconds': round(duration),
               'wishes': str(data.get('direction') or '').strip()[:2000],
               'visualStyle': str(settings.get('visualStyle') or '').strip()[:1500],
               'script': (final['body'] if final else '')[:6000]}
    profile = settings.get('contentProfile') if isinstance(settings.get('contentProfile'), dict) else {}
    if content_profiles.TONES.get(profile.get('tone')):
        context['tone'] = content_profiles.TONES[profile['tone']]
    if content_profiles.CATEGORIES.get(profile.get('category')):
        context['format'] = content_profiles.CATEGORIES[profile['category']]
    try:
        scenes = [s['title'] for s in sound_fx.storyboard(api, sid, animation['id'], animation['html'], []) if s.get('title')]
    except Exception:
        scenes = []
    if scenes:
        context['scenes'] = scenes[:30]
    return context


def start(api, sid, part, data):
    if data.get('mode') != 'music-prompt':
        # Звуковые эффекты v2: лист эффектов + реальные звуки (sound_fx); старый синтез слоями больше не генерируется.
        import sound_fx
        return sound_fx.start(api, sid, part, 'plan', data)
    aid = int(data.get('animationId') or 0)
    animation = api.store.one('SELECT * FROM animations WHERE id=? AND story_id=? AND part=?', (aid, sid, part))
    if not animation:
        raise ValueError('Сначала откройте сохранённый ролик этой части')
    duration = data.get('duration')
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 1 <= duration <= 3600:
        raise ValueError('Некорректная длительность ролика')
    with LOCK:
        existing = next((j for j in JOBS.values() if j['storyId'] == sid and j['part'] == part and j.get('mode') == 'music-prompt'
                         and j['status'] in ('queued', 'running')), None)
        if existing:
            return dict(existing)
        job = {'id': secrets.token_hex(12), 'storyId': sid, 'part': part, 'animationId': aid, 'mode': 'music-prompt',
               'status': 'queued', 'model': str(data.get('model') or api.get_settings()['animModel']), 'message': 'Задача принята'}
        JOBS[job['id']] = job

    def run():
        try:
            job.update(status='running', message='ИИ пишет промпт музыки для Suno')
            context = music_context(api, sid, part, animation, data, duration)
            raw = api.call_sonnet([{'role': 'user', 'content': prompts.text('musicPrompt').strip() + '\n\n'
                                    + json.dumps(context, ensure_ascii=False)}], model=job['model'], max_tokens=1500, timeout=300)
            try:
                answer = _decode(api, raw)
            except ValueError:
                # Модель ответила просто текстом — это и есть промпт музыки.
                answer = {'prompt': str(raw or '')}
            text = music_prompt(answer)
            job.update(status='done', message='Промпт музыки готов', result={'musicPrompt': text, 'suno': {'style': text}})
        except Exception as error:
            job.update(status='error', message=str(error)[:2000])
    threading.Thread(target=run, daemon=True).start()
    return dict(job)
