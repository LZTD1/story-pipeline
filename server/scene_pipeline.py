"""Small independently generated scenes, assembled locally without a giant final request."""
import json
import math
import re
import threading
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import motion
import animation_references
import engine_runtime
import prompts

from validation import validate_javascript, strip_engine as validation_strip

MAX_REPAIRS = 4


def motion_audit(code):
    """Reject a poster-like Canvas function before model review."""
    errors = []
    if len(re.findall(r'\b(?:path|ellipse|rect|line|fill|stroke|arc|bezierCurveTo)\b', code, re.I)) < 6:
        errors.append('Сцена слишком проста: нужно больше раздельных векторных форм и деталей')
    if len(re.findall(r'\bt\b', code)) < 8:
        errors.append('В коде почти нет временной динамики по t; это похоже на статичную картинку')
    if not re.search(r'Math\.(?:sin|cos)|\b(?:ease|lerp|mix|smoothstep)\b', code):
        errors.append('Нет детерминированной интерполяции или фазового движения')
    if not re.search(r'\b(?:translate|rotate|scale)\s*\(', code):
        errors.append('Нет локальной анимации позы или движения объекта')
    if len(re.findall(r'fillStyle\s*=', code)) < 4:
        errors.append('Недостаточно векторных цветовых слоёв')
    return errors


def scene_review_prompt():
    return motion.review_prompt() + '\n' + prompts.text('sceneReviewExtraPrompt')


def parse_scene_review(text):
    review = motion.parse_review(text)
    critical = review.get('criticalIssues', [])
    if not isinstance(critical, list) or not all(isinstance(i, str) and i in review['issues'] for i in critical):
        raise ValueError('Некорректный список критических ошибок код-ревью')
    review['criticalIssues'] = critical
    return review


def scene_count_range(duration, max_duration=15, min_count=4, max_count=12):
    minimum = max(min_count, math.ceil(duration / max_duration))
    return minimum, max(max_count, minimum + 1)


def plan_prompt(script, brief, duration, max_duration=15, min_count=4, max_count=12):
    minimum, maximum = scene_count_range(duration, max_duration, min_count, max_count)
    return prompts.render('scenePlanPrompt', duration=duration, brief=brief, script=script,
                          min_scenes=minimum, max_scenes=maximum, max_duration=max_duration)


def parse_plan(text, duration, max_duration=15, min_count=4, max_count=12):
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
    for attempt in range(9):
        try:
            plan = json.loads(text)
            break
        except json.JSONDecodeError as e:
            # Repair only adjacent string values on separate lines at the
            # decoder's error position, never quotes inside valid strings.
            before = text[:e.pos]
            gap = before[len(before.rstrip()):]
            if (attempt < 8 and e.msg == "Expecting ',' delimiter"
                    and text[e.pos:e.pos+1] == '"'
                    and before.rstrip().endswith('"') and '\n' in gap):
                text = before.rstrip() + ',' + gap + text[e.pos:]
                continue
            raise ValueError(f'Модель вернула некорректный JSON плана: строка {e.lineno}, столбец {e.colno}') from e
    if not isinstance(plan, dict) or not isinstance(plan.get('concept'), str) or not isinstance(plan.get('styleBible'), str):
        raise ValueError('В плане нет концепции или style bible')
    scenes = plan.get('scenes')
    low = max(min_count, math.ceil(duration / max_duration))
    high = max(max_count, math.ceil(duration / max_duration) + 1, min_count)
    if not isinstance(scenes, list) or not low <= len(scenes) <= high:
        count = len(scenes) if isinstance(scenes, list) else 0
        raise ValueError(f'В плане {count} сцен, а для ролика {sec(duration)} с нужно от {low} до {high}')
    previous = 0
    for index, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict) or not all(isinstance(scene.get(k), str) and scene[k].strip() for k in ('title', 'direction')):
            raise ValueError('В сцене нет названия или режиссёрского задания')
        a, b = scene.get('start'), scene.get('end')
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (a, b)):
            raise ValueError('Некорректное время сцены')
        # Каждое правило — отдельное сообщение с точными числами: по общему тексту
        # нельзя понять, какое условие нарушено (183.694 и 183.6935 выглядят одинаково).
        if abs(a - previous) > .001:
            raise ValueError(f'Сцена {index}: начало {sec(a)} с не совпадает с концом предыдущей сцены {sec(previous)} с')
        if not a < b:
            raise ValueError(f'Сцена {index}: конец {sec(b)} с не позже начала {sec(a)} с')
        if b > duration + .001:
            raise ValueError(f'Сцена {index}: конец {sec(b)} с позже конца ролика {sec(duration)} с')
        if b - a > max_duration + .001:
            raise ValueError(f'Сцена {index}: длительность {sec(b - a)} с больше максимума {sec(max_duration)} с')
        scene['start'] = previous
        previous = b
    if abs(previous - duration) > .001:
        raise ValueError(f'Последняя сцена заканчивается в {sec(previous)} с, а ролик длится {sec(duration)} с')
    # Палитра и персонажи движка: приводим к проверенному виду, лишнее отбрасываем.
    if 'palette' in plan:
        plan['palette'] = engine_runtime.normalize_palette(plan['palette'])
    if 'cast' in plan:
        plan['cast'] = engine_runtime.normalize_cast(plan['cast'])
    return plan


def sec(value):
    """Секунды для сообщений: до 6 знаков после запятой, без хвостовых нулей."""
    return f'{value:.6f}'.rstrip('0').rstrip('.')


def fit_plan(plan, old, new):
    """Пропорционально растянуть таймлайн плана с длительности old на new (озвучка изменилась после экспорта)."""
    factor = new / old
    scenes = plan['scenes']
    for i, scene in enumerate(scenes):
        scene['start'] = scenes[i - 1]['end'] if i else 0
        scene['end'] = new if i == len(scenes) - 1 else round(scene['end'] * factor, 6)
        for beat in scene.get('beats') or []:
            if isinstance(beat, dict) and isinstance(beat.get('time'), (int, float)) and not isinstance(beat['time'], bool):
                beat['time'] = round(beat['time'] * factor, 3)
    return plan


def scene_prompt(scene, number, cue_list):
    return prompts.render('sceneCodePrompt', number=number, scene=json.dumps(scene, ensure_ascii=False),
                          cues=json.dumps(cue_list, ensure_ascii=False))


def strip_comments(code):
    """Remove JavaScript comments without touching string literals.

    Scene comments often mention a shop window or a random-looking value;
    scanning them as code produced false "forbidden dependency" errors.
    """
    out, i, quote = [], 0, None
    while i < len(code):
        char = code[i]
        if quote:
            out.append(char)
            if char == '\\' and i + 1 < len(code):
                out.append(code[i + 1])
                i += 2
                continue
            if char == quote:
                quote = None
            i += 1
            continue
        if char in '\'"`':
            quote = char
            out.append(char)
            i += 1
            continue
        if code.startswith('//', i):
            end = code.find('\n', i)
            i = len(code) if end < 0 else end
            continue
        if code.startswith('/*', i):
            end = code.find('*/', i + 2)
            i = len(code) if end < 0 else end + 2
            continue
        out.append(char)
        i += 1
    return ''.join(out)


def extract_code(text, runtime=None):
    """Код сцены и список ошибок. С runtime ({style, duration, cast, palette}) сцена ещё и
    пробно запускается на движке: исключения, нечисловые координаты и пустой кадр — тоже ошибки."""
    code = re.sub(r'^```(?:javascript|js)?\s*|\s*```$', '', text.strip()).strip().rstrip(';')
    errors = []
    if not re.match(r'^function\s*\(', code):
        errors.append('Ответ должен быть одним выражением function(g,t,p,env){...}')
    probe = strip_comments(code)
    if re.search(r'\b(?:window|document|fetch|XMLHttpRequest|setTimeout|setInterval|requestAnimationFrame|eval|Function|AudioContext)\b|Math\.random|</?script', probe):
        errors.append('В сцене есть запрещённая зависимость или автономный код')
    checked, _warnings = engine_runtime.check_scene(code, None if errors else runtime)
    errors += checked
    return code, errors


def scene_notes(code, runtime):
    """Подсказки пробного прогона (неизвестная поза, персонаж не из cast): не блокируют сцену."""
    return engine_runtime.check_scene(code, runtime)[1] if runtime else []


def scene_runtime(plan, index, options):
    """Условия пробного прогона сцены: тот же стиль, длительность, палитра и персонажи, что в ролике."""
    scene = plan['scenes'][index]
    options = motion.job_options(options)
    return {'style': options['motionStyle'], 'detail': options['detailLevel'], 'duration': max(.1, scene['end'] - scene['start']),
            'cast': plan.get('cast') or [], 'palette': plan.get('palette') or {}}


def make_cues(texts, duration):
    weights = [max(1, len(text.split())) for text in texts]
    total = sum(weights)
    if not total:
        raise ValueError('В сценарии нет текста для озвучки')
    cues, elapsed = [], 0
    for i, (text, weight) in enumerate(zip(texts, weights)):
        end = duration if i == len(texts) - 1 else duration * (sum(weights[:i + 1]) / total)
        cues.append(dict(key=f'c{i + 1}', start=elapsed, end=end, text=text))
        elapsed = end
    return cues


def assemble(plan, codes, cues, duration, options=None):
    """Самодостаточный HTML ролика: данные, движок Story Engine выбранной техники и функции сцен."""
    if len(codes) != len(plan['scenes']):
        raise ValueError('Не все сцены готовы для сборки')
    options = motion.job_options(options)
    style, detail = options['motionStyle'], options['detailLevel']
    timings = [{'start': s['start'], 'end': s['end']} for s in plan['scenes']]
    safe_json = lambda value: json.dumps(value, ensure_ascii=False).replace('<', '\\u003c')
    return '''<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;background:#090d14;width:100%;height:100%;overflow:hidden}
canvas{display:block;width:100%;height:100%;object-fit:contain}</style></head>
<body><canvas id="stage" width="540" height="960"></canvas><script>
const DUR = ''' + str(duration) + ''';
const RENDER_BACKEND = 'story-engine-2/''' + style + '''';
const SUBTITLES_ENABLED = false;
const CUES = ''' + safe_json(cues) + ''';
const TIMINGS = ''' + safe_json(timings) + ''';
const STYLE = ''' + safe_json({'style': style, 'detail': detail, 'palette': plan.get('palette') or {}, 'cast': plan.get('cast') or []}) + ''';
</script><script data-engine="story-engine-2">
''' + engine_runtime.source(style) + '''
</script><script>
const SCENES = [''' + ',\n'.join('(' + code + ')' for code in codes) + '''];
window.STA_DURATION=DUR; window.STA_CUES=()=>CUES;
window.STA_RENDER=SE.start({canvas:document.getElementById('stage'),duration:DUR,timings:TIMINGS,scenes:SCENES,
 style:STYLE.style,detail:STYLE.detail,palette:STYLE.palette,cast:STYLE.cast});
window.STA_RENDER(0);
 </script></body></html>'''


def assemble_preview(plan, scene_results, cues, duration, options=None):
    """Build a playable draft while some scene workers are still running."""
    placeholder = """function(g,t,p,env){
      var k=env.W/540;
      g.fillStyle='#101827'; g.fillRect(0,0,env.W,env.H);
      g.fillStyle='#9aa9bf'; g.font='600 '+Math.round(24*k)+'px sans-serif'; g.textAlign='center';
      g.fillText('Сцена ещё генерируется',env.W/2,450*k);
      g.font=Math.round(16*k)+'px sans-serif'; g.fillText('Предпросмотр обновится автоматически',env.W/2,485*k);
    }"""
    codes = [scene_results.get(str(i), {}).get('code', placeholder)
             for i in range(len(plan['scenes']))]
    return assemble(plan, codes, cues, duration, options)


def _story_settings(api, sid):
    try:
        row = api.story_row(sid)
        settings = json.loads(row['settings_json']) if row else {}
        return settings if isinstance(settings, dict) else {}
    except (KeyError, IndexError, TypeError, ValueError):
        return {}


def story_design(api, sid, part):
    """Палитра выбранного стиля и персонажи, уже показанные в других частях истории."""
    settings = _story_settings(api, sid)
    palette = engine_runtime.normalize_palette((settings.get('visualStyleData') or {}).get('palette'))
    registry = settings.get('animationCast') if isinstance(settings.get('animationCast'), dict) else {}
    locked = {key: item for key, item in registry.items()
              if isinstance(item, dict) and any(p != part for p in item.get('parts', []))}
    return palette, locked


def apply_story_design(api, sid, part, plan):
    """Палитра, выбранная автором, и внешность персонажей из других частей важнее придуманного планом."""
    palette, locked = story_design(api, sid, part)
    merged = engine_runtime.normalize_palette(plan.get('palette'))
    merged.update(palette)
    cast = engine_runtime.normalize_cast(plan.get('cast'))
    for member in cast:
        saved = locked.get(member['id'])
        if saved and isinstance(saved.get('look'), dict):
            member['look'] = saved['look']
    plan['palette'], plan['cast'] = merged, cast
    return plan


def remember_cast(api, sid, part, plan):
    """После сохранения ролика его персонажи становятся общими для истории: следующие части рисуют тех же людей."""
    cast = plan.get('cast') or []
    if not cast:
        return
    with api.store.lock:
        if not api.story_row(sid):
            return
        settings = _story_settings(api, sid)
        registry = settings.get('animationCast') if isinstance(settings.get('animationCast'), dict) else {}
        for member in cast:
            saved = registry.get(member['id']) if isinstance(registry.get(member['id']), dict) else {}
            parts = sorted(set(saved.get('parts', [])) | {part})
            registry[member['id']] = {'name': member.get('name', ''), 'role': member.get('role', ''), 'look': member.get('look', {}), 'parts': parts}
        settings['animationCast'] = dict(list(registry.items())[:40])
        api.store.x('UPDATE stories SET settings_json=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), sid))


def build_input(api, sid, part, style, extra, job):
    """Сценарий, бриф, длительность и лимиты задачи — общие для генерации, экспорта и импорта."""
    settings = api.get_settings()
    final = api.latest_final(sid, part)
    if not final:
        raise ValueError('Сначала утвердите сценарий')
    options = motion.job_options(job)
    blocks = [motion.style_brief(options)]
    if style.strip():
        blocks.append(prompts.render('animationStyleBlock', style=style.strip()))
    palette, locked = story_design(api, sid, part)
    if palette:
        blocks.append(prompts.render('animationPalettePrompt', palette=json.dumps(palette, ensure_ascii=False)))
    if locked:
        cast = [{'id': key, 'name': item.get('name', ''), 'role': item.get('role', ''), 'look': item.get('look', {})} for key, item in locked.items()]
        blocks.append(prompts.render('animationCastPrompt', cast=json.dumps(cast, ensure_ascii=False)))
    if job.get('styleNotes', '').strip():
        blocks.append(prompts.render('animationStyleNotesPrompt', notes=job['styleNotes'].strip()))
    if extra.strip():
        blocks.append(prompts.render('animationPartNotesPrompt', notes=extra.strip()))
    brief = '\n'.join(blocks) + animation_references.prompt(job.get('animationReference'))
    speech = job.get('speechSnapshot')
    if speech:
        brief += '\n' + prompts.render('animationSpeechPrompt', timeline=json.dumps(speech['cues'], ensure_ascii=False))
    # Служебная строка «Титры: …» завершает часть сценария, но в кадр и в озвучку не попадает.
    script = '\n'.join(line for line in final['body'].splitlines() if not line.strip().lower().startswith('титры:')).strip()
    return {'script': script or final['body'], 'brief': brief,
            'duration': speech['duration'] if speech else float(settings['partDurationSec']),
            'model': job.get('generationModel') or settings['animModel'],
            'sceneLimits': {k: settings.get(k, v) for k, v in [('sceneMaxDurationSec', 15), ('sceneMinCount', 4),
                                                              ('sceneMaxCount', 12), ('scenePlanAttempts', 2)]}}


def plan_limits(source):
    limits = source.get('sceneLimits', {})
    return (limits.get('sceneMaxDurationSec', 15), limits.get('sceneMinCount', 4), limits.get('sceneMaxCount', 12))


def job_cues(job, source, api):
    if job.get('speechSnapshot'):
        return job['speechSnapshot']['cues']
    return make_cues(api.split_cues(source['script']), source['duration'])


def run(api, sid, part, style, extra, job_id):
    """Persist completed artifacts and dialogue after every successful API turn."""
    def update(**values):
        with api.ANIMATION_JOB_LOCK:
            job = api.ANIMATION_JOBS[job_id]
            if job['status'] == 'cancelled':
                raise InterruptedError('Задача отменена')
            job.update(values, updatedAt=api.now())
            api.persist_job(job)

    def step(index, state, message):
        with api.ANIMATION_JOB_LOCK:
            steps[index].update(status=state, message=message)
            update(steps=steps, currentStep=index, message=message,
                   progress={'completed': sum(s['status'] == 'done' for s in steps), 'total': len(steps)})
        print(f'[{api.now()}] animation step job={job_id} story={sid} part={part} step={index} state={state}', flush=True)

    try:
        job = api.ANIMATION_JOBS[job_id]
        update(status='running', stage='preparing')
        settings = api.get_settings()
        if not job.get('input'):
            update(input=build_input(api, sid, part, style, extra, job))
        source = job['input']
        limits = source.get('sceneLimits', {})
        plan_args = (limits.get('sceneMaxDurationSec', 15), limits.get('sceneMinCount', 4), limits.get('sceneMaxCount', 12))
        auto_review = job.get('autoSceneReview', False)
        options = motion.job_options(job)
        system = motion.system_prompt(options)
        plan_system = motion.plan_system_prompt(options)
        update(systemPrompt=system, model=source['model'])
        dialogue = list(job.get('dialogue', []))

        local = threading.local()
        plan_turns = []   # запрос плана и ответ: исправление плана должно видеть, что именно исправлять

        def ask(prompt, max_tokens=64000, planning=False):
            update(prompt=prompt)
            # План получает свой системный промпт (без справочника кода). Сцена — контракт движка
            # и общий контекст (бриф + план) в системной части; в диалоге остаются только
            # последние сообщения самой сцены: задание, код, замечания проверки и исправление.
            context = plan_turns[-4:] if planning else getattr(local, 'dialogue', [])[-6:]
            head = plan_system if planning else system + '\n\n' + getattr(local, 'brief', '')
            response = api.call_sonnet(context + [{'role': 'user', 'content': prompt}],
                system=head, model=source['model'], max_tokens=max_tokens, timeout=1440)
            turns = [{'role': 'user', 'content': prompt}, {'role': 'assistant', 'content': response}]
            if planning:
                plan_turns.extend(turns)
            elif hasattr(local, 'dialogue'):
                local.dialogue.extend(turns)
            with api.ANIMATION_JOB_LOCK:
                dialogue.extend(turns)
                update(dialogue=dialogue)
            return response

        steps = job.get('steps') or [{'title': 'Режиссёрский план', 'status': 'pending'}]
        if not job.get('plan'):
            update(stage='planning')
            step(0, 'running', 'Модель составляет список сцен и единый визуальный план.')
            prompt = plan_prompt(source['script'], source['brief'], source['duration'], *plan_args)
            update(planningPrompt=prompt)
            saved_plan = job.get('planResponse')
            if not saved_plan and len(dialogue) >= 2 and dialogue[-2].get('content') == prompt:
                saved_plan = dialogue[-1].get('content')
            if saved_plan:
                try:
                    plan = parse_plan(saved_plan, source['duration'], *plan_args)
                except ValueError:
                    saved_plan = None
            if not saved_plan:
                for attempt in range(1, limits.get('scenePlanAttempts', 2) + 1):
                    print(f'[{api.now()}] animation planning job={job_id} story={sid} part={part} attempt={attempt} duration={source["duration"]:.3f} limits={plan_args}', flush=True)
                    response = ask(prompt, max_tokens=64000, planning=True)
                    update(planResponse=response)
                    try:
                        plan = parse_plan(response, source['duration'], *plan_args)
                        break
                    except ValueError as error:
                        print(f'[{api.now()}] animation plan rejected job={job_id} attempt={attempt} reason={error}', flush=True)
                        if attempt >= limits.get('scenePlanAttempts', 2):
                            raise
                        prompt = prompts.render('scenePlanFixPrompt', error=error, max_duration=plan_args[0])
            plan = apply_story_design(api, sid, part, plan)
            cues = job_cues(job, source, api)
            steps = [{'title': 'Режиссёрский план', 'status': 'done'}] + [
                {'title': f"Сцена {i+1}: {s['title']} · {s['start']:g}–{s['end']:g} с", 'status': 'pending'}
                for i, s in enumerate(plan['scenes'])] + [
                {'title': 'Сборка и проверка ролика', 'status': 'pending'},
                {'title': 'Сохранение новой версии', 'status': 'pending'}]
            update(plan=plan, storyboard=json.dumps(plan, ensure_ascii=False, indent=2),
                   cues=cues, steps=steps, sceneCodes=[], sceneReviews=[],
                   progress={'completed': 1, 'total': len(steps)})
        plan, cues = job['plan'], job['cues']
        plan.setdefault('palette', {})
        plan.setdefault('cast', [])
        codes = list(job.get('sceneCodes', []))
        reviews = list(job.get('sceneReviews', []))
        saved_codes = list(codes)
        for i in range(len(codes)):
            steps[i + 1]['status'] = 'done'
        results = dict(job.get('sceneResults', {}))
        for i, code in enumerate(codes):
            results.setdefault(str(i), {'code': code, 'review': reviews[i] if i < len(reviews) else {}})
        codes, reviews = [], []
        pending_scenes = dict(job.get('pendingScenes', {}))
        if job.get('pendingScene'):
            pending_scenes.setdefault(str(job['pendingScene']['index']), job['pendingScene'])

        # Jobs saved before local validation existed may contain a scene that
        # does not compile. Drop only those scenes here so the same resume
        # regenerates them instead of failing again at assembly time.
        runtime = lambda index: scene_runtime(plan, index, options)
        invalid_saved = sorted({i for i, code in enumerate(saved_codes) if extract_code(code, runtime(i))[1]}
                               | {int(k) for k, value in results.items()
                                  if extract_code(value.get('code', ''), runtime(int(k)))[1]})
        if invalid_saved:
            for i in invalid_saved:
                results.pop(str(i), None)
                if str(i) in pending_scenes:
                    pending_scenes.pop(str(i), None)
            prefix = []
            while str(len(prefix)) in results:
                prefix.append(results[str(len(prefix))]['code'])
            codes = prefix
            reviews = [results[str(k)]['review'] for k in range(len(prefix))]
            update(sceneCodes=codes, sceneReviews=reviews, sceneResults=results,
                   pendingScenes=pending_scenes)

        def save_pending(i, pending):
            with api.ANIMATION_JOB_LOCK:
                pending_scenes[str(i)] = pending
                update(pendingScenes=pending_scenes, pendingScene=pending)

        stop = threading.Event()

        def generate_scene(i):
            if stop.is_set():
                return
            if str(i) in results and (not auto_review or results[str(i)].get('review', {}).get('reviewed') is True):
                step(i + 1, 'done', f'Сцена {i+1} уже сохранена.')
                return
            # Each worker gets the same art direction and plan, but only its
            # own code/review history. Other workers cannot mix their replies.
            local.dialogue = []
            local.brief = ('КОНТЕКСТ РОЛИКА\n' + source['brief'] + '\nРЕЖИССЁРСКИЙ ПЛАН (cast, palette и все сцены):\n'
                           + json.dumps(plan, ensure_ascii=False))
            scene = plan['scenes'][i]
            update(stage='scene', sceneIndex=i)
            step(i + 1, 'running', f"Генерация сцены {i+1} из {len(plan['scenes'])}: {scene['title']}")
            subset = [c for c in cues if c['start'] < scene['end'] and c['end'] > scene['start']]
            pending = pending_scenes.get(str(i))
            if not pending and str(i) in results:
                pending = {'index': i, 'response': results[str(i)]['code'], 'repairs': 0, 'history': []}
            if pending:
                local.dialogue += [{'role': 'user', 'content': scene_prompt(scene, i + 1, subset)},
                                   {'role': 'assistant', 'content': pending['response']}]
            if not pending or pending.get('index') != i:
                response = ask(scene_prompt(scene, i + 1, subset), max_tokens=64000)
                pending = {'index': i, 'response': response, 'repairs': 0, 'history': []}
                save_pending(i, pending)
            code = re.sub(r'^```(?:javascript|js)?\s*|\s*```$', '', pending['response'].strip()).strip().rstrip(';')
            review = {'summary': 'Автоматическое ревью отключено; весь ролик можно проверить вручную.', 'reviewed': False}
            # Local validation is mandatory even without quality review: one
            # invalid scene makes the assembled video fail to compile.
            while True:
                code, errors = extract_code(pending['response'], runtime(i))
                if not errors and auto_review:
                    errors += motion_audit(code)
                if errors:
                    # Подсказки прогона (неизвестная поза, персонаж не из cast) помогают исправить причину.
                    hints = [] if any('не компилируется' in e or 'Неопределённое имя' in e for e in errors) else scene_notes(code, runtime(i))
                    review = {'summary': 'Локальная проверка', 'issues': errors + hints, 'criticalIssues': errors}
                elif auto_review:
                    step(i + 1, 'running', f'Ревью сцены {i+1} · цикл {pending["repairs"]+1}')
                    review = parse_scene_review(ask(scene_review_prompt(), max_tokens=4000))
                else:
                    review = {'summary': 'Локальная проверка пройдена; автоматическое ревью отключено.',
                              'issues': [], 'criticalIssues': [], 'reviewed': False}
                    break
                review['reviewed'] = True
                pending['history'].append(review)
                save_pending(i, pending)
                if not review['issues']:
                    break
                if pending['repairs'] >= MAX_REPAIRS:
                    raise ValueError(f'Сцена {i+1}: после {MAX_REPAIRS} доработок остались замечания: ' + '; '.join(review['issues']))
                step(i + 1, 'running', f'Автодоработка сцены {i+1} · {pending["repairs"]+1}/{MAX_REPAIRS}')
                repair = prompts.render('sceneRepairPrompt', review=json.dumps(review, ensure_ascii=False))
                response = ask(repair, max_tokens=64000)
                pending.update(response=response, repairs=pending['repairs'] + 1)
                save_pending(i, pending)
            with api.ANIMATION_JOB_LOCK:
                results[str(i)] = {'code': code, 'review': review}
                pending_scenes.pop(str(i), None)
                # Keep the legacy contiguous prefix for older saved jobs.
                while (str(len(codes)) in results
                       and (not auto_review or results[str(len(codes))].get('review', {}).get('reviewed') is True)):
                    result = results[str(len(codes))]
                    codes.append(result['code'])
                    reviews.append(result['review'])
                update(sceneCodes=codes, sceneReviews=reviews, sceneResults=results,
                       pendingScenes=pending_scenes, review=review, pendingScene=None)
            step(i + 1, 'done', (f'Сцена {i+1} прошла ревью и сохранена. Доработок: {pending["repairs"]}.'
                                if auto_review else f'Сцена {i+1} сохранена без автоматического ревью.'))
        failures = []
        workers = max(1, min(3, int(settings.get('sceneConcurrency', 3))))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            def worker(i):
                try:
                    return generate_scene(i)
                except Exception:
                    stop.set()
                    raise
            futures = {pool.submit(worker, i): i for i in range(len(plan['scenes']))
                       if str(i) not in results}
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as error:
                    failures.append(error)
                    if not isinstance(error, InterruptedError):
                        step(futures[future] + 1, 'error', str(error))
        if failures:
            raise failures[0]
        codes = [results[str(i)]['code'] for i in range(len(plan['scenes']))]
        reviews = [results[str(i)]['review'] for i in range(len(plan['scenes']))]
        update(sceneCodes=codes, sceneReviews=reviews)
        assembly_index = len(steps) - 2
        update(stage='assembling')
        step(assembly_index, 'running', 'Локальная сборка сцен и таймлайна без субтитров. Без большого запроса к модели.')
        bad_scenes = []
        for i, scene_code in enumerate(codes):
            _, scene_errors = extract_code(scene_code, runtime(i))
            if scene_errors:
                bad_scenes.append((i, scene_errors))
        if bad_scenes:
            # Do not lose the whole generation because one saved scene is
            # broken: drop only the invalid scenes so "Продолжить" rebuilds
            # them without touching the rest.
            with api.ANIMATION_JOB_LOCK:
                for i, _ in bad_scenes:
                    results.pop(str(i), None)
                    pending_scenes.pop(str(i), None)
                prefix = []
                while str(len(prefix)) in results:
                    prefix.append(results[str(len(prefix))]['code'])
                update(sceneCodes=prefix, sceneResults=results, pendingScenes=pending_scenes,
                       sceneReviews=[results[str(k)]['review'] for k in range(len(prefix))])
            i, scene_errors = bad_scenes[0]
            raise ValueError(f'Сцена {i+1} содержит ошибку: ' + '; '.join(scene_errors[:3])
                             + '. Нажмите «Продолжить», чтобы пересоздать только повреждённые сцены.')
        html = assemble(plan, codes, cues, source['duration'], options)
        errors = api.validate_animation(html, cues, source['duration'], check_js=True)
        if errors:
            raise ValueError('; '.join(errors))
        update(draftHtml=html)
        step(assembly_index, 'done', 'Ролик собран и проверен.')
        update(stage='saving')
        step(assembly_index + 1, 'running', 'Сохраняем новую черновую версию.')
        with api.ANIMATION_JOB_LOCK, api.store.lock:
            if job['status'] == 'cancelled':
                raise InterruptedError('Задача отменена')
            if not api.story_row(sid):
                raise ValueError('История удалена')
            version = api.store.one('SELECT COALESCE(MAX(version),0)+1 AS v FROM animations WHERE story_id=? AND part=?', (sid, part))['v']
            cur = api.store.x('INSERT INTO animations(story_id,part,version,html,brief,is_final,created_at) VALUES (?,?,?,?,?,0,?)',
                              (sid, part, version, html, source['brief'], api.now()))
            if job.get('speechSnapshot'):
                import voice_first
                voice_first.attach(api, sid, cur.lastrowid, job['speechSnapshot'])
            api.store.x("UPDATE stories SET updated_at=?, status='rendered' WHERE id=?", (api.now(), sid))
            remember_cast(api, sid, part, plan)
            update(result={'id': cur.lastrowid, 'part': part, 'version': version, 'cues': cues, 'htmlBytes': len(html.encode())})
            step(assembly_index + 1, 'done', 'Новая версия сохранена. Проверьте движение и озвучку в плеере.')
            update(status='done', stage='done')
    except InterruptedError:
        pass
    except Exception as error:
        job = api.ANIMATION_JOBS[job_id]
        try:
            current = job.get('currentStep', 0)
            if job.get('steps') and current < len(job['steps']) and job['steps'][current]['status'] != 'done':
                job['steps'][current]['status'] = 'error'
            update(status='error', failedStage=job.get('stage'), stage='error',
                   message=str(error)[:1500] + ' Готовые шаги сохранены; можно продолжить с места ошибки.')
        except InterruptedError:
            pass
