"""Story Engine на стороне сервера: исходники движка для HTML ролика, палитра и персонажи плана, проверка сцен."""
import hashlib
import json
import re
import subprocess
import threading
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent / 'engine'
CORE_FILES = ('lib.js', 'actors-core.js', 'actors-vector.js', 'actors-head.js', 'actors-flat.js', 'actors-simple.js', 'soft.js', 'runtime.js')
STAGE3D_FILES = ('vendor/three.min.js', 'stage3d.js')
ROLES = ('bg', 'surface', 'primary', 'secondary', 'accent', 'ink', 'shadow', 'highlight')
HEX = re.compile(r'#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b')
IDENT = re.compile(r'[^\w-]+')   # буквы любого алфавита: модель может назвать персонажа «герой»
LOOK_TEXT = ('build', 'skin', 'facial', 'facialColor', 'shoes', 'headwear', 'headwearColor', 'accent', 'eyes', 'gender', 'sleeves', 'color', 'fill')
LOOK_PARTS = {'hair': ('style', 'color'), 'top': ('type', 'color'), 'bottom': ('type', 'color')}
MAX_CAST = 12

_sources = {}
_checks = {}
_lock = threading.Lock()


def source(style='vector'):
    """JavaScript движка для встраивания в HTML. 3D-стиль дополнительно несёт three.js и 3D-сцену."""
    files = CORE_FILES + (STAGE3D_FILES if style == '3d' else ())
    stamp = tuple((name, (ENGINE_DIR / name).stat().st_mtime_ns) for name in files)
    with _lock:
        cached = _sources.get(style)
        if cached and cached[0] == stamp:
            return cached[1]
    text = '\n'.join((ENGINE_DIR / name).read_text('utf-8') for name in files)
    # Встраивается в <script>: закрывающий тег внутри исходника оборвал бы блок.
    text = re.sub(r'</(script)', r'<\\/\1', text, flags=re.I)
    with _lock:
        _sources[style] = (stamp, text)
    return text


def color(value):
    """'#abc' и '#AABBCC' → '#aabbcc'; иначе None."""
    match = HEX.search(str(value or ''))
    if not match:
        return None
    text = match.group(0)[1:].lower()
    return '#' + (''.join(ch * 2 for ch in text) if len(text) == 3 else text)


def normalize_palette(value):
    """Палитра плана или выбранного стиля: {роль: '#rrggbb'}; принимает и список [{role, hex}]."""
    items = {}
    if isinstance(value, dict):
        items = value
    elif isinstance(value, list):
        items = {str(item.get('role')): item.get('hex') or item.get('color') for item in value if isinstance(item, dict)}
    palette = {}
    for role in ROLES:
        found = color(items.get(role))
        if found:
            palette[role] = found
    return palette


def _look(value):
    look = {}
    if not isinstance(value, dict):
        return look
    for key in LOOK_TEXT:
        if isinstance(value.get(key), (str, int, float)) and not isinstance(value.get(key), bool):
            look[key] = str(value[key])[:40]
    if isinstance(value.get('height'), (int, float)) and not isinstance(value.get('height'), bool):
        look['height'] = max(.3, min(1.6, float(value['height'])))
    for key, fields in LOOK_PARTS.items():
        part = value.get(key)
        if isinstance(part, dict):
            look[key] = {field: str(part[field])[:40] for field in fields if isinstance(part.get(field), str)}
        elif isinstance(part, str):
            look[key] = part[:60]
    accessories = value.get('accessories', value.get('accessory'))
    if isinstance(accessories, str):
        accessories = re.split(r'[,;|\s]+', accessories)
    if isinstance(accessories, list):
        look['accessories'] = [str(item)[:24].lower() for item in accessories if isinstance(item, (str, int)) and str(item).strip()][:8]
    return look


def normalize_cast(value):
    """Список персонажей плана: [{id, name, role, look}]. Лишние и повреждённые поля отбрасываются."""
    if isinstance(value, dict):
        value = [dict(item, id=key) if isinstance(item, dict) else {'id': key} for key, item in value.items()]
    if not isinstance(value, list):
        return []
    cast, seen = [], set()
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            continue
        ident = IDENT.sub('-', str(item.get('id') or item.get('name') or f'actor{index + 1}').strip().lower()).strip('-')[:24]
        if not ident:
            ident = f'actor{index + 1}'
        if ident in seen:
            continue
        seen.add(ident)
        look = _look(item.get('look') if isinstance(item.get('look'), dict) else item)
        cast.append({'id': ident, 'name': str(item.get('name') or ident)[:60], 'role': str(item.get('role') or '')[:160], 'look': look})
        if len(cast) >= MAX_CAST:
            break
    return cast


def check_scene(code, runtime=None, script='check_scene.js'):
    """Синтаксис, необъявленные имена и (если задан runtime) пробный прогон сцены на движке.

    runtime: {style, duration, cast, palette, detail}. Возвращает (errors, warnings)."""
    payload = {'code': code, 'run': bool(runtime)}
    if runtime:
        payload.update(style=runtime.get('style', 'vector'), duration=runtime.get('duration', 8),
                       cast=runtime.get('cast') or [], palette=runtime.get('palette') or {}, detail=runtime.get('detail', 'medium'))
    key = hashlib.sha1(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    with _lock:
        if key in _checks:
            return _checks[key]
    try:
        done = subprocess.run(['node', str(Path(__file__).with_name(script))], input=json.dumps(payload, ensure_ascii=False),
                              text=True, encoding='utf-8', errors='replace', capture_output=True, timeout=40)
        if done.returncode:
            return ['Не удалось проверить сцену: ' + (done.stderr or done.stdout or 'неизвестная ошибка')[-500:]], []
        result = json.loads(done.stdout)
        errors = [str(item) for item in result.get('errors', [])]
        warnings = [str(item) for item in result.get('warnings', [])]
    except FileNotFoundError:
        # Node — необязательный локальный инструмент диагностики: без него остаются статические проверки.
        return [], ['Node.js не найден: сцена не проверена на сервере']
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        return ['Не удалось проверить сцену: ' + str(error)[:300]], []
    with _lock:
        if len(_checks) > 600:
            _checks.clear()
        _checks[key] = (errors, warnings)
    return errors, warnings
