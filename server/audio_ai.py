"""Model-authored, validated Web Audio scores; no model code execution."""
import json
import secrets
import threading
import math

JOBS = {}
LOCK = threading.RLock()


def validate(score, duration):
    def num(v, lo, hi):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(f'Значение {v!r} вне диапазона {lo}–{hi}')
    variants = score.get('variants', [])
    if len(variants) != 3:
        raise ValueError('Нужны ровно три музыкальных варианта')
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
        if e.get('type') not in ('hit', 'step', 'wind', 'bell', 'whoosh'):
            raise ValueError('Неизвестный эффект')
        num(e.get('time'), 0, duration)
        num(e.get('duration'), .05, min(15, duration-e['time']))
        num(e.get('volume'), 0, 1)
        e['id'] = secrets.randbelow(1000000)
    return {'variants': variants, 'effects': score.get('effects', []), 'selected': None}


def start(api, sid, part, data):
    aid = int(data.get('animationId') or 0)
    animation = api.store.one('SELECT * FROM animations WHERE id=? AND story_id=? AND part=?', (aid, sid, part))
    if not animation:
        raise ValueError('Сначала откройте сохранённый ролик этой части')
    duration = data.get('duration')
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 1 <= duration <= 3600:
        raise ValueError('Некорректная длительность ролика')
    with LOCK:
        existing = next((j for j in JOBS.values() if j['storyId'] == sid and j['part'] == part and j['status'] in ('queued', 'running')), None)
        if existing:
            return dict(existing)
        job = {'id': secrets.token_hex(12), 'storyId': sid, 'part': part, 'animationId': aid,
               'status': 'queued', 'model': str(data.get('model') or api.get_settings()['animModel']), 'message': 'Задача принята'}
        JOBS[job['id']] = job
    def run():
        try:
            job.update(status='running', message='ИИ составляет три партитуры и расставляет эффекты по таймлайну')
            final = api.latest_final(sid, part)
            prompt = '''Ты композитор и звукорежиссёр. Создай безопасный JSON-контракт для Web Audio, не JavaScript.
Верни {"variants":[{"name":"название","notes":[{"time":0,"duration":2,"frequency":220,"volume":0.03,"wave":"sine"}]}],
"effects":[{"time":4,"duration":0.3,"type":"hit","volume":0.5,"reason":"событие кадра"}]}.
Ровно 3 различных музыкальных варианта, каждый 1–1200 нот. Построй мотив, гармонию, ритм и развитие, не постоянный гул.
Ноты: frequency 25..4000, volume 0..0.15, duration 0.02..30, wave sine|triangle|square|sawtooth.
Эффекты: hit|step|wind|bell|whoosh, volume 0..1, duration 0.05..15. Не более 200.
Все времена в секундах ИТОГОВОГО таймлайна; конец каждого звука не позже конца видео.
Привяжи эффекты к конкретным действиям по сценарию и коду рендера; не добавляй случайные удары каждые несколько секунд.
Это анализ данных/кода, не просмотр видео. Если момент нельзя определить — не выдумывай точную синхронизацию.
Озвучку не создавай. Музыка не должна заглушать речь. Только JSON без markdown.
'''
            context = {'duration': duration, 'direction': str(data.get('direction') or '')[:4000],
                       'cues': data.get('cues', []), 'timeMap': data.get('timeMap', []),
                       'script': final['body'] if final else '', 'animationHtml': animation['html']}
            raw = api.call_sonnet([{'role': 'user', 'content': prompt + json.dumps(context, ensure_ascii=False)}],
                                  model=job['model'], max_tokens=32000, timeout=1440)
            result = validate(api.studio.decode(raw), duration)
            result.update(animationId=aid, model=job['model'], duration=duration)
            job.update(status='done', message='Три варианта и эффекты готовы. Прослушайте и выберите музыку.', result=result)
        except Exception as error:
            job.update(status='error', message=str(error)[:2000])
    threading.Thread(target=run, daemon=True).start()
    return dict(job)
