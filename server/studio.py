"""Versioned assets and declarative motion. Model output is data, never code."""
import copy
import json
import math
import re
import secrets
import threading
from pathlib import Path
import scene_pipeline
import animation_references

LOCK = threading.RLock()
ACTIVE = set()
BONES = ['torso', 'head', 'upperArmL', 'lowerArmL', 'upperArmR', 'lowerArmR',
         'thighL', 'shinL', 'thighR', 'shinR']


def decode(text):
    return json.loads(re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip()))


def number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'Число должно быть в диапазоне {low}–{high}')
    return value


def validate_asset(kind, spec):
    if not isinstance(spec, dict):
        raise ValueError('Элемент должен быть объектом')
    shapes = spec.get('shapes')
    if not isinstance(shapes, list) or not 1 <= len(shapes) <= 250:
        raise ValueError('Нужно 1–250 векторных деталей')
    for s in shapes:
        if s.get('type') not in ('path', 'ellipse', 'rect'):
            raise ValueError('Поддерживаются path, ellipse, rect')
        if kind == 'character' and s.get('bone') not in BONES:
            raise ValueError('Деталь не привязана к стандартной кости')
        for key in ('fill', 'stroke'):
            if key in s and not re.fullmatch(r'#[0-9a-fA-F]{6}|none', s[key]):
                raise ValueError('Цвет должен быть #RRGGBB или none')
        if s['type'] == 'path':
            if not isinstance(s.get('d'), str) or len(s['d']) > 12000 or not re.fullmatch(r'[MmLlHhVvCcSsQqTtAaZz0-9eE.,+\s-]+', s['d']):
                raise ValueError('Некорректный SVG path')
        else:
            for k in (('x', 'y', 'rx', 'ry') if s['type'] == 'ellipse' else ('x', 'y', 'w', 'h')):
                number(s.get(k), -2000 if k in ('x', 'y') else 0, 2000)
        number(s.get('opacity', 1), 0, 1)
        number(s.get('strokeWidth', 1), 0, 20)
    if kind == 'character':
        if set(BONES) - {s.get('bone') for s in shapes}:
            raise ValueError('Нарисуйте все части тела: туловище, голову, обе руки и ноги')
    for a in spec.get('anchors', []):
        if not isinstance(a.get('name'), str):
            raise ValueError('Нужны имена опорных точек')
        # Only locations use screen coordinates. Props and rigs are local to
        # their origin, so a handle above the base has a negative Y.
        for axis, high in (('x', 540), ('y', 960)):
            low, high = (0, high) if kind == 'location' else (-2000, 2000)
            try:
                number(a.get(axis), low, high)
            except ValueError as error:
                raise ValueError(f'Опорная точка «{a["name"]}», {axis}={a.get(axis)!r}: {error}') from error
    return spec


ASSET_FORMAT = '''Верни только JSON {"shapes":[...],"anchors":[{"name":"ground","x":270,"y":820}]}.
Каждая форма: {"type":"path","d":"M...Z","fill":"#RRGGBB","stroke":"#RRGGBB","strokeWidth":1,"opacity":1,"bone":"torso"}
или {"type":"ellipse","x":0,"y":0,"rx":20,"ry":30,"fill":"#RRGGBB","bone":"head"}
или {"type":"rect","x":0,"y":0,"w":20,"h":30,"fill":"#RRGGBB","bone":"torso"}.
Никакого SVG/HTML/JavaScript, текста, субтитров, внешних ресурсов. Цвета только #RRGGBB или none.
Создай художественные многослойные формы, лицо, волосы, одежду и детали, а не схематичные палки.
Для character: обязательные кости torso,head,upperArmL,lowerArmL,upperArmR,lowerArmR,thighL,shinL,thighR,shinR.
Координаты деталей ЛОКАЛЬНЫ кости. Риг приложения фиксирован: torso начало (0,0), таз (0,110), шея (0,-12), head (0,-12);
плечи (-38,15)/(38,15), верхняя рука идёт вниз на 65, предплечье вниз на 60;
бёдра начинаются (-20,110)/(20,110), длина бедра 85, голени 80, стопы около y=80 в shin.
Голова около (0,-38), радиус ~35; туловище от y=0 до 110. Оси Y вниз.
Рисуй кисти в конце lowerArm и стопы в конце shin. Не рисуй вторую голову/конечности на torso.
Для location: координаты 540×960, задние слои первыми, без персонажей, с точками ground,seat,door по необходимости.
Для prop: локальные координаты вокруг (0,0), ширина примерно 100, низ y=0; добавь точку захвата если нужна.
Точки anchors предметов и персонажей также локальные: отрицательные x/y разрешены (например handle x=0,y=-100).
'''


def load(api, sid, part):
    row = api.store.one('SELECT payload FROM studio_projects WHERE story_id=? AND part=?', (sid, part))
    return json.loads(row['payload']) if row else {'plan': None, 'assets': [], 'motion': None, 'subtitles': {'enabled': False}}


def save(api, sid, part, project):
    api.store.x('INSERT OR REPLACE INTO studio_projects VALUES (?,?,?)', (sid, part, json.dumps(project, ensure_ascii=False)))


def selected(asset):
    return next((v for v in asset['versions'] if v['id'] == asset.get('approved')), None)


def validate_plan(plan, duration):
    assets, scenes = plan.get('assets', []), plan.get('scenes', [])
    if not 1 <= len(assets) <= 30 or not 1 <= len(scenes) <= 20:
        raise ValueError('В плане нужны 1–30 элементов и 1–20 сцен')
    ids = [a.get('id') for a in assets]
    if len(set(ids)) != len(ids) or any(not isinstance(i, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,60}', i) for i in ids):
        raise ValueError('Нужны уникальные id элементов')
    for a in assets:
        if a.get('kind') not in ('character', 'location', 'prop') or not isinstance(a.get('description'), str) or not isinstance(a.get('name'), str):
            raise ValueError('Некорректное описание элемента')
    end = 0
    for scene in scenes:
        number(scene.get('start'), 0, duration)
        number(scene.get('end'), 0, duration)
        if abs(scene['start'] - end) > .01 or scene['end'] <= end or any(i not in ids for i in scene.get('assets', [])):
            raise ValueError('Сцены должны идти подряд и ссылаться на известные элементы')
        if not any(a['id'] in scene.get('assets', []) and a['kind'] == 'location' for a in assets):
            raise ValueError('В каждой сцене нужна локация')
        end = scene['end']
    if abs(end - duration) > .01:
        raise ValueError('План должен покрывать всю длительность')
    return plan


def validate_motion(motion, plan, assets):
    scenes = motion.get('scenes', [])
    if len(scenes) != len(plan['scenes']):
        raise ValueError('Нужен таймлайн каждой сцены')
    by_id = {a['id']: a for a in assets}
    for scene, planned in zip(scenes, plan['scenes']):
        duration = planned['end'] - planned['start']
        if scene.get('location') not in planned['assets'] or by_id[scene['location']]['kind'] != 'location':
            raise ValueError('Нужна локация сцены из плана')
        if len({a.get('asset') for a in scene.get('actors', [])}) != len(scene.get('actors', [])):
            raise ValueError('Элемент может быть размещён только один раз в сцене')
        for actor in scene.get('actors', []):
            aid = actor.get('asset')
            if aid not in planned['assets'] or by_id[aid]['kind'] == 'location':
                allowed = ', '.join(i for i in planned['assets'] if by_id[i]['kind'] != 'location') or 'нет'
                raise ValueError(f'В actors указан недопустимый элемент {aid!r}. '
                                 f'Разрешённые персонажи и предметы этой сцены: {allowed}. '
                                 'Локации нельзя помещать в actors: выбери одну из них в поле location. '
                                 'Не добавляй отсутствующие в списке предметы; упрости действие при необходимости.')
            for k in ('x', 'y'):
                try:
                    number(actor.get(k), -2000, 2000)
                except ValueError as error:
                    raise ValueError(f'Элемент {aid}, координата {k}={actor.get(k)!r}: {error}') from error
            number(actor.get('scale', 1), .1, 3)
            keys = actor.get('keys', [])
            if not 1 <= len(keys) <= 150:
                raise ValueError('Нужны 1–150 ключей движения')
            last = -1
            for key in keys:
                number(key.get('t'), 0, duration)
                if key['t'] <= last:
                    raise ValueError('Ключи должны идти по времени')
                last = key['t']
                for name, angle in key.get('pose', {}).items():
                    if name not in BONES:
                        raise ValueError('Неизвестная кость')
                    number(angle, -100, 100)
                number(key.get('dx', 0), -540, 540)
                number(key.get('dy', 0), -960, 960)
            anchor = actor.get('anchor')
            loc = selected(by_id[scene['location']])['spec']
            if anchor and not actor.get('parent') and anchor not in {a['name'] for a in loc.get('anchors', [])}:
                available = ', '.join(a['name'] for a in loc.get('anchors', [])) or 'нет'
                raise ValueError(f'Элемент {aid}: у локации {scene["location"]} нет опоры «{anchor}». Доступные опоры: {available}. Используй существующую опору или убери anchor и задай x,y.')
            parent = actor.get('parent')
            if parent:
                if by_id[aid]['kind'] != 'prop' or parent.get('bone') not in BONES or not any(a.get('asset') == parent.get('asset') and by_id[a['asset']]['kind'] == 'character' for a in scene.get('actors', [])):
                    raise ValueError('Предмет можно прикрепить к кости персонажа этой сцены')
    return motion


def task(api, sid, part, action, data, tid):
    def state(**values):
        row = api.store.one('SELECT payload FROM studio_tasks WHERE id=?', (tid,))
        payload = json.loads(row['payload'])
        payload.update(values, updatedAt=api.now())
        api.store.x('UPDATE studio_tasks SET payload=? WHERE id=?', (json.dumps(payload, ensure_ascii=False), tid))
    try:
        state(status='running', phase='Подготовка запроса')
        project = load(api, sid, part)
        model = data.get('model') or api.get_settings()['animModel']
        def ask(prompt):
            raw = api.call_sonnet([{'role': 'user', 'content': prompt}], model=model, max_tokens=64000, timeout=1440)
            try:
                return decode(raw)
            except json.JSONDecodeError as error:
                state(phase='ИИ исправляет формат ответа', formatRetry=True)
                repaired = api.call_sonnet([{'role': 'user', 'content':
                    'Исправь синтаксис JSON ниже. Не меняй содержание и не сокращай данные. '
                    'Верни только полный корректный JSON, без markdown. Ошибка: '
                    + str(error) + '\n' + raw}], model=model, max_tokens=64000, timeout=1440)
                try:
                    return decode(repaired)
                except json.JSONDecodeError as invalid:
                    raise ValueError('ИИ дважды вернул некорректный формат данных. Ваши элементы сохранены. Повторите операцию или выберите другую модель.') from invalid
        if action == 'plan':
            data = dict(data, style=json.loads(api.story_row(sid)['settings_json']).get('visualStyle') or data.get('style', ''))
            final = api.latest_final(sid, part)
            if not final:
                raise ValueError('Сначала утвердите сценарий выбранной части')
            duration = float(api.get_settings()['partDurationSec'])
            prompt = ('Составь производственный план 2D-ролика. Только JSON: '
                      '{"assets":[{"id":"hero","kind":"character|location|prop","name":"...","description":"..."}],'
                      '"scenes":[{"title":"...","start":0,"end":10,"assets":["hero","room"],"direction":"..."}]}. '
                      'В каждой сцене обязательна location. Создай только необходимые элементы, один герой между сценами. '
                      'Стандартный 2D риг, ракурс фронтальный/три четверти, без произвольных 3D поворотов. '
                      f'Сцены подряд от 0 до {duration}. Стиль: {data.get("style", "")}\nСценарий:\n{final["body"]}')
            prompt += animation_references.prompt(data.get('animationReference'))
            plan = validate_plan(ask(prompt), duration)
            with LOCK:
                project['plan'] = plan
                project['script'] = final['body']
                project['duration'] = duration
                project['style'] = data.get('style', '')
                project['animationReference'] = data.get('animationReference') or ''
                project['assets'] = [dict(a, versions=[], approved=None) for a in plan['assets']]
                project['motion'] = None
                save(api, sid, part, project)
        elif action in ('asset', 'repair', 'review'):
            asset = next(a for a in project['assets'] if a['id'] == data.get('asset'))
            version = next((v for v in asset['versions'] if v['id'] == data.get('version')), asset['versions'][-1] if asset['versions'] else None)
            if action == 'review':
                if not version:
                    raise ValueError('Сначала создайте элемент')
                review = ask('Проверь данные векторного элемента и риг. Не утверждай что просмотрел изображение. '
                             'Верни JSON {"summary":"...","issues":["..."]}.\n' + json.dumps(version['spec'], ensure_ascii=False))
                if not isinstance(review.get('summary'), str) or not isinstance(review.get('issues'), list):
                    raise ValueError('Некорректное ревью')
                with LOCK:
                    version['review'] = review
                    save(api, sid, part, project)
            else:
                prompt = ASSET_FORMAT + f'\nТип: {asset["kind"]}\nОписание: {asset["description"]}\nСтиль: {project.get("style", "")}'
                if project.get('animationReference'):
                    prompt += '\nВизуальный ориентир «Голос из поезда»: слоистый кинематографичный вектор, выразительные лица, аккуратные силуэты, атмосферный свет. Не копируй сюжет.'
                if action == 'repair':
                    if not version:
                        raise ValueError('Сначала создайте элемент')
                    prompt += '\nИсправь только дефекты или пожелания, сохрани внешность и остальные детали. Если пожелания пусты — найди технические дефекты сам.\n' + str(data.get('comment') or '') + '\nТекущая версия:\n' + json.dumps(version['spec'], ensure_ascii=False)
                spec = validate_asset(asset['kind'], ask(prompt))
                with LOCK:
                    asset['versions'].append({'id': secrets.token_hex(8), 'spec': spec, 'model': model, 'comment': data.get('comment', ''), 'createdAt': api.now()})
                    save(api, sid, part, project)
        elif action == 'motion':
            if not project['plan'] or any(not selected(a) for a in project['assets']):
                raise ValueError('Создайте и утвердите все элементы')
            manifest = [{'id': a['id'], 'kind': a['kind'], 'description': a['description'], 'anchors': selected(a)['spec'].get('anchors', [])} for a in project['assets']]
            prompt = '''Создай только таймлайн действий для ГОТОВЫХ элементов. Не рисуй графику, не пиши код и субтитры.
JSON {"scenes":[{"location":"id","actors":[{"asset":"id","x":270,"y":800,"scale":1,"anchor":"ground","keys":[{"t":0,"dx":0,"dy":0,"pose":{"head":0,"upperArmL":0}}]}]}]}.
Одна сцена на каждую сцену плана в том же порядке. Ключи t локальные, возрастающие, в пределах сцены.
Персонаж привязан стопами к y или anchor локации; при anchor x,y берутся из него. Движение dx,dy относительно опоры.
Углы костей в градусах -100..100. Кости: ''' + ','.join(BONES) + '''.
Поза 0 — стоя, руки вниз. Для сидения согни бёдра и колени. Содержательные жесты и реакции, без скольжения.
Предмет можно привязать к персонажу: "parent":{"asset":"hero","bone":"lowerArmR"}, x,y тогда локальные смещения от конца кости.
Поле anchor — ТОЛЬКО имя опоры выбранной локации, не точка захвата предмета. Для предмета с parent не указывай anchor: привязку задаёт parent.bone.
Если предмет не в руке и нет подходящей опоры локации — не указывай anchor, задай x,y. Для входа из-за кадра разрешены координаты от -2000 до 2000.
Не выдумывай элементы. Если постановка сложна — упрости действие, но сохрани смысл.
'''
            # Short independent responses are less likely to contain malformed
            # JSON than a single timeline covering the whole film.
            signature = json.dumps({'plan': project['plan'], 'assets': {a['id']: a['approved'] for a in project['assets']},
                                    'model': model, 'comment': data.get('comment', '')}, sort_keys=True, ensure_ascii=False)
            draft = project.get('motionDraft', {})
            scenes = copy.deepcopy(draft.get('scenes', [])) if draft.get('signature') == signature else []
            total = len(project['plan']['scenes'])
            for index, planned in enumerate(project['plan']['scenes']):
                if index < len(scenes):
                    continue
                state(phase=f'Создаём движение сцены {index + 1} из {total}', completedScenes=index, totalScenes=total)
                scene_plan = dict(project['plan'], scenes=[planned])
                scene_prompt = prompt
                scene_manifest = [a for a in manifest if a['id'] in planned['assets']]
                scene_prompt += ('\nСейчас создай ТОЛЬКО одну сцену. Не более 12 ключей на персонажа. '
                                 'В actors разрешены ТОЛЬКО перечисленные ниже элементы kind=character или prop. '
                                 'Элементы kind=location разрешены ТОЛЬКО в поле location; выбери одну локацию. '
                                 'Описание действия не расширяет список доступных элементов. '
                                 'Не рисуй цифры и титры: это отдельные субтитры.\n'
                                 + json.dumps({'plan': scene_plan, 'elements': scene_manifest, 'instruction': data.get('comment', '')}, ensure_ascii=False))
                candidate = ask(scene_prompt)
                try:
                    result = validate_motion(candidate, scene_plan, project['assets'])
                except (ValueError, KeyError, TypeError) as error:
                    state(phase=f'Исправляем постановку сцены {index + 1} из {total}', validationRetry=True)
                    correction = (scene_prompt + '\nИсправь этот таймлайн по замечанию технической проверки. '
                                  'Не добавляй новые элементы или опоры. Верни полный JSON одной сцены.\n'
                                  + str(error) + '\nТаймлайн:\n' + json.dumps(candidate, ensure_ascii=False))
                    try:
                        result = validate_motion(ask(correction), scene_plan, project['assets'])
                    except (ValueError, KeyError, TypeError) as invalid:
                        raise ValueError(f'Не удалось проверить сцену {index + 1} из {total}: {invalid}') from invalid
                scenes.extend(result['scenes'])
                with LOCK:
                    project['motionDraft'] = {'signature': signature, 'scenes': scenes}
                    save(api, sid, part, project)
                state(completedScenes=index + 1, phase=f'Сцена {index + 1} из {total} готова')
            motion = validate_motion({'scenes': scenes}, project['plan'], project['assets'])
            with LOCK:
                project['motion'] = {'data': motion, 'model': model, 'assets': {a['id']: a['approved'] for a in project['assets']}, 'id': secrets.token_hex(8)}
                project.pop('motionDraft', None)
                save(api, sid, part, project)
        state(status='done', phase='Готово')
    except Exception as error:
        state(status='error', error=str(error)[:2000])
    finally:
        with LOCK:
            ACTIVE.discard((sid, part))


def get_route(api, h, path):
    m = re.fullmatch(r'/api/stories/(\d+)/studio/(\d+)(/preview)?', path)
    if not m:
        return h.fail(404, 'Неизвестный маршрут студии')
    sid, part = int(m[1]), int(m[2])
    if not api.story_row(sid) or not 1 <= part <= 1000:
        return h.fail(404, 'История или часть не найдена')
    project = load(api, sid, part)
    if m[3]:
        if not project.get('motion'):
            return h.fail(409, 'Сначала создайте движение')
        project['cues'] = scene_pipeline.make_cues(api.split_cues(project['script']), project['duration'])
        return h.json_out(200, build_html(project).encode(), 'text/html; charset=utf-8')
    tasks = [json.loads(r['payload']) for r in api.store.q('SELECT payload FROM studio_tasks WHERE story_id=? ORDER BY rowid DESC LIMIT 30', (sid,))]
    project['tasks'] = [t for t in tasks if t['part'] == part]
    with LOCK:
        if (sid, part) not in ACTIVE:
            for t in project['tasks']:
                if t['status'] in ('running', 'queued'):
                    t.update(status='error', error='Операция прервана перезапуском сервера. Повторите её; сохранённые версии не потеряны.')
                    api.store.x('UPDATE studio_tasks SET payload=? WHERE id=?', (json.dumps(t, ensure_ascii=False), t['id']))
    return h.ok(project)


def post_route(api, h, path, data):
    m = re.fullmatch(r'/api/stories/(\d+)/studio/(\d+)/(plan|asset|repair|review|approve|subtitles|motion|publish)', path)
    if not m:
        return h.fail(404, 'Неизвестный маршрут студии')
    sid, part, action = int(m[1]), int(m[2]), m[3]
    if not api.story_row(sid) or not 1 <= part <= 1000:
        return h.fail(404, 'История или часть не найдена')
    with LOCK:
        if (sid, part) in ACTIVE:
            return h.fail(409, 'Дождитесь текущей операции этой части')
        project = load(api, sid, part)
        if action == 'approve':
            asset = next((a for a in project['assets'] if a['id'] == data.get('asset')), None)
            if not asset or not any(v['id'] == data.get('version') for v in asset['versions']):
                return h.fail(404, 'Версия не найдена')
            asset['approved'] = data['version']
            save(api, sid, part, project)
            return h.ok({'ok': True})
        if action == 'subtitles':
            try:
                value = data.get('subtitles', {})
                for k in ('color', 'background', 'outlineColor'):
                    if not re.fullmatch(r'#[0-9a-fA-F]{6}', value.get(k, '#ffffff')):
                        raise ValueError('Некорректный цвет субтитров')
                number(value.get('size', 26), 14, 48)
                number(value.get('bottom', 65), 20, 200)
                for cue in value.get('cues', []):
                    number(cue['start'], 0, 10000)
                    number(cue['end'], cue['start'] + .001, 10000)
                    if not isinstance(cue['text'], str):
                        raise ValueError('Нужен текст субтитров')
                project['subtitles'] = value
                save(api, sid, part, project)
                return h.ok({'ok': True})
            except (ValueError, KeyError, TypeError) as error:
                return h.fail(400, str(error))
        if action == 'publish':
            if not project.get('motion'):
                return h.fail(400, 'Сначала создайте движение')
            if project['motion']['assets'] != {a['id']: a['approved'] for a in project['assets']}:
                return h.fail(409, 'Элементы изменились. Пересоздайте движение для утверждённых версий.')
            cues = scene_pipeline.make_cues(api.split_cues(project['script']), project['duration'])
            payload = copy.deepcopy(project)
            payload['cues'] = cues
            html = build_html(payload)
            nxt = api.store.one('SELECT COALESCE(MAX(version),0)+1 AS v FROM animations WHERE story_id=? AND part=?', (sid, part))['v']
            cur = api.store.x('INSERT INTO animations(story_id,part,version,html,brief,is_final,created_at) VALUES (?,?,?,?,?,0,?)', (sid, part, nxt, html, 'Студия: утверждённые элементы и таймлайн', api.now()))
            return h.ok({'id': cur.lastrowid, 'version': nxt})
        if action == 'plan' and project['assets'] and not data.get('confirmReplace'):
            return h.fail(409, 'Новый план заменит рабочую библиотеку этой части. Подтвердите действие.')
        tid = secrets.token_hex(12)
        payload = {'id': tid, 'part': part, 'action': action, 'asset': data.get('asset'), 'status': 'queued', 'createdAt': api.now(), 'phase': 'Задача принята', 'model': data.get('model') or api.get_settings()['animModel']}
        api.store.x('INSERT INTO studio_tasks VALUES (?,?,?)', (tid, sid, json.dumps(payload)))
        ACTIVE.add((sid, part))
        threading.Thread(target=task, args=(api, sid, part, action, data, tid), daemon=True).start()
        return h.json_out(202, payload)


def build_html(project):
    runtime = (Path(__file__).parent.parent / 'web' / 'studio-runtime.js').read_text()
    safe = json.dumps(project, ensure_ascii=False).replace('<', '\\u003c')
    return ('<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;background:#080d19}canvas{width:100%;height:100%;object-fit:contain}</style></head>'
            '<body><canvas id="stage" width="540" height="960"></canvas><script>' + runtime + '\nconst PROJECT=' + safe + ''';
const CUES=PROJECT.cues;window.STA_CUES=()=>CUES;window.STA_DURATION=PROJECT.duration;
window.STA_RENDER=t=>StudioRuntime.render(document.getElementById('stage').getContext('2d'),PROJECT,t);
window.STA_SET_SUBTITLES=value=>{PROJECT.subtitles=value;};window.STA_RENDER(0);
</script></body></html>''')
