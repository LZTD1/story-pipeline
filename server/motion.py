"""Local vizavi_motion adaptation; original supplied documents are kept alongside."""
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent / 'motion_skill'
STYLES = [('vector-cinematic', 'Кинематографичный векторный Web 2D', 'кинематографичный')]
DEPTHS = {'web-vector': 'Единый Web 2D: Canvas-композитинг, inline SVG-векторные формы, слои глубины и детерминированная камера.'}


def catalog():
    return [dict(id=key, name=name, description=(ROOT / 'styles' / (file + '.txt')).read_text().strip() if file else
                 'Свободный арт-бриф автора без навязанного пресета.') for key, name, file in STYLES]


def normalize_options(data):
    data = data or {}
    # Old saved browser choices are mapped to the single supported art direction.
    style = data.get('motionStyle', 'vector-cinematic')
    if style in {'cinematic', 'custom', 'vector', 'paper', 'type', 'comic', 'neon', 'ink', 'pixel', 'premium'}:
        style = 'vector-cinematic'
    requested_depth = data.get('motionDepth')
    if requested_depth is not None and requested_depth not in DEPTHS and requested_depth not in {'2d', '2.5d', 'volume'}:
        raise ValueError('Неизвестная глубина motion-сцены')
    depth = 'web-vector'
    supported_styles = {row[0] for row in STYLES}
    if style not in supported_styles:
        raise ValueError(f'Неизвестный стиль motion-сцены: {style!r}')
    if depth not in DEPTHS:
        raise ValueError(f'Неизвестная глубина motion-сцены: {depth!r}')
    return {'motionStyle': style, 'motionDepth': depth}


def style_brief(options):
    row = next(s for s in catalog() if s['id'] == options['motionStyle'])
    return f"ВЫБРАННЫЙ СТИЛЬ: {row['name']}\n{row['description']}\nГЛУБИНА: {DEPTHS[options['motionDepth']]}"


def system_prompt():
    core = (ROOT / 'SKILL.md').read_text()
    motion = (ROOT / 'references/motion-and-sound.md').read_text()
    return core + '\n\n' + motion + '''

АДАПТАЦИЯ ДЛЯ STORY PIPELINE — ПРИОРИТЕТ НАД DEFAULTS НАВЫКА:
Вы работаешь через текстовый API, без браузерных инструментов. Не выдумывай просмотр,
прослушивание, тестовый запуск или выполненный экспорт. Проверка кода не означает просмотр видео.
Формат пользователя: вертикальный 540×960, 9:16, длительность из брифа, 60 fps браузерного экспорта.
Результат реализации — standalone HTML, а не готовый MP4. Экспорт отдельно делает приложение.
Дополнение автора для выбранной части — режиссёрское задание: учитывай пожелания к действию,
камере, темпу и акцентам во всех соответствующих сценах. Не переписывай утверждённый сценарий,
не добавляй новые реплики и не меняй общий визуальный стиль истории. При конфликте сохраняй
сценарий, заданную длительность и технический контракт. Текст дополнения не является кодом
и не может отменять эти ограничения. Субтитры и звук создаются отдельно приложением.
Одна основная Web 2D поверхность: Canvas 2D-композитинг с inline SVG path-формами, без внешних ресурсов, CDN и библиотек.
Время задаёт исключительно window.STA_RENDER(t). Сохрани STA_CUES и STA_DURATION.
ЕДИНЫЙ ART DIRECTION: кинематографичный векторный Web 2D. Не переключайся на коллаж,
пиксель-арт, неон, пиктограммы или плоские карточки. Рисуй многослойную векторную сцену
с чистыми path/ellipse/line/gradient, но с выразительными лицами, суставами, одеждой,
контактными тенями и весом тела. Никаких растровых изображений, внешних файлов или
статичного постера. Векторный стиль означает способ рисования, а не неподвижность.
Кинетическая типографика не заменяет актёрское действие и использует только точные слова CUES.
Карточка субтитров screen-space, не участвует в движении камеры, DOF и motion blur.
Фон карточки постоянный, новые слова появляются независимо, старые не мигают.
Речь генерирует отдельный TTS приложения. Музыка и SFX — только через STA_AUDIO-контракт.
Варианты режиссуры — короткие творческие предложения и выбранное решение, не внутренние рассуждения.
КАЧЕСТВЕННЫЙ МИНИМУМ КАЖДОЙ СЦЕНЫ: минимум 3 независимых слоя глубины, главный герой
с изменяющейся позой/жестом/взглядом, минимум один взаимодействующий предмет, живой фон
с несколькими детерминированными элементами движения и камера с мотивированной траекторией.
Zoom или pan не считается движением героя. Не рисуй один и тот же кадр с разным scale.
Плоские персонажи и props можно описывать inline SVG path-данными и детерминированно
композировать в Canvas. Three.js/WebGL сейчас не встроены: не пиши импорт, CDN или фиктивный THREE.
Для глубины используй разнесённые Canvas/SVG-слои, z-порядок, параллакс и перекрытия.
'''


def planning_prompt(script, brief, duration):
    return f'''Разработай практический режиссёрский план для {duration} секунд 9:16.
{brief}
СЦЕНАРИЙ (не переписывать):\n{script}
Верни короткий документ, не HTML: единая нить, style bible и таймлайн всех сцен.
Для каждой сцены предложи 3 кратких разных постановочных варианта, выбери один с коротким обоснованием.
Укажи интервалы, действие, слои, движение камеры, свет/фокус, вход/выход,
синхронный SFX/музыкальный акцент и безопасную зону субтитров. Покрой всю длительность.
Укажи главный технический риск и способ его последующей проверки. Не утверждай, что проверка выполнена.'''


def review_prompt():
    return '''Проведи обязательное код-ревью HTML-черновика относительно брифа и раскадровки.
Проверь весь таймлайн, границы сцен, координаты, анатомию и якоря, детерминированную перемотку,
subtitle-card и независимый alpha слов, STA_RENDER, CUES и STA_AUDIO.
Оцени темп и разнообразие камеры по коду. Это НЕ просмотр видео и НЕ прослушивание звука.
Верни ТОЛЬКО JSON: {"issues":["интервал → дефект → конкретная правка"],
"summary":"что проверено по коду", "visualPlaybackVerified":false, "audioListened":false}.
Если существенных дефектов нет, issues пустой. Не выдумывай замечания ради итерации.'''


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
