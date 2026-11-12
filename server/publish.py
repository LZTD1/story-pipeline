"""Шаг 10 «Публикация» (необязательный): YouTube Shorts и TikTok через браузер на ПК пользователя.

Как это устроено:
- Вход в аккаунт. Кнопка «Войти» ставит команду в очередь; агент на ПК (render_agent.py +
  publish_agent.py) открывает обычное окно браузера с отдельным профилем и страницей входа
  самой площадки. Пароль, коды и cookies остаются в этом профиле на ПК — на сервер приходит
  только итог: «вход выполнен, @имя» или «сессия истекла».
- Публикация. Задание ждёт агента; агент забирает его через heartbeat, проверяет сессию,
  загружает ролик в YouTube Studio / TikTok Studio и сообщает ссылку или ошибку (со скриншотом).
  В TikTok агент включает все проверки («Проверки») и публикует только после их окончания.
- Доступ по умолчанию — открытый: YouTube «Открытый», TikTok «Все».
- Правило Shorts: ролик длиннее 180 с уходит в YouTube только с согласия обрезать конец
  (обрезает агент, shorts.trim_end). В TikTok всегда уходит полный файл.

Ролики: сборка «Мой ПК» берётся прямо с диска ПК (сервер её не видит), серверная сборка
и загруженный файл агент скачивает. После успеха копия на сервере удаляется, после
ошибки — ждёт «Повторить» RETRY_KEEP секунд.
"""
import base64
import binascii
import json
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

import shorts
from shorts import FADE, TRIM_MARGIN, clock, probe_video  # noqa: F401 — имена нужны тестам и app.py

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / 'server' / 'publish'
PLATFORMS = ('youtube', 'tiktok')
NAMES = {'youtube': 'YouTube', 'tiktok': 'TikTok'}
# Два аккаунта на площадку: «youtube» и «tiktok» — первые (как раньше), «youtube2» и «tiktok2» — вторые.
# У каждого аккаунта свой профиль браузера на ПК, своя подпись и своё описание.
CHANNELS = ('youtube', 'youtube2', 'tiktok', 'tiktok2')
CHANNEL_NAMES = {'youtube': 'YouTube', 'youtube2': 'YouTube 2', 'tiktok': 'TikTok', 'tiktok2': 'TikTok 2'}


def platform_of(channel):
    """youtube2 → youtube, tiktok2 → tiktok."""
    if channel not in CHANNELS:
        raise ValueError('Неизвестный аккаунт')
    return channel.rstrip('2')

SHORTS_MAX = shorts.SHORTS_MAX
UPLOAD_LIMIT = 4 * 1024 ** 3   # TikTok принимает до 4 ГБ
UPLOAD_KEEP = 6 * 3600    # загруженный, но не опубликованный файл живёт 6 часов
RETRY_KEEP = 6 * 3600     # после ошибки файл ждёт «Повторить» 6 часов
WAIT_KEEP = 6 * 3600      # столько задание ждёт, пока ПК возьмёт его
LEASE = 120               # агент отчитывается каждые 3 с; молчание дольше — ПК пропал
COMMAND_WAIT = 10 * 60    # команда «Войти/Проверить/Выйти» ждёт ПК до 10 минут
COMMAND_LEASE = 90        # во время входа агент отзывается каждые 10 с
SCREENSHOT_LIMIT = 2 * 1024 * 1024
MB = 1024 * 1024

YT_PRIVACY = ('private', 'unlisted', 'public')
TT_PRIVACY = ('everyone', 'friends', 'self')
YT_DEFAULT_PRIVACY, TT_DEFAULT_PRIVACY = 'public', 'everyone'  # по умолчанию ролик видят все
TT_CAPTION_MAX = 4000  # столько принимает поле «Описание» в TikTok Studio; агент сверяется со счётчиком на странице
CONFIRM = ('auto', 'manual')
COMMANDS = ('login', 'check', 'logout')
ACCOUNT_STATES = ('none', 'ok', 'expired', 'error')
YT_PRIVACY_NAMES = {'private': 'доступ ограничен', 'unlisted': 'доступ по ссылке', 'public': 'открытый доступ'}
TT_PRIVACY_NAMES = {'everyone': 'все', 'friends': 'друзья', 'self': 'только вы'}

SHORTS_URL = 'https:' + '//www.youtube.com/shorts/'
TIKTOK_URL = 'https:' + '//www.tiktok.com/@'

ACTIVE_STATES = ('waiting', 'running')
LOCK = threading.RLock()


class PublishError(RuntimeError):
    """Понятная пользователю ошибка публикации."""


# --------------------------------------------------------------------------- #
# Правило Shorts (общий модуль shorts.py; лимит читается в момент вызова)
# --------------------------------------------------------------------------- #
def shorts_plan(duration, limit=None):
    return shorts.shorts_plan(duration, SHORTS_MAX if limit is None else limit)


def trim_end(source, output, seconds=None):
    try:
        return shorts.trim_end(source, output, seconds, limit=SHORTS_MAX)
    except RuntimeError as error:
        raise PublishError(str(error)) from error


def _clean(text, limit):
    return re.sub(r'[<>]', '', str(text or '')).strip()[:limit]


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)


# --------------------------------------------------------------------------- #
# Аккаунты: состояние сессии на ПК и очередь команд для агента
# --------------------------------------------------------------------------- #
def accounts_path():
    return FOLDER / 'accounts.json'


WHERE = ('pc', 'server')
WHERE_NAMES = {'pc': 'ПК', 'server': 'сервер'}
SESSION_LIMIT = 8 * 1024 * 1024  # cookies + localStorage перенесённой сессии


def _item(value):
    item = value if isinstance(value, dict) else {}
    return {'state': item.get('state') if item.get('state') in ACCOUNT_STATES else 'none',
            'account': str(item.get('account') or '')[:120], 'checkedAt': item.get('checkedAt') or 0,
            'message': str(item.get('message') or '')[:400]}


def _accounts():
    try:
        data = json.loads(accounts_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    for channel in CHANNELS:
        data[channel] = _item(data.get(channel))
    # Сессии, перенесённые с ПК на сервер: публикация и прогрев идут в браузере сервера.
    server = data.get('server') if isinstance(data.get('server'), dict) else {}
    data['server'] = {channel: _item(server.get(channel)) for channel in CHANNELS}
    # Поле platform команды хранит аккаунт (youtube2 и т. п.); старые команды — youtube / tiktok.
    data['commands'] = [c for c in data.get('commands') or [] if isinstance(c, dict) and c.get('platform') in CHANNELS]
    for command in data['commands']:
        command['where'] = command.get('where') if command.get('where') in WHERE else 'pc'
    return data


def _slot(data, platform, where='pc'):
    return data['server'][platform] if where == 'server' else data[platform]


def set_account(platform, where='pc', **patch):
    with LOCK:
        data = _accounts()
        _slot(data, platform, where).update(patch)
        _atomic_write(accounts_path(), data)
        return _slot(data, platform, where)


def account(platform, where='pc'):
    with LOCK:
        return _slot(_accounts(), platform, where)


def server_sessions_dir():
    return FOLDER / 'server-sessions'


def server_profiles_dir():
    return FOLDER / 'server-profiles'


def server_session_file(platform):
    return server_sessions_dir() / f'{platform}.json'


def drop_server_session(platform):
    """Сессия аккаунта на сервере удаляется целиком: профиль браузера и неимпортированный файл."""
    server_session_file(platform).unlink(missing_ok=True)
    shutil.rmtree(server_profiles_dir() / platform, ignore_errors=True)


def save_server_session(platform, storage):
    """Cookies и localStorage профиля ПК → сервер. Старый профиль сервера удаляется: при следующем запуске
    браузер сервера импортирует эту сессию. Файл доступен только владельцу процесса (0600)."""
    if not isinstance(storage, dict) or not isinstance(storage.get('cookies'), list) or not storage['cookies']:
        raise ValueError('Агент не прислал cookies сессии')
    if len(storage['cookies']) > 5000 or not isinstance(storage.get('origins') or [], list):
        raise ValueError('Некорректная сессия')
    body = json.dumps({'cookies': storage['cookies'], 'origins': storage.get('origins') or []}, ensure_ascii=False)
    if len(body.encode('utf-8')) > SESSION_LIMIT:
        raise ValueError('Сессия слишком большая')
    drop_server_session(platform)
    folder = server_sessions_dir()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    target = server_session_file(platform)
    descriptor = os.open(target.with_suffix('.tmp'), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as file:
        file.write(body)
    os.replace(target.with_suffix('.tmp'), target)


COMMAND_TEXT = {'login': 'вход', 'check': 'проверка сессии', 'logout': 'выход', 'transfer': 'перенос сессии на сервер'}
SERVER_COMMANDS = ('check', 'logout')


def _expire_commands(data, now):
    keep, changed = [], False
    for command in data['commands']:
        stale = (command.get('status') == 'waiting' and now - (command.get('createdAt') or now) > COMMAND_WAIT) or \
                (command.get('status') == 'running' and now - (command.get('leaseAt') or now) > COMMAND_LEASE)
        if stale:
            changed = True
            text = COMMAND_TEXT.get(command.get('type'), 'команда')
            who = 'Сервер' if command['where'] == 'server' else 'Компьютер'
            _slot(data, command['platform'], command['where'])['message'] = (
                f'{who} не взял команду «{text}» — {"запустите агент и " if who == "Компьютер" else ""}нажмите ещё раз'
                if command.get('status') == 'waiting' else f'{who} перестал отвечать ({text}) — попробуйте ещё раз')
        else:
            keep.append(command)
    data['commands'] = keep
    return changed


def request_command(platform, kind, now=None, where='pc'):
    """platform — аккаунт: youtube, youtube2, tiktok или tiktok2. where — чей браузер: ПК или сервер.

    На ПК: вход, проверка, выход и перенос сессии на сервер. На сервере: проверка и выход (войти в браузере
    сервера нельзя — сессию переносят с ПК)."""
    if platform not in CHANNELS or kind not in COMMAND_TEXT or where not in WHERE or \
            (where == 'server' and kind not in SERVER_COMMANDS):
        raise ValueError('Неизвестная команда')
    now = now or time.time()
    with LOCK:
        data = _accounts()
        _expire_commands(data, now)
        busy = next((c for c in data['commands'] if c['platform'] == platform and c['where'] == where), None)
        if busy:
            raise ValueError(f'{CHANNEL_NAMES[platform]}: уже выполняется {COMMAND_TEXT[busy["type"]]} — дождитесь окончания')
        if kind == 'transfer' and data[platform]['state'] != 'ok':
            raise ValueError(f'Сначала войдите в {CHANNEL_NAMES[platform]} на ПК — переносится сессия профиля ПК')
        if where == 'server' and kind == 'logout':
            # Выход на сервере — удаление его профиля: браузер для этого не нужен.
            drop_server_session(platform)
            data['server'][platform].update(state='none', account='', checkedAt=now, message='Сессия удалена с сервера')
            _atomic_write(accounts_path(), data)
            return
        data['commands'].append({'id': secrets.token_hex(8), 'platform': platform, 'type': kind, 'status': 'waiting',
                                 'where': where, 'createdAt': now,
                                 'message': 'Ждём сервер…' if where == 'server' else 'Ждём компьютер…'})
        _slot(data, platform, where)['message'] = ''
        if kind == 'transfer':
            data['server'][platform]['message'] = 'Переносим сессию с ПК…'
        _atomic_write(accounts_path(), data)


def waiting_command(where='pc', now=None):
    """Есть ли команда (вход, проверка, перенос сессии), которая ждёт этот браузер: ПК или сервер."""
    now = now or time.time()
    with LOCK:
        return any(c['status'] == 'waiting' and c['where'] == where and now - (c.get('createdAt') or now) <= COMMAND_WAIT
                   for c in _accounts()['commands'])


def command_report(cid, data, now=None):
    """Отчёт по команде: промежуточный (final=False) или итоговый с состоянием сессии.
    Перенос сессии: агент присылает cookies профиля ПК — сервер сохраняет их и сразу проверяет у себя."""
    now = now or time.time()
    with LOCK:
        store = _accounts()
        command = next((c for c in store['commands'] if c['id'] == str(cid or '')), None)
        if not command:
            raise FileNotFoundError(cid)
        message = str(data.get('message') or '')[:400]
        if not data.get('final'):
            command.update(status='running', leaseAt=now, message=message or command.get('message') or '')
            _atomic_write(accounts_path(), store)
            return {'ok': True}
        store['commands'] = [c for c in store['commands'] if c['id'] != command['id']]
        state = data.get('state') if data.get('state') in ACCOUNT_STATES else 'error'
        platform, where = command['platform'], command['where']
        if where == 'server' and state in ('expired', 'none'):
            message = (message.split(' — ')[0] if message else f'{CHANNEL_NAMES[platform]}: сессия не работает') + \
                ' — на сервере площадка её не приняла. Войдите на ПК и нажмите «Перенести на сервер» ещё раз'
        item = _slot(store, platform, where)
        item.update(state=state, checkedAt=now, message=message[:400])
        if state == 'ok':
            item['account'] = str(data.get('account') or item.get('account') or '')[:120]
        elif state == 'none':
            item['account'] = ''
        if command['type'] == 'transfer':
            server = store['server'][platform]
            try:
                if state != 'ok':
                    raise ValueError(message or 'на ПК нет рабочей сессии')
                save_server_session(platform, data.get('storage'))
            except ValueError as error:
                server.update(message=f'Сессию не перенесли: {error}')
            else:
                item['message'] = 'Сессия перенесена на сервер'
                server.update(state='none', account=item['account'], checkedAt=now, message='Сессия получена — сервер проверяет вход…')
                store['commands'].append({'id': secrets.token_hex(8), 'platform': platform, 'type': 'check', 'status': 'waiting',
                                          'where': 'server', 'createdAt': now, 'message': 'Сервер проверяет перенесённую сессию…'})
        _atomic_write(accounts_path(), store)
        return {'ok': True}


def status(agent=None, now=None):
    now = now or time.time()
    with LOCK:
        data = _accounts()
        if _expire_commands(data, now):
            _atomic_write(accounts_path(), data)
    agent = agent or {}
    out = {'shortsMaxSeconds': SHORTS_MAX,
           'agent': {'online': bool(agent.get('online')), 'name': agent.get('name') or '',
                     'supportsPublish': bool(agent.get('supportsPublish'))}}
    def brief(command):
        return {'type': command['type'], 'status': command['status'], 'message': command.get('message') or ''} if command else None
    for channel in CHANNELS:
        command = next((c for c in data['commands'] if c['platform'] == channel and c['where'] == 'pc'), None)
        remote = next((c for c in data['commands'] if c['platform'] == channel and c['where'] == 'server'), None)
        out[channel] = {**data[channel], 'platform': platform_of(channel), 'name': CHANNEL_NAMES[channel],
                        'command': brief(command),
                        # Сессия в браузере сервера (перенесена с ПК): публикация и прогрев без включённого ПК.
                        'server': {**data['server'][channel], 'command': brief(remote)}}
    out['channels'] = list(CHANNELS)
    return out


# --------------------------------------------------------------------------- #
# Ролик: файл с компьютера, серверная сборка или сборка «Мой ПК»
# --------------------------------------------------------------------------- #
def uploads_dir():
    return FOLDER / 'uploads'


def receive_upload(sid, part, name, length, stream):
    if not 0 < length <= UPLOAD_LIMIT:
        raise ValueError('Файл пустой или больше 4 ГБ')
    folder = uploads_dir()
    folder.mkdir(parents=True, exist_ok=True)
    uid = secrets.token_hex(12)
    path = folder / f'{uid}.mp4'
    try:
        remaining = length
        with path.open('wb') as file:
            while remaining:
                chunk = stream.read(min(MB, remaining))
                if not chunk:
                    raise ValueError('Загрузка прервалась — попробуйте ещё раз')
                file.write(chunk)
                remaining -= len(chunk)
        meta = probe_video(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    safe = re.sub(r'[^\w .()-]+', '_', Path(str(name or 'video.mp4')).name)[:120] or 'video.mp4'
    meta.update(id=uid, storyId=int(sid), part=int(part), name=safe, createdAt=time.time())
    (folder / f'{uid}.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
    return {**meta, 'plan': shorts_plan(meta['duration'])}


def upload_meta(uid, sid):
    if not re.fullmatch(r'[a-f0-9]{24}', str(uid or '')):
        raise ValueError('Некорректный файл')
    folder = uploads_dir()
    try:
        meta = json.loads((folder / f'{uid}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        meta = None
    if not meta or meta.get('storyId') != int(sid) or not (folder / f'{uid}.mp4').is_file():
        raise ValueError('Загруженный файл не найден — выберите его ещё раз')
    return meta, folder / f'{uid}.mp4'


def export_source(sid, export_id):
    """Готовая сборка шага «Видео».

    Возвращает (job, kind, path, meta): kind='pc' — файл лежит на ПК (path — путь на ПК, сервер его
    не видит), kind='export' — MP4 ещё на сервере (после скачивания сервер его удаляет).
    """
    import video_export
    try:
        job = video_export.read(str(export_id or ''))
    except (OSError, ValueError):
        job = None
    if not job or job.get('storyId') != int(sid) or job.get('status') != 'done':
        raise ValueError('Сборка не найдена')
    if job.get('target') == 'pc':
        if not job.get('savedPath'):
            raise ValueError('Неизвестно, куда на ПК сохранён ролик — выберите файл вручную')
        fps = float(job.get('fps') or 60)
        meta = {'duration': round(float(job.get('totalFrames') or 0) / fps, 3),
                'width': int(job.get('width') or 1080), 'height': int(job.get('height') or 1920)}
        if not meta['duration'] > 0:
            raise ValueError('Не удалось определить длительность сборки')
        return job, 'pc', str(job['savedPath']), meta
    path = video_export.result_path(str(export_id))
    if not job.get('url') or not path.is_file():
        raise ValueError('Видео уже скачано и удалено с сервера — выберите файл с компьютера')
    return job, 'export', path, probe_video(path)


def place(source, target, move=False):
    if move:
        os.replace(source, target)
        return
    try:
        os.link(source, target)  # мгновенно; скачивание/удаление исходника не помешает публикации
    except OSError:
        shutil.copyfile(source, target)


# --------------------------------------------------------------------------- #
# Задания публикации
# --------------------------------------------------------------------------- #
def jobs_dir():
    return FOLDER / 'jobs'


def job_dir(jid):
    return jobs_dir() / jid


def read_job(jid):
    if not re.fullmatch(r'[a-f0-9]{24}', str(jid or '')):
        raise ValueError('Некорректный ID публикации')
    return json.loads((job_dir(jid) / 'job.json').read_text(encoding='utf-8'))


def write_job(job):
    _atomic_write(job_dir(job['id']) / 'job.json', job)


def overall(job):
    states = [t['status'] for t in job['targets'].values()]
    if any(s in ACTIVE_STATES for s in states):
        return 'running'
    if all(s == 'done' for s in states):
        return 'done'
    if all(s == 'cancelled' for s in states):
        return 'cancelled'
    return 'partial' if any(s == 'done' for s in states) else 'error'


def update_target(jid, platform, **patch):
    with LOCK:
        job = read_job(jid)
        job['targets'][platform].update(patch)
        job['status'] = overall(job)
        job['updatedAt'] = time.time()
        write_job(job)
        return job


def youtube_description(title, description):
    description = _clean(description, 4800)
    if '#shorts' not in (title + ' ' + description).lower():
        description = (description + '\n\n#Shorts').strip()
    return description


def requested_targets(data):
    """Аккаунты задания: {"targets": {канал: {...}}}; старый формат youtube / tiktok + общая подпись
    превращается в первые аккаунты обеих площадок."""
    targets = data.get('targets')
    if isinstance(targets, dict):
        unknown = [key for key in targets if key not in CHANNELS]
        if unknown:
            raise ValueError('Неизвестный аккаунт: ' + ', '.join(map(str, unknown))[:100])
        return {key: dict(value) for key, value in targets.items() if isinstance(value, dict)}
    title, description = data.get('title'), data.get('description')
    youtube, tiktok = dict(data.get('youtube') or {}), dict(data.get('tiktok') or {})
    youtube.setdefault('title', title)
    youtube.setdefault('description', description)
    tiktok.setdefault('title', title)
    tiktok.setdefault('description', description)
    return {'youtube': youtube, 'tiktok': tiktok}


def validate(data, meta, source_kind=None):
    wanted = {key: value for key, value in requested_targets(data).items() if value.get('enabled')}
    if not wanted:
        raise ValueError('Выберите хотя бы один аккаунт')
    confirm = data.get('confirm') or 'auto'
    if confirm not in CONFIRM:
        raise ValueError('Неизвестный режим подтверждения')
    plan = shorts_plan(meta['duration'])
    now = time.time()
    waiting = {'status': 'waiting', 'message': 'Ждём компьютер…', 'progress': 0, 'waitingSince': now}
    targets = {}
    for channel, options in wanted.items():
        where = options.get('where') or 'pc'
        if where not in WHERE:
            raise ValueError('Выберите, где публиковать: ПК или сервер')
        if where == 'server' and source_kind == 'pc':
            raise ValueError(f'{CHANNEL_NAMES[channel]}: сборка сохранена только на ПК — для публикации с сервера '
                             'соберите видео на сервере или выберите файл')
        if account(channel, where)['state'] != 'ok':
            raise ValueError(f'Сначала войдите в {CHANNEL_NAMES[channel]}: кнопка «Войти» в «Настройки» → «Аккаунты»' if where == 'pc'
                             else f'{CHANNEL_NAMES[channel]}: на сервере нет рабочей сессии — нажмите «Перенести на сервер» '
                                  'в «Настройки» → «Аккаунты» (ПК должен быть включён один раз)')
    for channel in CHANNELS:
        options = wanted.get(channel)
        if not options:
            continue
        name = CHANNEL_NAMES[channel]
        where = options.get('where') or 'pc'
        # На сервере некому нажать кнопку в окне браузера: там публикация всегда автоматическая.
        place = {'where': where, **({'confirm': 'auto', 'message': 'Ждём браузер сервера…'} if where == 'server' else {})}
        # У каждого аккаунта своя подпись: название и описание (YouTube) или подпись TikTok.
        title = re.sub(r'[<>]', '', str(options.get('title') or data.get('title') or '')).strip()
        description = str(options.get('description') if options.get('description') is not None else data.get('description') or '').strip()
        if len(description) > 4800:
            raise ValueError(f'{name}: описание длиннее 4800 символов')
        if platform_of(channel) == 'youtube':
            if not title:
                raise ValueError(f'{name}: укажите название — без него YouTube не примет ролик')
            if len(title) > 100:
                raise ValueError(f'{name}: название — не длиннее 100 символов')
            privacy = options.get('privacy') or YT_DEFAULT_PRIVACY
            if privacy not in YT_PRIVACY:
                raise ValueError(f'{name}: выберите доступ')
            if meta['width'] > meta['height']:
                raise ValueError('YouTube Shorts принимает только вертикальные или квадратные ролики')
            if not plan['fits'] and not options.get('trim'):
                raise ValueError(f'Ролик длится {clock(meta["duration"])}, а YouTube Shorts принимает до {clock(SHORTS_MAX)}. '
                                 f'Согласитесь обрезать конец для {name} или снимите его галочку.')
            targets[channel] = {**waiting, **place, 'platform': 'youtube', 'title': title, 'description': description, 'privacy': privacy,
                                'madeForKids': bool(options.get('madeForKids')),
                                'trim': not plan['fits'], 'sendDuration': round(plan['youtube'], 3)}
        else:
            privacy = options.get('privacy') or TT_DEFAULT_PRIVACY
            if privacy not in TT_PRIVACY:
                raise ValueError(f'{name}: выберите, кто увидит ролик')
            caption = str(options.get('caption') or ' '.join(x for x in (title, description) if x)).strip()
            targets[channel] = {**waiting, **place, 'platform': 'tiktok', 'privacy': privacy, 'caption': caption[:TT_CAPTION_MAX],
                                'aigc': bool(options.get('aigc', True)),
                                'trim': False, 'sendDuration': meta['duration']}  # TikTok: всегда целиком
    first = next((t for t in targets.values() if t.get('title')), {})
    title = re.sub(r'[<>]', '', str(data.get('title') or first.get('title') or '')).strip()[:100]
    description = str(data.get('description') or first.get('description') or '').strip()[:4800]
    return title, description, confirm, targets


def start(sid, data):
    source = data.get('source') or {}
    pc_path = None
    if source.get('uploadId'):
        meta, path = upload_meta(source['uploadId'], sid)
        kind, name, part = 'upload', meta.get('name') or 'video.mp4', int(meta.get('part') or data.get('part') or 1)
    elif source.get('exportId'):
        export, kind, path, meta = export_source(sid, source['exportId'])
        name, part = export.get('savedFile') or export.get('filename') or 'video.mp4', int(export.get('part') or 1)
        if kind == 'pc':
            pc_path, path = path, None
    else:
        raise ValueError('Выберите ролик: сборку или файл с компьютера')
    title, description, confirm, targets = validate(data, meta, kind)
    jid = secrets.token_hex(12)
    folder = job_dir(jid)
    folder.mkdir(parents=True)
    try:
        if path is not None:
            place(path, folder / 'source.mp4', move=kind == 'upload')
            if kind == 'upload':
                (uploads_dir() / f'{source["uploadId"]}.json').unlink(missing_ok=True)
        now = time.time()
        job = {'id': jid, 'storyId': int(sid), 'part': part, 'createdAt': now, 'updatedAt': now, 'status': 'running',
               'source': {'kind': kind, 'name': name, **({'path': pc_path} if pc_path else {})},
               'duration': meta['duration'], 'width': meta['width'], 'height': meta['height'],
               'size': (folder / 'source.mp4').stat().st_size if path is not None else None,
               'title': title, 'description': description, 'confirm': confirm, 'targets': targets, 'filesRemoved': False}
        write_job(job)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return job


def all_jobs():
    out = []
    for path in jobs_dir().glob('*/job.json') if jobs_dir().exists() else []:
        try:
            out.append(json.loads(path.read_text(encoding='utf-8')))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda j: j.get('createdAt') or 0)


def expire(now=None):
    """ПК пропал во время публикации или так и не взял задание — площадка получает ошибку."""
    now = now or time.time()
    with LOCK:
        for job in all_jobs():
            if job.get('status') != 'running':
                continue
            changed = False
            for target in job['targets'].values():
                if target['status'] == 'running' and now - (target.get('leaseAt') or now) > LEASE:
                    target.update(status='error', cancel=False,
                                  message='Компьютер перестал отвечать во время публикации — проверьте профиль и нажмите «Повторить»')
                    changed = True
                elif target['status'] == 'waiting' and now - (target.get('waitingSince') or now) > WAIT_KEEP:
                    target.update(status='error', message='Сервер так и не взял публикацию — проверьте «Браузер на сервере» в настройках и нажмите «Повторить»'
                                  if target.get('where') == 'server' else 'Компьютер так и не взял публикацию — запустите агент и нажмите «Повторить»')
                    changed = True
            if changed:
                job['updatedAt'] = now
                write_job(job)
                finish(job['id'])


def task_for(job, channel):
    target = job['targets'][channel]
    platform = platform_of(channel)
    source = job['source']
    if target.get('where') == 'server':
        # Браузер сервера берёт ролик прямо с диска сервера.
        src = {'kind': 'pc', 'path': str(job_dir(job['id']) / 'source.mp4'), 'name': source.get('name')}
    elif source['kind'] == 'pc':
        src = {'kind': 'pc', 'path': source.get('path'), 'name': source.get('name')}
    else:
        src = {'kind': 'download', 'path': f'/api/agent/publish/{job["id"]}/{channel}/video',
               'size': job.get('size'), 'name': source.get('name')}
    # channel — профиль браузера на ПК (youtube2 → profiles/youtube2), platform — сайт.
    where = target.get('where') or 'pc'
    task = {'kind': 'publish', 'jid': job['id'], 'platform': platform, 'channel': channel, 'where': where,
            'confirm': target.get('confirm') or job.get('confirm') or 'auto',
            'duration': job['duration'], 'source': src, 'privacy': target.get('privacy'),
            'shortsMax': SHORTS_MAX, 'trim': None, 'account': account(channel, where).get('account') or ''}
    if platform == 'youtube':
        title = target.get('title') or job['title']
        description = target['description'] if target.get('description') is not None else job['description']
        task.update(title=title[:100], description=youtube_description(title, description),
                    madeForKids=bool(target.get('madeForKids')))
        if target.get('trim'):
            task['trim'] = {'keep': target['sendDuration'], 'fade': FADE}
    else:
        task.update(caption=target.get('caption') or '', aigc=bool(target.get('aigc')))
    return task


def claim(agent_name='ПК', now=None, where='pc'):
    """Задача для агента на ПК (heartbeat) или для браузера сервера (where='server'):
    сначала команды входа/проверки, потом публикации, потом прогрев."""
    now = now or time.time()
    with LOCK:
        data = _accounts()
        changed = _expire_commands(data, now)
        command = next((c for c in data['commands'] if c['status'] == 'waiting' and c['where'] == where), None)
        if command:
            command.update(status='running', leaseAt=now, agent=agent_name,
                           message='Сервер выполняет команду…' if where == 'server' else 'Компьютер взял команду…')
            _atomic_write(accounts_path(), data)
            return {'kind': command['type'], 'id': command['id'], 'platform': platform_of(command['platform']),
                    'channel': command['platform'], 'where': where}
        if changed:
            _atomic_write(accounts_path(), data)
        expire(now)
        for job in all_jobs():
            if job.get('status') != 'running':
                continue
            for channel in CHANNELS:
                target = job['targets'].get(channel)
                if target and target['status'] == 'waiting' and (target.get('where') or 'pc') == where:
                    who = 'Сервер начал' if where == 'server' else f'Компьютер «{agent_name}» начал'
                    job = update_target(job['id'], channel, status='running', leaseAt=now, agent=agent_name, cancel=False,
                                        progress=0, message=f'{who} публикацию')
                    return task_for(job, channel)
    # Прогрев TikTok-аккаунтов — только когда нет ни команд, ни публикаций.
    import warmup
    return warmup.claim(agent_name, now, where)


def _running_target(jid, platform):
    if platform not in CHANNELS:
        raise FileNotFoundError(platform)
    job = read_job(jid)
    target = job['targets'].get(platform)
    if not target:
        raise FileNotFoundError(platform)
    return job, target


def agent_video(jid, platform):
    job, target = _running_target(jid, platform)
    path = job_dir(jid) / 'source.mp4'
    if target['status'] != 'running' or not path.is_file():
        raise FileNotFoundError(jid)
    return path


def agent_progress(jid, platform, data, now=None):
    now = now or time.time()
    with LOCK:
        job, target = _running_target(jid, platform)
        if target['status'] != 'running':
            return {'cancel': True, 'status': target['status']}
        patch = {'leaseAt': now}
        if data.get('message'):
            patch['message'] = str(data['message'])[:400]
        if isinstance(data.get('progress'), (int, float)):
            patch['progress'] = max(0.0, min(1.0, float(data['progress'])))
        update_target(jid, platform, **patch)
        return {'cancel': bool(target.get('cancel')), 'status': 'running'}


def _safe_url(url):
    url = str(url or '')
    return url if re.fullmatch(r'https://[\w.-]+\.(youtube\.com|youtu\.be|tiktok\.com)/[^\s"<>]*', url) else None


def agent_done(jid, platform, data):
    with LOCK:
        job, target = _running_target(jid, platform)
        if target['status'] != 'running':
            return job
        name = str(data.get('account') or '')[:120]
        who = f' · {name}' if name else ''
        if platform_of(platform) == 'youtube':
            trimmed = f' · обрезано до {clock(target["sendDuration"])}' if target.get('trim') else ''
            message = f'Опубликовано в YouTube Shorts{who} ({YT_PRIVACY_NAMES.get(target["privacy"], target["privacy"])}){trimmed}.'
        else:
            message = (f'Опубликовано в TikTok{who} целиком, {clock(job["duration"])} '
                       f'(видят: {TT_PRIVACY_NAMES.get(target["privacy"], target["privacy"])}).')
        if data.get('manual'):
            message += ' Подтверждено вами в окне на ПК.'
        note = str(data.get('note') or '').strip()[:300]
        if note:
            message += ' ' + note
        url = _safe_url(data.get('url'))
        update_target(jid, platform, status='done', progress=1, url=url, cancel=False, message=message)
        set_account(platform, target.get('where') or 'pc', state='ok', checkedAt=time.time(), message='',
                    **({'account': name} if name else {}))
        return finish(jid)


def agent_fail(jid, platform, data):
    with LOCK:
        job, target = _running_target(jid, platform)
        if target['status'] != 'running':
            return job
        reason = data.get('reason') or ''
        message = str(data.get('message') or '').strip()[:600] or 'Публикация не удалась'
        patch = {'status': 'error', 'cancel': False}
        if reason == 'cancelled':
            patch.update(status='cancelled', message='Отменено')
        elif reason == 'login':
            if target.get('where') == 'server':
                patch['message'] = (f'{CHANNEL_NAMES[platform]}: сессия на сервере истекла — войдите на ПК, нажмите '
                                    '«Перенести на сервер», затем «Повторить»')
                set_account(platform, 'server', state='expired', checkedAt=time.time(),
                            message='Сессия на сервере истекла — перенесите её с ПК заново')
            else:
                patch['message'] = f'{CHANNEL_NAMES[platform]}: сессия истекла — нажмите «Войти», затем «Повторить»'
                set_account(platform, state='expired', checkedAt=time.time(), message='Сессия истекла — войдите заново')
        else:
            site = NAMES[platform_of(platform)]
            patch['message'] = message if message.startswith(site) else f'{CHANNEL_NAMES[platform]}: {message}'
        shot = data.get('screenshot')
        if isinstance(shot, str) and shot:
            try:
                raw = base64.b64decode(shot, validate=True)
            except (binascii.Error, ValueError):
                raw = b''
            if raw[:3] == b'\xff\xd8\xff' and len(raw) <= SCREENSHOT_LIMIT:
                (job_dir(jid) / f'{platform}.jpg').write_bytes(raw)
                patch['screenshot'] = True
        update_target(jid, platform, **patch)
        return finish(jid)


def screenshot_path(sid, jid, platform):
    job = read_job(jid)
    path = job_dir(jid) / f'{platform}.jpg'
    if job['storyId'] != int(sid) or platform not in CHANNELS or not path.is_file():
        raise FileNotFoundError(jid)
    return path


def remove_files(jid):
    folder = job_dir(jid)
    for name in ('source.mp4',):
        (folder / name).unlink(missing_ok=True)


def finish(jid):
    with LOCK:
        job = read_job(jid)
        job['status'] = overall(job)
        if job['status'] != 'running':
            job['finishedAt'] = time.time()
            if job['status'] == 'done':
                remove_files(jid)  # видео на сервере не хранится
                job['filesRemoved'] = True
        write_job(job)
        return job


def cancel(sid, jid):
    with LOCK:
        job = read_job(jid)
        if job['storyId'] != int(sid):
            raise FileNotFoundError(jid)
        for target in job['targets'].values():
            if target['status'] == 'waiting':
                target.update(status='cancelled', message='Отменено')
            elif target['status'] == 'running':
                target.update(cancel=True, message='Отменяем — агент остановится через пару секунд…')
        job['updatedAt'] = time.time()
        write_job(job)
        return finish(jid)


def retry(sid, jid):
    with LOCK:
        job = read_job(jid)
        if job['storyId'] != int(sid):
            raise FileNotFoundError(jid)
        if job['status'] == 'running':
            raise ValueError('Публикация ещё идёт')
        failed = [p for p, t in job['targets'].items() if t['status'] in ('error', 'cancelled')]
        if not failed:
            raise ValueError('Повторять нечего')
        if job['source']['kind'] != 'pc' and (job.get('filesRemoved') or not (job_dir(jid) / 'source.mp4').is_file()):
            raise ValueError('Файл ролика уже удалён с сервера — выберите ролик заново')
        for platform in failed:
            where = job['targets'][platform].get('where') or 'pc'
            if account(platform, where)['state'] != 'ok':
                raise ValueError(f'Сначала войдите в {CHANNEL_NAMES[platform]}, затем нажмите «Повторить»' if where == 'pc'
                                 else f'{CHANNEL_NAMES[platform]}: перенесите сессию на сервер, затем нажмите «Повторить»')
        now = time.time()
        for platform in failed:
            job['targets'][platform].update(status='waiting', progress=0,
                                            message='Ждём браузер сервера…' if job['targets'][platform].get('where') == 'server' else 'Ждём компьютер…',
                                            waitingSince=now, cancel=False, screenshot=False)
            (job_dir(jid) / f'{platform}.jpg').unlink(missing_ok=True)
        job['status'] = 'running'
        job['updatedAt'] = now
        job.pop('finishedAt', None)
        write_job(job)
        return job


def list_jobs(sid, part=None, limit=10):
    expire()
    jobs = [j for j in all_jobs() if j.get('storyId') == int(sid) and (part is None or j.get('part') == int(part))]
    return sorted(jobs, key=lambda j: j.get('createdAt') or 0, reverse=True)[:limit]


def get_job(sid, jid):
    expire()
    job = read_job(jid)
    if job['storyId'] != int(sid):
        raise FileNotFoundError(jid)
    return job


def restore():
    """После перезапуска сервера задания не теряются: агент продолжает отчитываться, а зависшие истекают."""
    expire()
    prune()


def prune(now=None):
    now = now or time.time()
    removed = 0
    if uploads_dir().exists():
        for path in uploads_dir().iterdir():
            if path.is_file() and now - path.stat().st_mtime > UPLOAD_KEEP:
                path.unlink(missing_ok=True)
                removed += 1
    with LOCK:
        for job in all_jobs():
            if job.get('status') == 'running' or job.get('filesRemoved'):
                continue
            if now - (job.get('finishedAt') or job.get('updatedAt') or now) > RETRY_KEEP:
                remove_files(job['id'])
                job['filesRemoved'] = True
                write_job(job)
                removed += 1
    return removed


def start_pruner(interval=600):
    def loop():
        while True:
            time.sleep(interval)
            try:
                expire()
                prune()
            except Exception as error:  # noqa: BLE001 — уборка не должна ронять сервер
                print('[publish] prune failed:', error, flush=True)
    threading.Thread(target=loop, name='publish-pruner', daemon=True).start()
