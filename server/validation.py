"""Статические проверки ответов моделей, без выполнения сгенерированного кода."""
import re
import math
import os
import subprocess
import tempfile
from html.parser import HTMLParser


def validate_script(parts, minimum, maximum):
    errors = []
    if set(parts) != {1, 2, 3}:
        errors.append('Ожидаются ровно три части: 1, 2, 3')
    for number, text in parts.items():
        count = len(text.split())
        if not minimum <= count <= maximum:
            errors.append(f'Часть {number}: {count} слов, ожидается {minimum}–{maximum}')
        if not re.search(r'^\s*Титры:', text, re.M | re.I):
            errors.append(f'Часть {number}: нет строки «Титры: …»')
    return errors


class SceneParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = set()
        self.external = False
        self.controls = False

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        attrs = dict(attrs)
        if tag in ('button', 'audio', 'video') or (tag == 'input' and attrs.get('type') == 'range'):
            self.controls = True
        for key in ('src', 'href'):
            if re.match(r'^(https?:)?//', attrs.get(key, '')):
                self.external = True


ENGINE_SCRIPT = re.compile(r'<script\b[^>]*\bdata-engine\b[^>]*>.*?</script\s*>', re.I | re.S)


def strip_engine(html):
    """Убрать встроенный движок Story Engine: проверки относятся к сгенерированным сценам, а не к библиотеке."""
    return ENGINE_SCRIPT.sub('', html)


def validate_javascript(html):
    """Compile inline scripts when Node.js is available.

    Static contract checks cannot detect malformed arrow-function parameters,
    which otherwise produce a black iframe before STA_RENDER is created.
    """
    engine = bool(ENGINE_SCRIPT.search(html))
    scripts = re.findall(r'<script\b[^>]*>(.*?)</script\s*>', strip_engine(html), re.I | re.S)
    if not scripts:
        return ['Нет inline JavaScript-кода']
    if engine:
        # Сцены ссылаются на движок; для проверки синтаксиса достаточно объявить его имя.
        scripts.insert(0, 'var SE;')
    source = '\n\n'.join(scripts)
    path = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.js', delete=False) as f:
            f.write(source)
            path = f.name
        proc = subprocess.run(
            ['node', '--check', path],
            capture_output=True,
            text=True, encoding='utf-8', errors='replace',
            timeout=8,
        )
    except FileNotFoundError:
        # Node is an optional local diagnostic tool. The remaining checks still run.
        return []
    except subprocess.TimeoutExpired:
        return ['Проверка JavaScript превысила 8 секунд']
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
    if proc.returncode:
        detail = (proc.stderr or proc.stdout or 'неизвестная синтаксическая ошибка').strip()
        detail = re.sub(r'^.*?\.js:', 'JavaScript:', detail, flags=re.S)
        return ['JavaScript не компилируется: ' + detail[:500]]
    return []


def validate_animation(html, cues, duration, *, check_js=False):
    errors = []
    source = html
    html = strip_engine(html)
    parser = SceneParser()
    parser.feed(html)
    if not {'canvas', 'svg'} & parser.tags:
        errors.append('Нет canvas или SVG')
    if not re.search(r'\bSTA_RENDER\b', html):
        errors.append('Нет функции STA_RENDER')
    for name in ('DUR', 'STA_DURATION'):
        if name == 'DUR' and re.search(r'\bDUR\b', html) and not re.search(r'\b(?:const|let|var)\s+DUR\s*=', html):
            errors.append('Переменная DUR используется без объявления')
    # Упоминание undefined часто является безопасной проверкой
    # `typeof value === 'undefined'`. Отклоняем только реальные присваивания
    # заведомо нечисловых/бесконечных значений, а не любое совпадение слова.
    dangerous_value = re.compile(
        r'(?:\b(?:const|let|var)\s+\w+\s*=|\breturn|\bthrow)\s*'
        r'(?:NaN|Infinity)\b|\b(?:const|let|var)\s+\w+\s*=\s*undefined\b'
    )
    # Сцены движка Story Engine пробно запускаются при генерации: нечисловые координаты ловятся там по факту.
    # Грубый поиск по тексту остаётся только для старых роликов без движка: он отклонял и обычное
    # `let gesture = undefined;`, из-за чего готовый ролик не собирался.
    if source == html and dangerous_value.search(html):
        errors.append('В коде обнаружено опасное присваивание NaN, Infinity или undefined')
    if not cues:
        errors.append('Не найдены реплики CUES')
    # CUES alone do not put subtitles on the exported canvas. Require a
    # drawing call and a text primitive in generated animations.
    subtitles_disabled = bool(re.search(r'\bconst\s+SUBTITLES_ENABLED\s*=\s*false\s*;', html))
    if check_js and cues and not subtitles_disabled and not re.search(r'\b(?:drawSubtitle|drawSubs|renderSubtitle|renderSubtitles)\s*\(', html, re.I):
        errors.append('Нет функции отрисовки субтитров')
    if check_js and cues and not subtitles_disabled and not re.search(r'\.(?:fillText|strokeText)\s*\(|<text\b', html, re.I):
        errors.append('Субтитры не рисуются текстовым примитивом canvas/SVG')
    service_text = re.compile(
        r'(?:анимированн(?:ая|ую|ой)\s+коротк(?:ая|ую|ой)\s+истори|продолжение\s+следует|'
        r'название\s+истории|название\s+модели|описание\s+технологии)', re.I
    )
    if service_text.search(html):
        errors.append('В анимации есть запрещённая служебная надпись')
    keys, previous = set(), 0
    for cue in cues:
        if cue['key'] in keys or not cue['text'].strip():
            errors.append('Пустая реплика или повторяющийся ключ CUES')
        keys.add(cue['key'])
        if not all(math.isfinite(cue[k]) for k in ('start', 'end')) or not 0 <= cue['start'] < cue['end'] <= duration + .1 or cue['start'] < previous:
            errors.append(f"Некорректные или пересекающиеся таймкоды {cue['key']}")
        previous = cue['end']
    if parser.external or re.search(r'(?:fetch\s*\(\s*[\"\']|url\s*\(\s*[\"\']?)(?:https?:)?//', html):
        errors.append('В анимации есть внешние ресурсы')
    if parser.controls:
        errors.append('В анимации обнаружен встроенный плеер или элементы управления')
    if check_js:
        errors.extend(validate_javascript(source))
    return list(dict.fromkeys(errors))


def validate_style(text):
    errors = []
    if len(set(re.findall(r'#[0-9a-fA-F]{6}\b', text))) < 3:
        errors.append('Укажите минимум три цвета в формате #RRGGBB')
    for title, pattern in [('свет', r'свет|освещ|lighting'), ('персонажи', r'персонаж|геро|characters'), ('камера', r'камер|план|camera'), ('анимация', r'анимац|движ|animation')]:
        if not re.search(pattern, text, re.I):
            errors.append(f'Не описан раздел: {title}')
    return errors
