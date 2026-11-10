"""Делегирование генерации анимации другой нейросети.

Экспорт: Markdown-задание с системными правилами, промптами шагов и форматом ответа.
Импорт: «Пакет анимации» (план JSON + функции сцен) превращается в обычную задачу
генерации: те же шаги в интерфейсе, локальная проверка, сборка и сохранение версии.
"""
import json
import math
import re
import secrets
import threading

import animation_references
import motion
import prompts
import scene_pipeline
import voice_first

META_RE = re.compile(r'<!--\s*story-pipeline-task\s+(\{.*?\})\s*-->', re.S)
HEAD_RE = re.compile(r'^[ \t>]*#{1,6}[ \t]*(PLAN|ПЛАН|SCENE|СЦЕНА)\b[ \t]*(\d+)?[^\n]*$', re.M | re.I)
FENCE_RE = re.compile(r'^[ \t]*(`{3,}|~{3,})[^\n]*\n(.*?)\n[ \t]*\1[ \t]*$', re.S | re.M)
WORKFLOWS = {'voice-first': 'сначала озвучка', 'animation-first': 'сначала анимация'}
MAX_PACKAGE = 5 * 1024 * 1024


def fence(text, lang='text'):
    run = max([len(m) for m in re.findall(r'`+', text)] + [2])
    mark = '`' * (run + 1)
    return f'{mark}{lang}\n{text.strip()}\n{mark}'


def prepare(api, sid, part, data):
    """Опции, режим и входные данные — так же, как при запуске генерации в приложении."""
    if isinstance(part, bool) or not isinstance(part, int) or not 1 <= part <= 1000:
        raise ValueError('Выберите часть')
    row = api.story_row(sid)
    if not row:
        raise ValueError('Проект не найден')
    state = json.loads(row['settings_json'])
    options = motion.resolve_options(data, state)
    options['generationModel'] = str(data.get('model') or api.get_settings()['animModel'])
    options['styleNotes'] = str(data.get('styleNotes') or '').strip()[:8000]
    options['animationReference'] = animation_references.normalize(data.get('animationReference'))
    mode = state.get('workflowMode', 'animation-first')
    if mode == 'voice-first':
        options['speechSnapshot'] = voice_first.snapshot(api, sid, part)
    style = state.get('visualStyle', '') or str(data.get('style') or '')
    source = scene_pipeline.build_input(api, sid, part, style, str(data.get('direction') or ''), options)
    return row, options, mode, source


def meta_line(sid, part, mode, source, options):
    meta = {'v': 2, 'story': sid, 'part': part, 'workflow': mode, 'duration': source['duration'],
            'speech': (options.get('speechSnapshot') or {}).get('fingerprint'),
            'style': options.get('motionStyle'), 'detail': options.get('detailLevel')}
    return '<!-- story-pipeline-task ' + json.dumps(meta, ensure_ascii=False) + ' -->'


def export_task(api, sid, part, data):
    row, options, mode, source = prepare(api, sid, part, data)
    limits = scene_pipeline.plan_limits(source)
    duration = source['duration']
    low, high = scene_pipeline.scene_count_range(duration, *limits)
    cues = scene_pipeline.job_cues(options, source, api)
    meta = meta_line(sid, part, mode, source, options)
    workflow = prompts.text('delegateWorkflowVoicePrompt' if mode == 'voice-first' else 'delegateWorkflowAnimationPrompt')
    system = motion.system_prompt(options)
    sections = [
        meta,
        prompts.render('delegateIntroPrompt', title=row['title'] or f'Проект {sid}', part=part, workflow=workflow,
                       duration=f'{duration:g}', max_duration=f'{limits[0]:g}', min_scenes=low, max_scenes=high,
                       technique=motion.style_name(options['motionStyle']), detail=motion.detail_name(options['detailLevel']).lower()),
        '## Системные правила\nДействуют на всех шагах, как системное сообщение.',
        fence(system),
        '## Реплики\nКлючи, текст и время реплик (секунды). Сцене передаются реплики, пересекающиеся с её интервалом.',
        fence(json.dumps(cues, ensure_ascii=False, indent=1), 'json'),
        '## Шаг 1. Режиссёрский план',
        fence(scene_pipeline.plan_prompt(source['script'], source['brief'], duration, *limits)),
        '## Исправление плана (если проверка не прошла)\nВместо {error} подставь найденную ошибку.',
        fence(prompts.render('scenePlanFixPrompt', max_duration=f'{limits[0]:g}')),
        '## Шаг 2. Генерация одной сцены\nВыполняй для каждой сцены отдельно. Подставь: {number} — номер сцены, '
        '{scene} — JSON этой сцены из плана, {cues} — JSON её реплик. Перед первой сценой держи в контексте весь план.',
        fence(prompts.text('sceneCodePrompt')),
        '## Ревью сцены (перепроверка)\nВыполни после каждой сцены; ответ — JSON с issues.',
        fence(scene_pipeline.scene_review_prompt()),
        '## Доработка сцены\nВместо {review} подставь JSON ревью. Верни полную исправленную функцию.',
        fence(prompts.text('sceneRepairPrompt')),
        prompts.render('delegateFormatPrompt', meta=meta),
    ]
    return '\n\n'.join(sections) + '\n'


def first_block(body):
    match = FENCE_RE.search(body)
    return (match.group(2) if match else body).strip()


def parse_package(text):
    meta = None
    found = META_RE.search(text)
    if found:
        try:
            meta = json.loads(found.group(1))
        except ValueError:
            meta = None
    heads = list(HEAD_RE.finditer(text))
    plan, scenes = None, {}
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        block = first_block(text[head.end():end])
        if head.group(1).upper() in ('PLAN', 'ПЛАН'):
            plan = plan or block
        elif head.group(2):
            scenes.setdefault(int(head.group(2)), block)
    if plan is None:
        blocks = [m for m in FENCE_RE.finditer(text) if m.group(2).lstrip().startswith('{')]
        plan = blocks[0].group(2) if blocks else None
    if not scenes:
        codes = [m.group(2).strip() for m in FENCE_RE.finditer(text) if re.match(r'\s*function\s*\(', m.group(2))]
        scenes = {i: code for i, code in enumerate(codes, 1)}
    if not plan:
        raise ValueError('В пакете нет раздела «## PLAN» с JSON режиссёрского плана')
    return meta, plan, scenes


def fit_imported_plan(plan_text, planned, duration, limits, error):
    """План из пакета не сошёлся с текущей длительностью. Если он корректен для длительности
    на момент экспорта (озвучка с тех пор изменилась), растягиваем его под текущую."""
    if not planned or abs(planned - duration) <= .001:
        raise ValueError(f'План пакета не прошёл проверку: {error}') from error
    try:
        plan = scene_pipeline.parse_plan(plan_text, planned, *limits)
    except ValueError:
        raise ValueError(f'План пакета не прошёл проверку: {error}') from error
    fitted = scene_pipeline.fit_plan(plan, planned, duration)
    try:
        return scene_pipeline.parse_plan(json.dumps(fitted, ensure_ascii=False), duration, *limits)
    except ValueError as fit_error:
        raise ValueError(f'План рассчитан на {scene_pipeline.sec(planned)} с, а текущая озвучка длится '
                         f'{scene_pipeline.sec(duration)} с; подогнать сцены не удалось ({fit_error}). '
                         'Экспортируйте задачу заново') from fit_error


def import_package(api, sid, part, data):
    text = data.get('text')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Пустой файл пакета')
    if len(text.encode('utf-8')) > MAX_PACKAGE:
        raise ValueError('Пакет больше 5 МБ')
    meta, plan_text, scene_texts = parse_package(text)
    row, options, mode, source = prepare(api, sid, part, data)
    warning, planned = '', None
    if meta:
        # Сцены написаны под технику из задания: пиксельная сцена в векторном кадре выглядела бы мелкой.
        try:
            if meta.get('style'):
                options['motionStyle'] = motion.style_id(meta['style'])
            if meta.get('detail'):
                options['detailLevel'] = motion.detail_id(meta['detail'])
        except ValueError:
            pass
        if meta.get('story') not in (None, sid):
            raise ValueError('Пакет создан для другого проекта. Откройте его или экспортируйте задачу заново')
        if meta.get('part') not in (None, part):
            raise ValueError(f"Пакет создан для части {meta['part']}. Выберите её и повторите импорт")
        if meta.get('workflow') in WORKFLOWS and meta['workflow'] != mode:
            raise ValueError(f"Задача экспортирована для порядка «{WORKFLOWS[meta['workflow']]}», а сейчас выбран "
                             f"«{WORKFLOWS[mode]}». Верните порядок этапов или экспортируйте задачу заново")
        speech = (options.get('speechSnapshot') or {}).get('fingerprint')
        if meta.get('speech') and speech and meta['speech'] != speech:
            # Не блокируем импорт: сцены собираются под текущую озвучку, автор только получает предупреждение.
            warning = ('Озвучка изменилась после экспорта задачи. Ролик собран под текущую озвучку; '
                       'если движение не совпадает с репликами, экспортируйте задачу заново')
        duration = meta.get('duration')
        if (isinstance(duration, (int, float)) and not isinstance(duration, bool)
                and math.isfinite(duration) and 1 <= duration <= 3600):
            planned = float(duration)
            if mode == 'animation-first':
                source['duration'] = planned
    limits = scene_pipeline.plan_limits(source)
    try:
        plan = scene_pipeline.parse_plan(plan_text, source['duration'], *limits)
    except ValueError as error:
        plan = fit_imported_plan(plan_text, planned, source['duration'], limits, error)
        warning = ' '.join(filter(None, [warning, (
            f'План рассчитан на {scene_pipeline.sec(planned)} с, а текущая озвучка длится '
            f'{scene_pipeline.sec(source["duration"])} с — границы сцен растянуты под неё.')]))
    plan = scene_pipeline.apply_story_design(api, sid, part, plan)
    cues = scene_pipeline.job_cues(options, source, api)
    steps = [{'title': 'Режиссёрский план · импорт', 'status': 'done', 'message': 'План получен из внешней нейросети.'}]
    results, problems = {}, []
    dialogue = [{'role': 'user', 'content': 'Импорт: режиссёрский план из внешней нейросети'},
                {'role': 'assistant', 'content': plan_text}]
    note = prompts.text('delegateImportReviewNote')
    for i, scene in enumerate(plan['scenes']):
        title = f"Сцена {i+1}: {scene['title']} · {scene['start']:g}–{scene['end']:g} с"
        code_text = scene_texts.get(i + 1)
        if not code_text:
            problems.append(f'сцена {i+1}: нет раздела «## SCENE {i+1}»')
            steps.append({'title': title, 'status': 'error', 'message': 'Нет кода в пакете.'})
            continue
        dialogue += [{'role': 'user', 'content': f'Импорт: сцена {i+1}'}, {'role': 'assistant', 'content': code_text}]
        code, errors = scene_pipeline.extract_code(code_text, scene_pipeline.scene_runtime(plan, i, options))
        if errors:
            problems.append(f'сцена {i+1}: ' + '; '.join(errors[:2]))
            steps.append({'title': title, 'status': 'error', 'message': '; '.join(errors[:3])})
            continue
        results[str(i)] = {'code': code, 'review': {'summary': note, 'issues': [], 'criticalIssues': [], 'reviewed': False}}
        steps.append({'title': title, 'status': 'done', 'message': 'Сцена загружена и проверена.'})
    steps += [{'title': 'Сборка и проверка ролика', 'status': 'pending'},
              {'title': 'Сохранение новой версии', 'status': 'pending'}]
    prefix = []
    while str(len(prefix)) in results:
        prefix.append(results[str(len(prefix))]['code'])
    source['model'] = api.get_settings()['animModel']
    jid = secrets.token_hex(12)
    job = {'id': jid, 'storyId': sid, 'part': part, 'startedAt': api.now(), 'updatedAt': api.now(),
           'pipeline': 'scenes-v1', 'imported': True, 'autoSceneReview': False, **options,
           'input': source, 'plan': plan, 'storyboard': json.dumps(plan, ensure_ascii=False, indent=2),
           'cues': cues, 'steps': steps, 'sceneResults': results, 'sceneCodes': prefix,
           'sceneReviews': [results[str(k)]['review'] for k in range(len(prefix))],
           'dialogue': dialogue, 'planResponse': plan_text, 'importWarning': warning,
           'progress': {'completed': sum(s['status'] == 'done' for s in steps), 'total': len(steps)}}
    if problems:
        job.update(status='error', stage='error', message='Импорт: ' + '; '.join(problems)[:1200]
                   + '. Исправьте пакет и импортируйте снова или нажмите «Продолжить с места ошибки» — '
                   'недостающие сцены сгенерирует модель приложения.')
    else:
        job.update(status='queued', stage='imported', message='Пакет импортирован. Собираем ролик из готовых сцен.')
    with api.ANIMATION_JOB_LOCK:
        active = next((j for j in api.ANIMATION_JOBS.values() if j['storyId'] == sid and j['part'] == part
                       and j['status'] in ('queued', 'running')), None)
        if active:
            raise ValueError('Для этой части уже выполняется генерация. Дождитесь её или отмените')
        api.ANIMATION_JOBS[jid] = job
        api.persist_job(job)
    if not problems:
        threading.Thread(target=api.generate_animation, args=(sid, part, '', '', jid), daemon=True).start()
    return job
