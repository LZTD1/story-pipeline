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

from validation import validate_javascript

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
    return motion.review_prompt() + '''
Проверяй только последнюю функцию текущей сцены, не весь диалог.
CUES, HTML, субтитры, STA_RENDER и озвучку предоставляет приложение, их отсутствие НЕ ошибка.
Добавь в JSON criticalIssues: массив строк — подмножество issues, только конкретные
технические дефекты (необъявленные переменные, исключения, нечисловые координаты,
неработающий рендер). Камера, композиция, параллакс, стиль, темп и выразительность —
рекомендации по качеству, не criticalIssues. Не выдавай предположение за доказанный сбой.
Проверь, исправлены ли предыдущие замечания. Не требуй новых вкусовых переделок без причины.
Проверь по коду, что beats плана реально реализованы: основное действие и реакция,
опоры тела, движение среды, читаемый размер героя. Статичные дождевые линии и перемещение
неподвижной куклы вместо ходьбы — конкретные замечания по качеству. Общий zoom не заменяет
движения героя. Не требуй фактур от вектора или blur от пиксель-арта.'''


def parse_scene_review(text):
    review = motion.parse_review(text)
    critical = review.get('criticalIssues', [])
    if not isinstance(critical, list) or not all(isinstance(i, str) and i in review['issues'] for i in critical):
        raise ValueError('Некорректный список критических ошибок код-ревью')
    review['criticalIssues'] = critical
    return review


def plan_prompt(script, brief, duration, max_duration=15, min_count=4, max_count=12):
    minimum = max(min_count, math.ceil(duration / max_duration))
    maximum = max(max_count, minimum + 1)
    return f'''Составь план вертикального ролика 540×960 длительностью {duration} секунд.
{brief}
СЦЕНАРИЙ:\n{script}
Ответ — только JSON, без HTML:
{{"concept":"единая идея", "styleBible":"персонажи, палитра, материалы и постоянные координаты",
"scenes":[{{"title":"название рабочего шага", "start":0,"end":8,
"alternatives":["постановка A","постановка B","постановка C"],
"direction":"выбранная постановка: действие, камера, слои, свет, переход, зона субтитров",
"beats":[{{"time":0,"action":"подготовка"}},{{"time":3,"action":"действие"}},{{"time":6,"action":"реакция"}}],
"continuity":"позы, опоры и позиции предметов на входе и выходе"}}]}}
Разбей ролик на {minimum}–{maximum} последовательных коротких сцен, каждая не длиннее {max_duration} секунд.
Первый start=0, последний end={duration}, никаких пробелов или пересечений.
Генерация будет идти ПО ОДНОЙ сцене отдельными ответами в этом диалоге.
Для каждой сцены дай 3–5 beats с локальным временем внутри её длительности.
Не растягивай неподвижную позу на 12 секунд: событие развивается через жест, контакт,
взгляд и ответную реакцию. Меняй крупность, не оставляй героя маленьким на всех планах.
Согласуй выход предыдущей сцены и вход следующей, избегай резких скачков пропорций.
Сейчас напиши только план, не код. Не переписывай сюжет и не добавляй титры.'''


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
    if not isinstance(scenes, list) or not max(min_count, math.ceil(duration / max_duration)) <= len(scenes) <= max(max_count, math.ceil(duration / max_duration) + 1, min_count):
        raise ValueError('Некорректное число сцен для длительности ролика')
    previous = 0
    for index, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict) or not all(isinstance(scene.get(k), str) and scene[k].strip() for k in ('title', 'direction')):
            raise ValueError('В сцене нет названия или режиссёрского задания')
        a, b = scene.get('start'), scene.get('end')
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (a, b)):
            raise ValueError('Некорректное время сцены')
        if abs(a - previous) > .001 or not a < b <= duration + .001 or b - a > max_duration + .001:
            raise ValueError(f'Сцена {index}: {a:g}–{b:g} с, длительность {b-a:.3f} с; предыдущая граница {previous:g} с, максимум {max_duration} с')
        scene['start'] = previous
        previous = b
    if abs(previous - duration) > .001:
        raise ValueError('План не покрывает всю длительность')
    return plan


def scene_prompt(scene, number, cue_list):
    return f'''Выполни шаг {number}: {json.dumps(scene, ensure_ascii=False)}
Реплики на этом отрезке: {json.dumps(cue_list, ensure_ascii=False)}.
Верни ТОЛЬКО JavaScript-выражение function(g,t,p,env){{...}}, можно в ```javascript.
Это одна самостоятельная сцена, НЕ HTML и НЕ весь ролик. Не генерируй другие сцены.
g — CanvasRenderingContext2D 540×960; t — локальные секунды с начала этой сцены;
p — её нормированный прогресс 0..1; env={{time: глобальные секунды, duration: длина сцены}}.
Вся геометрия и функции объявлены ВНУТРИ этой функции. Backend — Web Canvas 2D;
сложные плоские силуэты можно задать inline SVG path-данными и рисовать в Canvas.
Three.js/WebGL не подключай: bundle отсутствует, внешние скрипты запрещены. Никаких внешних переменных,
window/document, загрузок, таймеров, eval, случайности Math.random, отдельных canvas и звука.
Сохраняй внешность персонажей и палитру предыдущих шагов по style bible.
Каждый вызов полностью рисует фон и сцену. Движение детерминированно, камера мотивирована,
жесты привязаны к телу, глубина и детали соответствуют выбранному стилю.
Генерируй только графику и движение. Субтитры отключены в этом режиме: не рисуй карточки, реплики, буквы, цифры или титры.
Зона y=730..930 зарезервирована под субтитры: не размещай там лица и важные предметы.
Краткий удержанный кадр на границах допустим, остальное — содержательное действие.
Реализуй beats плана, не одну позу на всю сцену. Ходьба: чередование опорных ног,
сгибание коленей, перенос веса и противоход рук, а не скольжение неподвижной куклы.
Жест: плечо → локоть → кисть, предмет остаётся в руке; взгляд и голова реагируют.
Добавляй дыхание, инерцию одежды и мягкую задержку вторичных движений без тряски.
Среда также движется по t: дождь не статичные линии, циклический перезапуск вне кадра.
Камера и параллакс не заменяют действие. Для актёрской реакции используй средний или
крупный план, читаемый на мобильном экране. Сохраняй continuity предыдущих сцен.
Не выдавай заглушку, не сокращай сцену до примитивов. Но работай только над этим шагом.'''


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


def extract_code(text):
    code = re.sub(r'^```(?:javascript|js)?\s*|\s*```$', '', text.strip()).strip().rstrip(';')
    errors = []
    if not re.match(r'^function\s*\(', code):
        errors.append('Ответ должен быть одним выражением function(g,t,p,env){...}')
    probe = strip_comments(code)
    if re.search(r'\b(?:window|document|fetch|XMLHttpRequest|setTimeout|setInterval|requestAnimationFrame|eval|Function|AudioContext)\b|Math\.random|</?script', probe):
        errors.append('В сцене есть запрещённая зависимость или автономный код')
    errors += validate_javascript('<script>const scene = (' + code + ');</script>')
    if not errors:
        try:
            check = subprocess.run(['node', str(Path(__file__).with_name('check_scene_names.js'))],
                                   input=code, text=True, capture_output=True, timeout=10)
            if check.returncode:
                errors.append('Не удалось проверить имена сцены: ' + check.stderr[-500:])
            else:
                for issue in json.loads(check.stdout):
                    errors.append(f"Неопределённое имя в сцене, строка {issue['line']}: {issue['message']}")
        except (OSError, subprocess.TimeoutExpired, ValueError) as error:
            errors.append('Не удалось проверить имена сцены: ' + str(error))
    return code, errors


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


def assemble(plan, codes, cues, duration):
    if len(codes) != len(plan['scenes']):
        raise ValueError('Не все сцены готовы для сборки')
    timings = [{'start': s['start'], 'end': s['end']} for s in plan['scenes']]
    safe_json = lambda value: json.dumps(value, ensure_ascii=False).replace('<', '\\u003c')
    return '''<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;background:#090d14;width:100%;height:100%;overflow:hidden}
canvas{display:block;width:100%;height:100%;object-fit:contain}</style></head>
<body><canvas id="stage" width="540" height="960"></canvas><script>
const DUR = ''' + str(duration) + ''';
const RENDER_BACKEND = 'web-vector-canvas2d';
const SUBTITLES_ENABLED = false;
const CUES = ''' + safe_json(cues) + ''';
const TIMINGS = ''' + safe_json(timings) + ''';
const SCENES = [''' + ',\n'.join('(' + code + ')' for code in codes) + '''];
window.STA_DURATION=DUR; window.STA_CUES=()=>CUES;
const canvas=document.getElementById('stage'), g=canvas.getContext('2d');
window.STA_RENDER=function(time){
 const t=Math.max(0,Math.min(DUR-.000001,Number(time)||0));
 let i=TIMINGS.findIndex(s=>t>=s.start&&t<s.end);if(i<0)i=TIMINGS.length-1;
 const s=TIMINGS[i];g.setTransform(1,0,0,1,0,0);g.globalAlpha=1;g.filter='none';
 g.clearRect(0,0,540,960);g.save();
 try{SCENES[i](g,t-s.start,(t-s.start)/(s.end-s.start),{time:t,duration:s.end-s.start});}
 finally{g.restore();g.setTransform(1,0,0,1,0,0);}
};window.STA_RENDER(0);
 </script></body></html>'''


def assemble_preview(plan, scene_results, cues, duration):
    """Build a playable draft while some scene workers are still running."""
    placeholder = """function(g,t,p,env){
      g.fillStyle='#101827'; g.fillRect(0,0,540,960);
      g.fillStyle='#9aa9bf'; g.font='600 24px sans-serif'; g.textAlign='center';
      g.fillText('Сцена ещё генерируется',270,450);
      g.font='16px sans-serif'; g.fillText('Предпросмотр будет обновлён автоматически',270,485);
    }"""
    codes = [scene_results.get(str(i), {}).get('code', placeholder)
             for i in range(len(plan['scenes']))]
    return assemble(plan, codes, cues, duration)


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
            final = api.latest_final(sid, part)
            if not final:
                raise ValueError('Сначала утвердите сценарий')
            options = motion.normalize_options(job)
            brief = motion.style_brief(options)
            if style.strip():
                brief += '\nОБЩИЙ ВИЗУАЛЬНЫЙ СТИЛЬ ИСТОРИИ:\n' + style.strip()
            if job.get('styleNotes', '').strip():
                brief += ('\nПОЖЕЛАНИЯ АВТОРА К ВИЗУАЛЬНОМУ СТИЛЮ (не готовый стиль):\n'
                          + job['styleNotes'].strip()
                          + '\nУчти их при разработке style bible и во всех сценах. Сам дополни палитру, '
                          'дизайн персонажей и свет; не требуй полного описания от автора. '
                          'Эти пожелания уточняют общий стиль: в указанных деталях используй их, '
                          'остальные детали сохрани. Сценарий и технический контракт неизменны.')
            if extra.strip():
                brief += '\nДОПОЛНЕНИЕ АВТОРА ДЛЯ ВЫБРАННОЙ ЧАСТИ (режиссура, без изменения сценария):\n' + extra.strip()
            brief += animation_references.prompt(job.get('animationReference'))
            speech = job.get('speechSnapshot')
            if speech:
                brief += '\nОЗВУЧКА УЖЕ ГОТОВА. Её тайминг — обязательный источник истины. Не растягивай речь и не меняй текст. Планируй действия и переходы по смыслу реплик в указанные секунды; короткие сцены могут делить одну длинную реплику. Сохрани паузы. Анимация должна следовать речи, а не наоборот.\nАУДИОТАЙМЛАЙН:\n' + json.dumps(speech['cues'], ensure_ascii=False)
            update(input={'script': final['body'], 'brief': brief,
                          'duration': speech['duration'] if speech else float(settings['partDurationSec']), 'model': job.get('generationModel') or settings['animModel'],
                          'sceneLimits': {k: settings.get(k, v) for k, v in [('sceneMaxDurationSec', 15), ('sceneMinCount', 4), ('sceneMaxCount', 12), ('scenePlanAttempts', 2)]}})
        source = job['input']
        limits = source.get('sceneLimits', {})
        plan_args = (limits.get('sceneMaxDurationSec', 15), limits.get('sceneMinCount', 4), limits.get('sceneMaxCount', 12))
        auto_review = job.get('autoSceneReview', False)
        system = motion.system_prompt() + '''
ПОШАГОВЫЙ РЕЖИМ, ПРИОРИТЕТ НАД КОНТРАКТОМ ПОЛНОГО HTML:
Сейчас приложение запрашивает один этап за ответ. Не возвращай полный HTML.
Сначала план JSON; затем только функцию одной сцены по запрошенному контракту.
Приложение само собирает HTML и CUES для озвучки. Субтитры отключены. Не пиши их в функциях сцен.
Звук здесь — отдельная озвучка приложения; музыкальный движок в этих функциях не создаётся.
Нельзя утверждать, что видео просмотрено или звук прослушан.'''
        update(systemPrompt=system, model=source['model'])
        dialogue = list(job.get('dialogue', []))

        local = threading.local()

        def ask(prompt, max_tokens=64000):
            update(prompt=prompt)
            # Передача полного диалога после каждой сцены резко увеличивает
            # входной контекст и время ответа. Для текущего шага достаточно
            # последних сообщений: prompt сцены, код, ревью и исправление.
            context = getattr(local, 'dialogue', dialogue)[-6:]
            response = api.call_sonnet(context + [{'role': 'user', 'content': prompt}],
                system=system + '\n' + getattr(local, 'brief', ''), model=source['model'], max_tokens=max_tokens, timeout=1440)
            turns = [{'role': 'user', 'content': prompt}, {'role': 'assistant', 'content': response}]
            if hasattr(local, 'dialogue'):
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
                    response = ask(prompt, max_tokens=64000)
                    update(planResponse=response)
                    try:
                        plan = parse_plan(response, source['duration'], *plan_args)
                        break
                    except ValueError as error:
                        print(f'[{api.now()}] animation plan rejected job={job_id} attempt={attempt} reason={error}', flush=True)
                        if attempt >= limits.get('scenePlanAttempts', 2):
                            raise
                        prompt = f'Исправь последний JSON плана. Ошибка проверки: {error}. Верни полный исправленный JSON. Каждая сцена не длиннее {plan_args[0]} с; сохрани полную длительность без разрывов.'
            cues = job['speechSnapshot']['cues'] if job.get('speechSnapshot') else make_cues(api.split_cues(source['script']), source['duration'])
            steps = [{'title': 'Режиссёрский план', 'status': 'done'}] + [
                {'title': f"Сцена {i+1}: {s['title']} · {s['start']:g}–{s['end']:g} с", 'status': 'pending'}
                for i, s in enumerate(plan['scenes'])] + [
                {'title': 'Сборка и проверка ролика', 'status': 'pending'},
                {'title': 'Сохранение новой версии', 'status': 'pending'}]
            update(plan=plan, storyboard=json.dumps(plan, ensure_ascii=False, indent=2),
                   cues=cues, steps=steps, sceneCodes=[], sceneReviews=[],
                   progress={'completed': 1, 'total': len(steps)})
        plan, cues = job['plan'], job['cues']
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
        invalid_saved = sorted({i for i, code in enumerate(saved_codes) if extract_code(code)[1]}
                               | {int(k) for k, value in results.items()
                                  if extract_code(value.get('code', ''))[1]})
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
            local.dialogue = [{'role': 'user', 'content': source['brief'] + '\nПлан: ' + json.dumps(plan, ensure_ascii=False)}]
            local.brief = local.dialogue[0]['content']
            scene = plan['scenes'][i]
            update(stage='scene', sceneIndex=i)
            step(i + 1, 'running', f"Генерация сцены {i+1} из {len(plan['scenes'])}: {scene['title']}")
            subset = [c for c in cues if c['start'] < scene['end'] and c['end'] > scene['start']]
            pending = pending_scenes.get(str(i))
            if not pending and str(i) in results:
                pending = {'index': i, 'response': results[str(i)]['code'], 'repairs': 0, 'history': []}
            if pending:
                local.dialogue.append({'role': 'assistant', 'content': pending['response']})
            if not pending or pending.get('index') != i:
                response = ask(scene_prompt(scene, i + 1, subset), max_tokens=64000)
                pending = {'index': i, 'response': response, 'repairs': 0, 'history': []}
                save_pending(i, pending)
            code = re.sub(r'^```(?:javascript|js)?\s*|\s*```$', '', pending['response'].strip()).strip().rstrip(';')
            review = {'summary': 'Автоматическое ревью отключено; весь ролик можно проверить вручную.', 'reviewed': False}
            # Local validation is mandatory even without quality review: one
            # invalid scene makes the assembled video fail to compile.
            while True:
                code, errors = extract_code(pending['response'])
                if not errors and auto_review:
                    errors += motion_audit(code)
                if errors:
                    review = {'summary': 'Локальная проверка', 'issues': errors, 'criticalIssues': errors}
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
                repair = ('Исправь текущую функцию сцены по всем замечаниям ниже. Сохрани план и стиль. '
                          'Верни только одну полную исправленную JavaScript-функцию, без повторной реализации сцены. '
                          'Каждое имя (например rHandX) объявляй в функции один раз; не дублируй объявления.\n'
                          + json.dumps(review, ensure_ascii=False))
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
            _, scene_errors = extract_code(scene_code)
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
        html = assemble(plan, codes, cues, source['duration'])
        errors = api.validate_animation(html, cues, source['duration'], check_js=True)
        if errors:
            raise ValueError('; '.join(errors))
        update(draftHtml=html)
        step(assembly_index, 'done', 'Общий HTML собран, статические проверки пройдены.')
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
