"""Визуальный стиль истории: три варианта от модели, проверка палитры и текст выбранного стиля."""
import json
import re

import engine_runtime
import motion
import prompts

ROLES = engine_runtime.ROLES
ROLE_TITLES = {'bg': 'Фон', 'surface': 'Поверхности', 'primary': 'Основной', 'secondary': 'Дополнительный',
               'accent': 'Акцент', 'ink': 'Контур', 'shadow': 'Тень', 'highlight': 'Свет'}
VALUE_KEYS = {'light': 'светлый', 'mid': 'средний', 'dark': 'тёмный'}
TEXT_FIELDS = ('tagline', 'anchor', 'signature', 'light', 'shapes', 'characters', 'world', 'motion', 'colorScript', 'avoid')
MAX_OPTIONS = 3


def build_prompt(settings, title, script, direction='', existing='', options=None):
    """Запрос трёх вариантов стиля по сценарию части."""
    row = motion.style_row((options or {}).get('motionStyle'))
    return prompts.render(
        'styleOptionsPrompt', settings, title=title or 'Без названия', script=script.strip(),
        direction=prompts.render('styleDirectionPrompt', settings, direction=direction.strip()) if direction.strip() else '',
        existing=prompts.render('styleExistingPrompt', settings, style=existing.strip()[:6000]) if existing.strip() else '',
        technique=prompts.render('styleTechniquePrompt', settings, name=row[1], tagline=row[3]))


def _rgb(value):
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))


def _hex(rgb):
    return '#' + ''.join(f'{max(0, min(255, round(v))):02x}' for v in rgb)


def mix(a, b, k):
    x, y = _rgb(a), _rgb(b)
    return _hex(x[i] + (y[i] - x[i]) * k for i in range(3))


def luminance(value):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in _rgb(value))
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def _text(value, limit=600):
    if isinstance(value, list):
        value = '; '.join(str(item) for item in value if isinstance(item, (str, int, float)))
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:limit]


def complete_palette(found):
    """Дополнить палитру до восьми ролей: модель могла пропустить роль или вернуть неверный цвет."""
    palette = dict(found)
    bg = palette.get('bg') or '#1c2238'
    dark = luminance(bg) < .35
    defaults = {
        'bg': bg,
        'surface': mix(bg, '#ffffff' if dark else '#000000', .12),
        'primary': palette.get('accent') or ('#d9a15b' if dark else '#3a6fd8'),
        'secondary': mix(bg, palette.get('primary') or '#8090b0', .5),
        'accent': palette.get('primary') or '#ff8a4c',
        'ink': '#161826' if not dark else mix(bg, '#000000', .55),
        'shadow': mix(bg, '#000000', .45),
        'highlight': '#fff0c9' if dark else '#ffffff',
    }
    for role in ROLES:
        palette.setdefault(role, defaults[role])
    return {role: palette[role] for role in ROLES}


def _palette_info(raw):
    """Палитра варианта: [{role, name, hex, use}] в порядке ролей."""
    names, uses = {}, {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get('role') in ROLES:
                names[item['role']], uses[item['role']] = _text(item.get('name'), 40), _text(item.get('use'), 160)
    palette = complete_palette(engine_runtime.normalize_palette(raw))
    return [{'role': role, 'title': ROLE_TITLES[role], 'name': names.get(role) or ROLE_TITLES[role].lower(),
             'hex': palette[role], 'use': uses.get(role, '')} for role in ROLES]


def palette_warnings(palette):
    """Проверка читаемости палитры: текст на фоне и герой на фоне."""
    notes = []
    text = max(contrast(palette['highlight'], palette['bg']), contrast(palette['ink'], palette['bg']))
    if text < 4.5:
        notes.append(f'текст на фоне читается слабо (контраст {text:.1f}:1)')
    if contrast(palette['ink'], palette['highlight']) < 4.5:
        notes.append('контур почти сливается со светом')
    if contrast(palette['primary'], palette['bg']) < 1.6:
        notes.append('основной цвет близок к фону — герой может сливаться')
    return notes


def option_text(option, world):
    palette = '\n'.join(f"- {item['role']} {item['hex']} «{item['name']}» — {item['use'] or item['title'].lower()}" for item in option['palette'])
    return prompts.render(
        'styleOptionTextPrompt', name=option['name'], tagline=option['tagline'], world_summary=world or '—',
        anchor=option['anchor'] or '—', signature=option['signature'] or '—',
        value_key=VALUE_KEYS.get(option['valueKey'], 'средний'), mood=', '.join(option['mood']) or '—', palette=palette,
        light=option['light'] or '—', shapes=option['shapes'] or '—', characters=option['characters'] or '—',
        world=option['world'] or '—', motion=option['motion'] or '—', color_script=option['colorScript'] or '—',
        avoid=option['avoid'] or '—').strip()


def _json(text):
    text = text.strip()
    fence = re.match(r'^```(?:json)?\s*\n(.*)\n```\s*$', text, re.S)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find('{'), text.rfind('}')
        if start < 0 or end <= start:
            raise
        return json.loads(text[start:end + 1])


def parse_options(text):
    """Ответ модели → {'world', 'options': [...]}; каждая опция проверена и содержит готовый текст стиля."""
    try:
        data = _json(text)
    except ValueError as error:
        raise ValueError('Модель вернула некорректный JSON вариантов стиля') from error
    if isinstance(data, list):
        data = {'options': data}
    raw_options = data.get('options') if isinstance(data, dict) else None
    if not isinstance(raw_options, list):
        raise ValueError('В ответе модели нет списка вариантов стиля')
    world = _text(data.get('world'), 500)
    options = []
    for raw in raw_options:
        if not isinstance(raw, dict) or not _text(raw.get('name')):
            continue
        info = _palette_info(raw.get('palette'))
        palette = {item['role']: item['hex'] for item in info}
        main = raw.get('mainColor') if isinstance(raw.get('mainColor'), dict) else {}
        main_hex = engine_runtime.color(main.get('hex')) or palette['primary']
        match = next((item for item in info if item['hex'] == main_hex), None)
        mood = raw.get('mood') if isinstance(raw.get('mood'), list) else re.split(r'[,;]+', str(raw.get('mood') or ''))
        key = str(raw.get('valueKey') or '').strip().lower()
        if key not in VALUE_KEYS:
            lum = luminance(palette['bg'])
            key = 'dark' if lum < .12 else 'light' if lum > .5 else 'mid'
        option = {'name': _text(raw.get('name'), 60),
                  'mainColor': {'name': _text(main.get('name'), 40) or (match['name'] if match else 'основной'), 'hex': main_hex},
                  'mood': [_text(item, 24) for item in mood if _text(item, 24)][:4], 'valueKey': key,
                  'palette': info, 'warnings': palette_warnings(palette)}
        for field in TEXT_FIELDS:
            option[field] = _text(raw.get(field))
        option['text'] = option_text(option, world)
        options.append(option)
        if len(options) >= MAX_OPTIONS:
            break
    if not options:
        raise ValueError('Модель не вернула ни одного варианта стиля с названием и палитрой')
    return {'world': world, 'options': options}


def style_data(option):
    """Данные выбранного стиля для рендера и карточки: палитра ролей и подписи."""
    return {'name': option['name'], 'tagline': option.get('tagline', ''), 'mainColor': option.get('mainColor', {}),
            'valueKey': option.get('valueKey', 'mid'), 'mood': option.get('mood', []),
            'palette': {item['role']: item['hex'] for item in option['palette']}, 'paletteInfo': option['palette']}
