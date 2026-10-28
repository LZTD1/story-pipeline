"""Model-authored, validated Web Audio scores; no model code execution."""
import json
import secrets
import threading
import math
import audio_render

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


def start(api, sid, part, data):
    aid = int(data.get('animationId') or 0)
    animation = api.store.one('SELECT * FROM animations WHERE id=? AND story_id=? AND part=?', (aid, sid, part))
    if not animation:
        raise ValueError('Сначала откройте сохранённый ролик этой части')
    duration = data.get('duration')
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 1 <= duration <= 3600:
        raise ValueError('Некорректная длительность ролика')
    with LOCK:
        mode = 'music-prompt' if data.get('mode') == 'music-prompt' else 'effects'
        existing = next((j for j in JOBS.values() if j['storyId'] == sid and j['part'] == part and j.get('mode', 'effects') == mode and j['status'] in ('queued', 'running')), None)
        if existing:
            return dict(existing)
        job = {'id': secrets.token_hex(12), 'storyId': sid, 'part': part, 'animationId': aid, 'mode': mode,
               'status': 'queued', 'model': str(data.get('model') or api.get_settings()['animModel']), 'message': 'Задача принята'}
        JOBS[job['id']] = job
    def run():
        try:
            job.update(status='running', message='ИИ анализирует сюжет и звуковое оформление')
            final = api.latest_final(sid, part)
            context = {'duration': duration, 'direction': str(data.get('direction') or '')[:4000],
                       'cues': data.get('cues', []), 'timeMap': data.get('timeMap', []),
                       'script': final['body'] if final else '', 'animationHtml': animation['html']}
            prompt_only = data.get('mode') == 'music-prompt'
            if not prompt_only:
                level = data.get('effectsLevel','medium')
                if level not in ('low','medium','high'):
                    raise ValueError('Неизвестный уровень эффектов')
                prompt = '''Ты саунд-дизайнер. Сам придумай уникальные звуки под конкретные события сюжета.
НЕТ каталога готовых эффектов. Не выбирай hit/whoosh/bell и не повторяй одинаковый звук.
Создай ТОЛЬКО эффекты, без музыки, нот, вокала и исполняемого кода.
Верни JSON {"effects":[{"name":"авторское название звука", "time":4,"duration":1.2,"volume":0.5,"reason":"конкретное действие", "layers":[{"source":"noise","offset":0,"duration":1.2,"frequency":220,"endFrequency":80,"gain":0.3,"pan":-0.3,"attack":0.02,"release":0.8,"lowpass":3000,"modRate":8,"modDepth":0.2,"echo":0.15,"echoDelay":0.12}]}]}.
Слои — низкоуровневые строительные блоки, НЕ готовые эффекты. Создавай собственные сочетания
фактуры, резонансов, шорохов, тела, движения и хвостов. 1–8 слоёв на событие.
source: noise|sine|triangle|sawtooth; offset 0..duration эффекта; duration слоя .01..15 и не выходит за конец эффекта;
frequency/endFrequency 20..16000 Hz (плавный сдвиг), gain 0..1, pan -1..1,
attack .001..5, release .005..15 секунд, lowpass 40..20000 Hz,
modRate 0..100 Hz, modDepth 0..1, echo 0..0.7, echoDelay .02..1 секунд.
Громкость эффекта 0..1, длительность .05..15 секунд, максимум 80 событий.
Все времена относятся к итоговому таймлайну после озвучки;
конец эффекта не позже конца видео. Привязывай эффекты к действиям сценария и
коду анимации, а не случайным моментам. Не мешай диктору, оставляй тишину.
Это анализ сценария и кода, не просмотр видео. Не выдумывай проверку синхронизации.
'''
                prompt += {'low':'Низкий уровень: редкие деликатные акценты, 1–2 слоя, много тишины.', 'medium':'Средний уровень: выразительные ситуационные эффекты, 2–4 слоя, умеренная ширина и детализация.', 'high':'Высокий уровень: широкие, сложные, красивые, кинематографичные звуки. 4–8 осмысленных слоёв, стереопространство, фактура, глубина, богатые резонансы и плавные хвосты. Высокий уровень означает качество и насыщенность, НЕ чрезмерную громкость. Не заглушай речь.'}[level]
                prompt += '''Название name: по-русски, 2–5 слов, максимум 80 символов, без технических объяснений.
Синтез выполняется в браузере Web Audio API из шума и осцилляторов с фильтрами.
Рассчитывай пропорции gain между слоями: отчётливая короткая атака для хлопка/удара,
отдельное тело и затухание. Не заменяй удар протяжным тоном. Сумма gain слоёв <= 1.
Для широкого звука разнеси разные фактуры по pan, не просто дублируй громкость.
Обязательные хлопки и столкновения привязывай к действиям, оставляй паузы.
'''
            if prompt_only:
                prompt = '''Write a concise English Suno music generation prompt based on the story below.
Return ONLY JSON {"musicPrompt":"..."}. Specify instrumental background score: no vocals,
no lyrics, no spoken words. Interesting musical identity and subtle development, but restrained
and supportive under narration, never attention-grabbing. Match the story's setting, emotional arc,
pace and visual atmosphere with specific instrumentation and tempo. Avoid named artists,
overpowering leads, dramatic drops and excessive percussion. Aim for a seamless background
bed for the supplied duration. Do not compose notes, sound effects or executable code.
'''
                context.pop('animationHtml', None)
            raw = api.call_sonnet([{'role': 'user', 'content': prompt + json.dumps(context, ensure_ascii=False)}],
                                  model=job['model'], max_tokens=2000 if prompt_only else 8000, timeout=300)
            if prompt_only:
                text = api.studio.decode(raw).get('musicPrompt')
                if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                    raise ValueError('Модель не вернула промпт для Suno')
                job.update(status='done', message='Промпт для Suno готов', result={'musicPrompt': text.strip()})
                return
            result = validate(api.studio.decode(raw), duration)
            if any(not e.get('layers') for e in result['effects']):
                raise ValueError('Модель должна описать звуковые слои каждого эффекта')
            for effect in result['effects']:
                effect['name'] = str(effect.get('name') or 'Звук события')[:80]
            result.update(variants=[], stems={}, effectsEngine='web-audio-v1')
            result.update(animationId=aid, model=job['model'], duration=duration, effectsLevel=level)
            job.update(status='done', message='Эффекты готовы к синтезу в браузере.', result=result)
        except Exception as error:
            job.update(status='error', message=str(error)[:2000])
    threading.Thread(target=run, daemon=True).start()
    return dict(job)
