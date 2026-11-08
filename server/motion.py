"""Local vizavi_motion adaptation. Prompt texts live in prompts.py (editable in settings)."""
import json

import prompts

# (id, название, ключ промпта с описанием стиля)
STYLES = [('vector-cinematic', 'Кинематографичный векторный Web 2D', 'motionStyleCinematic')]
DEPTH_PROMPTS = {'web-vector': 'motionDepthWebVector'}


def depths():
    return {key: prompts.text(prompt) for key, prompt in DEPTH_PROMPTS.items()}


def catalog():
    return [dict(id=key, name=name, description=prompts.text(prompt).strip()) for key, name, prompt in STYLES]


def normalize_options(data):
    data = data or {}
    # Old saved browser choices are mapped to the single supported art direction.
    style = data.get('motionStyle', 'vector-cinematic')
    if style in {'cinematic', 'custom', 'vector', 'paper', 'type', 'comic', 'neon', 'ink', 'pixel', 'premium'}:
        style = 'vector-cinematic'
    requested_depth = data.get('motionDepth')
    if requested_depth is not None and requested_depth not in DEPTH_PROMPTS and requested_depth not in {'2d', '2.5d', 'volume'}:
        raise ValueError('Неизвестная глубина motion-сцены')
    depth = 'web-vector'
    supported_styles = {row[0] for row in STYLES}
    if style not in supported_styles:
        raise ValueError(f'Неизвестный стиль motion-сцены: {style!r}')
    if depth not in DEPTH_PROMPTS:
        raise ValueError(f'Неизвестная глубина motion-сцены: {depth!r}')
    return {'motionStyle': style, 'motionDepth': depth}


def style_brief(options):
    row = next(s for s in catalog() if s['id'] == options['motionStyle'])
    return prompts.render('motionStyleBriefPrompt', name=row['name'], description=row['description'],
                          depth=depths()[options['motionDepth']])


def system_prompt():
    return (prompts.text('motionSkillPrompt') + '\n\n' + prompts.text('motionReferencePrompt')
            + '\n\n' + prompts.text('motionAdaptationPrompt')
            + '\n\n' + prompts.text('motionToonRulesPrompt'))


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
