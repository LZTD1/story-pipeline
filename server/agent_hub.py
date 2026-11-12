"""Связь сервера с агентом рендера на ПК («Где собирать: Мой ПК»).

Агент сам обращается к серверу (порты дома открывать не нужно) и предъявляет
отдельный ключ `Authorization: Bearer …`. Ключ даёт доступ только к маршрутам
/api/agent/*: забрать задание и его пакет, сообщить прогресс и итог.
Звук сводит сервер, кадры рисует ПК тем же video_export.py — результат совпадает.
Готовый MP4 остаётся только на ПК: агент проверяет его той же проверкой, что и
сервер, сохраняет в «Видео\\StoryStudio» и сообщает серверу лишь путь и размер."""
import hashlib
import hmac
import io
import json
import re
import secrets
import threading
import time
import zipfile
from pathlib import Path

import render_agent
import video_export as video

PROTOCOL = 1
SERVER_DIR = Path(__file__).resolve().parent
TOKEN_PATH = SERVER_DIR / 'render_agent.json'
# Один список файлов на сервер и на агента: по нему собирается архив агента и считается версия.
# Раньше списков было два, они разошлись (browser_runtime.py) — и агент на ПК обновлялся по кругу.
AGENT_FILES = render_agent.FILES
FEATURES = ('publish',)
ONLINE_SECONDS = 20
MAX_RESULT = 4 * 1024 ** 3
INSTALL_DIR = '%USERPROFILE%\\StoryStudioRender'
QUICK_START = f'cd /d "{INSTALL_DIR}" && start-agent.bat'
LOCK = threading.RLock()
STATE = {'lastSeen': 0.0, 'info': {}}
REQUIREMENTS = '# Агент рендера Story Studio: та же версия браузера, что и на сервере\nplaywright==1.64.1\n'
START_BAT = '\r\n'.join([
    '@echo off',
    'chcp 65001 >nul',
    'cd /d "%~dp0"',
    'title Story Studio render agent',
    ':start',
    '".venv\\Scripts\\python.exe" render_agent.py',
    'if errorlevel 3 if not errorlevel 4 (',
    '  echo Updating agent dependencies...',
    '  ".venv\\Scripts\\python.exe" -m pip install -q -r requirements-agent.txt',
    '  ".venv\\Scripts\\python.exe" -m playwright install chromium',
    '  goto start',
    ')',
    'pause',
    '',
])
README = f'''Агент рендера Story Studio
==========================

Собирает видео на этом компьютере вместо сервера. Запуск: start-agent.bat.
Окно должно оставаться открытым, пока идёт сборка. Готовые ролики сохраняются
только на этом компьютере — в папку «Видео\\StoryStudio». На сервер видео
не загружается, в приложении видно лишь, куда сохранён файл.

Быстрый запуск (всё уже установлено, например после перезагрузки) — одна
команда в cmd (Win+R → cmd → Enter):
  {QUICK_START}
или без консоли: Win+R → вставьте "{INSTALL_DIR}\\start-agent.bat" → Enter.

Настройки — в agent.json:
  server  — адрес приложения;
  token   — ключ этого компьютера (новый ключ создаётся в «Настроить компьютер»);
  workers — сколько браузеров рисуют кадры параллельно (0 — автоматически);
  output  — папка для готовых видео (пусто — «Видео\\StoryStudio»).
  browser — (необязательно) путь к Chrome для входа и публикаций; пусто — Chrome из системы,
            а если его нет — Chromium от Playwright.

Публикация в YouTube Shorts и TikTok
------------------------------------
В приложении: шаг «Публикация» → «Войти в YouTube» / «Войти в TikTok». На этом компьютере
откроется обычное окно браузера со страницей входа самого сайта: войдите (пароль,
код, капча — как обычно) и закройте окно. Сессия хранится здесь, в папке profiles
рядом с агентом (у каждого аккаунта свой профиль). На сервер она передаётся, только если
вы нажмёте «Перенести на сервер» — тогда публикация и прогрев могут идти в браузере
сервера, даже когда этот компьютер выключен.
Перед каждой публикацией агент открывает этот профиль и проверяет, что вход ещё
действует; если нет — приложение попросит войти заново. Пока идёт публикация,
на экране будет окно YouTube Studio / TikTok Studio — не закрывайте его (в режиме
«Проверю и опубликую сам» агент заполнит форму и дождётся вашего нажатия).
В TikTok агент включает все проверки и ждёт их окончания (обычно до 10 минут) — окно
в это время просто стоит открытым, закрывать его не нужно.
«Выйти» в приложении удаляет профиль с этого компьютера.
Если площадка поменяла вёрстку и публикация останавливается на каком-то шаге,
селекторы можно поправить в файле selectors.json рядом с агентом: площадка → шаг
→ список CSS-селекторов (имена шагов — в SELECTORS внутри publish_agent.py).
После ошибки публикации страница на тот момент лежит в папке publish-debug.
Автоматизация веб-интерфейса не одобрена площадками: публикуйте умеренно.
'''


def token(create=False, regenerate=False):
    with LOCK:
        data = {}
        if TOKEN_PATH.exists():
            try:
                data = json.loads(TOKEN_PATH.read_text('utf-8'))
            except (OSError, ValueError):
                data = {}
        if regenerate or (create and not data.get('token')):
            data = {'token': secrets.token_urlsafe(32), 'createdAt': time.time()}
            TOKEN_PATH.write_text(json.dumps(data), 'utf-8')
            try:
                TOKEN_PATH.chmod(0o600)
            except OSError:
                pass
            STATE.update(lastSeen=0.0, info={})
        return str(data.get('token') or '')


def remember(info):
    """Отмечает в render_agent.json, что ПК уже подключался: после перезапуска сервера
    страница сразу предложит быстрый запуск, а не полную установку."""
    with LOCK:
        try:
            data = json.loads(TOKEN_PATH.read_text('utf-8'))
        except (OSError, ValueError):
            return
        seen = data.get('agent') or {}
        if not data.get('token') or (seen.get('name') == info.get('name') and time.time() - (seen.get('seenAt') or 0) < 3600):
            return
        data['agent'] = {'name': info.get('name') or 'ПК', 'seenAt': time.time()}
        tmp = TOKEN_PATH.with_suffix('.tmp')
        tmp.write_text(json.dumps(data), 'utf-8')
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(TOKEN_PATH)


def known():
    try:
        data = json.loads(TOKEN_PATH.read_text('utf-8'))
    except (OSError, ValueError):
        return None
    return (data.get('agent') or None) if data.get('token') else None


def check(header):
    real = token()
    if not real or not header or not header.startswith('Bearer '):
        return False
    return hmac.compare_digest(header[7:].strip().encode(), real.encode())


def agent_version():
    """Версия файлов агента на сервере — тем же расчётом, что агент делает у себя (render_agent.version)."""
    digest = hashlib.sha256()
    for name in AGENT_FILES:
        digest.update((SERVER_DIR / name).read_bytes())
    return digest.hexdigest()[:12]


def jobs():
    for path in sorted(video.FOLDER.glob('job-*/job.json')):
        try:
            yield json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue


def expire(job, now=None):
    """ПК пропал посреди сборки: через PC_LEASE секунд задача прерывается, её можно доделать на сервере."""
    if job.get('target') == 'pc' and job.get('status') == 'running' and (now or time.time()) - job.get('leaseAt', 0) > video.PC_LEASE:
        return video.update(job['id'], status='interrupted',
                            message='Компьютер перестал отвечать. Доделайте видео на сервере или снова запустите агент на ПК.')
    return job


def status():
    with LOCK:
        seen, info = STATE['lastSeen'], dict(STATE['info'])
    busy = next((j['id'] for j in jobs() if j.get('target') == 'pc' and j.get('status') == 'running'), None)
    waiting = sum(1 for j in jobs() if j.get('target') == 'pc' and j.get('status') == 'waiting')
    before = known()
    return {'online': bool(seen) and time.time() - seen < ONLINE_SECONDS, 'lastSeen': seen or (before or {}).get('seenAt'),
            'info': info or ({'name': before['name']} if before else {}), 'connectedBefore': bool(seen or before),
            'tokenSet': bool(token()), 'agentVersion': agent_version(), 'protocol': PROTOCOL, 'busy': busy, 'waiting': waiting,
            'installDir': INSTALL_DIR, 'quickStart': QUICK_START,
            'supportsPublish': 'publish' in (info.get('features') or [])}


def _deps(value):
    """Что агент сообщил о своём браузере (browser_runtime.summary): готов ли и как исправить."""
    if not isinstance(value, dict):
        return None
    fix = value.get('fix') if isinstance(value.get('fix'), list) else []
    return {'ok': bool(value.get('ok')), 'status': _text(value.get('status'), 20), 'message': _text(value.get('message'), 400),
            'fix': [_text(item, 300) for item in fix[:4]], 'playwright': _text(value.get('playwright'), 20),
            'chromium': bool(value.get('chromium')), 'chrome': bool(value.get('chrome'))}


def _text(value, limit):
    return re.sub(r'[\x00-\x1f]', ' ', str(value or ''))[:limit]


def _features(value):
    return sorted({str(item) for item in value if str(item) in FEATURES}) if isinstance(value, list) else []


def touch():
    """Агент занят публикацией и шлёт отчёты вместо heartbeat — он всё равно в сети."""
    with LOCK:
        if STATE['info']:
            STATE['lastSeen'] = time.time()


def _int(value, lo, hi, default=0):
    return value if isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi else default


def descriptor(job):
    out = {k: job.get(k) for k in ('id', 'storyId', 'animationId', 'part', 'lang', 'totalFrames', 'fps', 'width', 'height', 'attempt')}
    out['filename'] = video.output_name(job)
    return out


def heartbeat(data):
    info = {'name': _text(data.get('name'), 80) or 'ПК', 'os': _text(data.get('os'), 80), 'gpu': _text(data.get('gpu'), 120),
            'version': _text(data.get('version'), 40), 'cpu': _int(data.get('cpu'), 1, 1024),
            'workers': _int(data.get('workers'), 1, 64), 'protocol': _int(data.get('protocol'), 0, 1000),
            'features': _features(data.get('features')), 'deps': _deps(data.get('deps'))}
    now = time.time()
    with LOCK:
        STATE.update(lastSeen=now, info=info)
    reply = {'ok': True, 'protocol': PROTOCOL, 'agentVersion': agent_version(), 'job': None}
    if info['protocol'] != PROTOCOL:
        return {**reply, 'ok': False, 'error': 'Агент устарел. Скачайте его заново: «Настройки» → «Компьютер» → «Настроить компьютер».'}
    remember(info)
    busy = data.get('busy')
    if not busy and info['version'] and info['version'] != reply['agentVersion']:
        return reply  # агент сначала обновится сам и заберёт задание уже новой версией
    with video.LOCK:
        for job in jobs():
            job = expire(job, now)
            if busy and job['id'] == busy and job.get('status') == 'running':
                video.update(job['id'], leaseAt=now)
        if busy:
            return reply
        waiting = sorted((j for j in jobs() if j.get('target') == 'pc' and j.get('status') == 'waiting'),
                         key=lambda j: j.get('waitingSince') or j.get('createdAt') or 0)
        if waiting:
            job = video.update(waiting[0]['id'], status='running', leaseAt=now, agent=info['name'],
                               message=f'Компьютер «{info["name"]}» начал сборку')
            if job.get('status') == 'running':
                reply['job'] = descriptor(job)
    return reply


def own(jid):
    job = video.read(jid)
    if job.get('target') != 'pc' or job.get('status') != 'running':
        raise LookupError('Задание уже не ждёт этот компьютер')
    return job


def bundle(jid):
    job = own(jid)
    target = video.folder(jid)
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in ('animation.html', 'input.json', 'mix.wav'):
            archive.write(target / name, name)
        for name in ('export-runtime.js', 'studio-runtime.js'):
            archive.write(video.ROOT / 'web' / name, 'web/' + name)
        for path in sorted((video.ROOT / 'web' / 'fonts').glob('*.woff')):
            archive.write(path, 'web/fonts/' + path.name)
        archive.writestr('job.json', json.dumps(descriptor(job), ensure_ascii=False))
    return memory.getvalue()


def progress(jid, data):
    job = video.read(jid)
    if job.get('target') != 'pc' or job.get('status') != 'running':
        return {'cancel': True, 'status': job.get('status')}
    with LOCK:
        STATE['lastSeen'] = time.time()  # агент занят сборкой, но на связи
    patch = {'leaseAt': time.time()}
    done = data.get('completedFrames')
    if isinstance(done, int) and not isinstance(done, bool):
        patch['completedFrames'] = max(0, min(job['totalFrames'], done))
    if data.get('message'):
        patch['message'] = _text(data['message'], 300)
    for key in ('renderFps', 'etaSeconds'):
        value = data.get(key)
        if value is None or (isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e7):
            patch[key] = value
    if data.get('renderEngine') in ('webcodecs-h264', 'screenshot-png'):
        patch['renderEngine'] = data['renderEngine']
    job = video.update(jid, **patch)
    return {'cancel': job.get('status') != 'running', 'status': job.get('status')}


def complete(jid, data):
    """Агент собрал и проверил MP4 у себя и сохранил его на ПК. На сервер видео не передаётся —
    в задании остаются только имя файла, путь на ПК и размер."""
    job = own(jid)
    frames = data.get('frames')
    if frames is not None and frames != job['totalFrames']:
        raise ValueError('Компьютер собрал другое число кадров')
    size = data.get('size')
    path = _text(data.get('path'), 500)
    name = _text(data.get('file'), 200) or video.output_name(job)
    where = job.get('agent') or 'ПК'
    message = f'Готово: видео сохранено на компьютере «{where}» · MP4 1080×1920, 60 кадров/с. На сервере его нет.'
    return video.finish(jid, message, savedOn='pc', savedPath=path or None, savedFile=name,
                        savedSize=size if isinstance(size, int) and not isinstance(size, bool) and 0 < size <= MAX_RESULT else None)


def receive(jid, length, stream):
    """Старый агент (до самообновления) ещё присылает готовый MP4. Он уже сохранил копию на ПК,
    поэтому файл не записывается на диск: поток читается и отбрасывается, задание отмечается готовым."""
    job = own(jid)
    if not 0 < length <= MAX_RESULT:
        raise ValueError('Некорректный размер видео')
    received, touched = 0, time.monotonic()
    while received < length:
        block = stream.read(min(1024 * 1024, length - received))
        if not block:
            raise ValueError('Загрузка прервалась')
        received += len(block)
        if time.monotonic() - touched > 5:
            touched = time.monotonic()
            with LOCK:
                STATE['lastSeen'] = time.time()
            video.update(jid, leaseAt=time.time())
    if video.read(jid).get('status') != 'running':
        raise LookupError('Задание отменено')
    where = job.get('agent') or 'ПК'
    return video.finish(jid, f'Готово: видео сохранено на компьютере «{where}» в папку «Видео\\StoryStudio» · MP4 1080×1920, 60 кадров/с',
                        savedOn='pc', savedFile=video.output_name(job), savedSize=length)


def fail(jid, data):
    job = video.read(jid)
    if job.get('target') != 'pc' or job.get('status') != 'running':
        return job
    return video.update(jid, status='error', message='Ошибка на компьютере: ' + (_text(data.get('message'), 1500) or 'неизвестная ошибка'))


def package(server_url):
    memory = io.BytesIO()
    config = {'server': server_url.rstrip('/'), 'token': token(create=True), 'workers': 0, 'output': ''}
    with zipfile.ZipFile(memory, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in AGENT_FILES:
            archive.write(SERVER_DIR / name, name)
        archive.writestr('requirements-agent.txt', REQUIREMENTS)
        archive.writestr('agent.json', json.dumps(config, ensure_ascii=False, indent=2))
        archive.writestr('start-agent.bat', START_BAT)
        archive.writestr('README.txt', README.replace('\n', '\r\n'))
    return memory.getvalue()
