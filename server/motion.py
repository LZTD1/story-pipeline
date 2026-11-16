"""Техники отрисовки (визуальные стили анимации), уровни проработки и системные промпты движка Story Engine.

Тексты промптов живут в prompts.py и редактируются в настройках; здесь — только состав и порядок частей."""
import json

import prompts

# (id, название, ключ промпта техники, короткое описание для карточки выбора)
STYLES = [
    ('flat', 'Моушн-дизайн', 'motionStyleFlat',
     'Плоские формы без контура, мягкий свет и лёгкое зерно. Герои-куклы, параллакс и выборочный расфокус; '
     'предметы и интерфейсы передают смысл графикой без надписей.'),
    ('vector', 'Векторный 2D', 'motionStyleVector',
     'Плоская иллюстрация с чётким контуром, слоями глубины и мягким светом. Универсальный стиль для любых историй.'),
    ('pixel', 'Пиксель-арт', 'motionStylePixel',
     'Ретро-игра: крупные пиксели, ограниченная палитра, анимация «на двойках».'),
    ('anime', 'Аниме', 'motionStyleAnime',
     'Большие глаза, яркие эмоции, драматичные ракурсы, линии скорости и вспышки.'),
    ('3d', '3D', 'motionStyle3d',
     'Настоящие объёмные объекты: свет, тени, перспектива и облёты камеры.'),
    ('stickman', 'Стикмены', 'motionStyleStickman',
     'Минимализм: фигурки из линий, чистый фон, юмор и ясность через позы.'),
]
STYLE_IDS = [row[0] for row in STYLES]
DEFAULT_STYLE = 'flat'
# Старые значения из сохранённых задач и браузеров сводятся к векторному стилю: такие ролики рисовались с контуром.
LEGACY_STYLE = 'vector'
LEGACY_STYLES = {'vector-cinematic', 'cinematic', 'custom', 'paper', 'type', 'comic', 'neon', 'ink', 'premium'}
# (id, название, ключ промпта, пояснение для интерфейса)
DETAILS = [
    ('medium', 'Средний', 'detailMediumPrompt', 'Быстрее и дешевле: главное действие, несколько предметов и живые мелочи.'),
    ('high', 'Высокий', 'detailHighPrompt', 'Обжитой мир: второстепенные персонажи, подробные интерфейсы, больше предметов и света.'),
]
DETAIL_IDS = [row[0] for row in DETAILS]
DEFAULT_DETAIL = 'medium'
DEPTH = 'web-vector'  # поле сохранено для старых задач и клиентов
ENGINE_VERSION = '2.0'


def style_id(value):
    """Привести любое сохранённое значение стиля к действующему идентификатору."""
    if value in STYLE_IDS:
        return value
    if value in LEGACY_STYLES:
        return LEGACY_STYLE
    if value in (None, ''):
        return DEFAULT_STYLE
    raise ValueError(f'Неизвестный стиль motion-сцены: {value!r}')


def detail_id(value):
    if value in DETAIL_IDS:
        return value
    if value in (None, ''):
        return DEFAULT_DETAIL
    raise ValueError(f'Неизвестный уровень анимации: {value!r}')


def style_row(value):
    key = style_id(value)
    return next(row for row in STYLES if row[0] == key)


def style_name(value):
    return style_row(value)[1]


def detail_name(value):
    key = detail_id(value)
    return next(row[1] for row in DETAILS if row[0] == key)


def catalog():
    return [dict(id=key, name=name, tagline=tagline, description=prompts.text(prompt).split('\nОбразец сцены', 1)[0].strip(),
                 preview=f'/style-previews/{key}.gif', poster=f'/style-previews/{key}.png')
            for key, name, prompt, tagline in STYLES]


def details():
    return [dict(id=key, name=name, hint=hint) for key, name, _prompt, hint in DETAILS]


def depths():
    return {DEPTH: 'Story Engine: единый кадр Canvas 2D, техника отрисовки задаётся стилем.'}


def normalize_options(data):
    data = data or {}
    requested_depth = data.get('motionDepth')
    if requested_depth is not None and requested_depth not in (DEPTH, '2d', '2.5d', 'volume'):
        raise ValueError('Неизвестная глубина motion-сцены')
    return {'motionStyle': style_id(data.get('motionStyle')), 'motionDepth': DEPTH,
            'detailLevel': detail_id(data.get('detailLevel'))}


def resolve_options(data, saved=None):
    """Выбор из запроса; чего в запросе нет — берётся из сохранённых настроек истории."""
    data, saved = data or {}, saved or {}
    merged = dict(data)
    for key in ('motionStyle', 'detailLevel'):
        if merged.get(key) in (None, '') and saved.get(key):
            merged[key] = saved[key]
    try:
        return normalize_options(merged)
    except ValueError:
        if any(data.get(key) not in (None, '') for key in ('motionStyle', 'detailLevel', 'motionDepth')):
            raise
        return normalize_options({})


def job_options(job):
    """Стиль и уровень задачи, в том числе созданной до появления новых стилей."""
    job = job or {}
    try:
        style = style_id(job.get('motionStyle'))
    except ValueError:
        style = DEFAULT_STYLE
    try:
        detail = detail_id(job.get('detailLevel'))
    except ValueError:
        detail = DEFAULT_DETAIL
    return {'motionStyle': style, 'motionDepth': DEPTH, 'detailLevel': detail}


def story_options(settings, has_animations=False):
    """Стиль и уровень истории. Если ролики уже есть, а стиль не записан, история создана до появления стилей:
    она остаётся векторной, а не переходит на новый стиль по умолчанию посреди серии."""
    settings = settings or {}
    if has_animations and settings.get('motionStyle') in (None, ''):
        settings = dict(settings, motionStyle=LEGACY_STYLE)
    return job_options(settings)


def style_brief(options):
    options = job_options(options)
    return prompts.render('animationTechniquePrompt', name=style_name(options['motionStyle']),
                          detail=detail_name(options['detailLevel']).lower())


def _detail_prompt(options):
    key = detail_id(options.get('detailLevel'))
    return prompts.text(next(row[2] for row in DETAILS if row[0] == key))


def plan_system_prompt(options=None):
    """Системный промпт шага «план»: роль, возможности движка, техника, режиссура и уровень проработки."""
    options = job_options(options)
    technique = prompts.text(style_row(options['motionStyle'])[2]).split('\nОбразец сцены', 1)[0].strip()
    return '\n\n'.join([prompts.text('motionRolePrompt'), prompts.text('motionPlanEnginePrompt'), technique,
                        prompts.text('motionDirectionPrompt'), _detail_prompt(options)])


def system_prompt(options=None):
    """Системный промпт шага «сцена»: контракт, библиотека, персонажи, техника с образцом, режиссура, уровень."""
    options = job_options(options)
    actor = 'motionStage3dPrompt' if options['motionStyle'] == '3d' else 'motionActor2dPrompt'
    return '\n\n'.join([prompts.text('motionRolePrompt'), prompts.text('motionContractPrompt'), prompts.text('motionLibPrompt'),
                        prompts.text('motionActorVocabPrompt'), prompts.text(actor),
                        prompts.text(style_row(options['motionStyle'])[2]), prompts.text('motionDirectionPrompt'),
                        _detail_prompt(options)])


def review_prompt():
    return prompts.text('motionReviewPrompt')


def parse_review(text):
    text = text.strip()
    if text.startswith('```') and text.endswith('```'):
        text = text.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    try:
        review = json.loads(text)
    except (ValueError, TypeError) as error:
        raise ValueError('Некорректный JSON код-ревью модели') from error
    if (not isinstance(review, dict) or not isinstance(review.get('issues'), list)
            or not all(isinstance(i, str) and i.strip() for i in review['issues'])
            or not isinstance(review.get('summary'), str)):
        raise ValueError('Некорректный JSON код-ревью модели')
    # Text-only API cannot verify pixels or sound, whatever the response claims.
    review.update(visualPlaybackVerified=False, audioListened=False)
    return review
