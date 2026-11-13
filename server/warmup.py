"""Прогрев TikTok-аккаунтов: агент на ПК листает ленту «Для вас» как обычный зритель.

Сервер хранит настройки каждого аккаунта (вкл/выкл, автоотключение, расписание, правила просмотра)
и сеансы прогрева в server/publish/warmup.json. Агент забирает сеанс тем же heartbeat, что и
публикации (publish.claim), каждые несколько секунд отчитывается и останавливается, когда:
вышло время (автоотключение), прогрев выключили или нажали «Остановить», либо ждёт публикация —
она важнее прогрева. Расписание: 1–3 времени в сутки в часовом поясе пользователя; сеанс,
который ПК так и не взял за QUEUE_WAIT, помечается пропущенным.

Правила просмотра (агент, publish_agent.plan_watch): ролик пропускается сразу, досматривается
до середины, целиком или до середины плюс случайная часть второй половины. Часть роликов,
досмотренных дальше середины, получает лайк, часть — комментарий и лайк. Комментарий — ссылка
на текущее видео."""
import json
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import publish

CHANNELS = ('tiktok', 'tiktok2')
NAMES = {'tiktok': 'TikTok 1', 'tiktok2': 'TikTok 2'}
LOCK = threading.RLock()
ACTIVE = ('queued', 'running')
FINISHED = ('done', 'stopped', 'error', 'missed')
MIN_MINUTES, MAX_MINUTES = 5, 240
MAX_TIMES = 3
SLOT_WINDOW = 10 * 60   # сеанс по расписанию запускается в течение 10 минут после назначенного времени
QUEUE_WAIT = 2 * 3600   # столько сеанс ждёт ПК (ПК не в сети или занят), потом — «пропущен»
LEASE = 120             # агент отчитывается каждые 5 с; молчание дольше — ПК пропал
GRACE = 120             # после автоотключения агенту даётся время закончить ролик и отчитаться
KEEP_SESSIONS = 40
LIMITS = {'likes': 60, 'comments': 10, 'maxWatch': 240}  # предохранители на один сеанс
RULE_KEYS = ('skip', 'half', 'full', 'halfPlus', 'like', 'comment')
DEFAULT_RULES = {'skip': 30, 'half': 25, 'full': 25, 'halfPlus': 20, 'like': 40, 'comment': 15}
STAT_KEYS = ('videos', 'skip', 'half', 'full', 'halfPlus', 'likes', 'comments', 'watchedSeconds')


def defaults():
    return {'enabled': False, 'duration': 30, 'maxVideoDuration': 30, 'timezone': 'UTC', 'where': 'pc',
            'schedule': {'enabled': False, 'times': ['10:00', '19:00'], 'duration': 20},
            'rules': dict(DEFAULT_RULES)}


def path():
    return publish.FOLDER / 'warmup.json'


def _load():
    try:
        data = json.loads(path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    accounts = data.get('accounts') if isinstance(data.get('accounts'), dict) else {}
    out = {'accounts': {}, 'sessions': [s for s in data.get('sessions') or [] if isinstance(s, dict) and s.get('channel') in CHANNELS]}
    for channel in CHANNELS:
        try:
            out['accounts'][channel] = normalize(accounts.get(channel) or {}, defaults())
        except ValueError:
            out['accounts'][channel] = defaults()
    return out


def _save(data):
    data['sessions'] = data['sessions'][-KEEP_SESSIONS:]
    publish._atomic_write(path(), data)


def _minutes(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or not MIN_MINUTES <= value <= MAX_MINUTES:
        raise ValueError(f'{label}: целое число минут от {MIN_MINUTES} до {MAX_MINUTES}')
    return int(value)


def _zone(name):
    try:
        return ZoneInfo(str(name or 'UTC'))
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return ZoneInfo('UTC')


def normalize(patch, base):
    """Проверенные настройки аккаунта: base + patch. ValueError — понятный текст ошибки."""
    out = json.loads(json.dumps(base))
    if not isinstance(patch, dict):
        raise ValueError('Некорректные настройки прогрева')
    if 'enabled' in patch:
        out['enabled'] = bool(patch['enabled'])
    if 'where' in patch:
        # Где листать ленту: браузер ПК (агент) или браузер сервера (сессия перенесена с ПК).
        if patch['where'] not in ('pc', 'server'):
            raise ValueError('Выберите, где прогревать: ПК или сервер')
        out['where'] = patch['where']
    if 'duration' in patch:
        out['duration'] = _minutes(patch['duration'], 'Автоотключение')
    if 'maxVideoDuration' in patch:
        value = patch['maxVideoDuration']
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 3600 or value != int(value):
            raise ValueError('Максимальная длительность ролика: целое число секунд от 1 до 3600')
        out['maxVideoDuration'] = int(value)
    if 'timezone' in patch:
        zone = str(patch['timezone'] or 'UTC')[:64]
        out['timezone'] = zone if _zone(zone).key == zone else 'UTC'
    schedule = patch.get('schedule')
    if schedule is not None:
        if not isinstance(schedule, dict):
            raise ValueError('Некорректное расписание')
        current = out['schedule']
        if 'enabled' in schedule:
            current['enabled'] = bool(schedule['enabled'])
        if 'duration' in schedule:
            current['duration'] = _minutes(schedule['duration'], 'Длительность сеанса по расписанию')
        if 'times' in schedule:
            times = schedule['times']
            if not isinstance(times, list) or not 1 <= len(times) <= MAX_TIMES:
                raise ValueError(f'Расписание: от 1 до {MAX_TIMES} запусков в сутки')
            clean = []
            for value in times:
                match = re.fullmatch(r'([01]?\d|2[0-3]):([0-5]\d)', str(value).strip())
                if not match:
                    raise ValueError(f'Расписание: время «{value}» — нужно ЧЧ:ММ')
                clean.append(f'{int(match[1]):02d}:{match[2]}')
            if len(set(clean)) != len(clean):
                raise ValueError('Расписание: одинаковое время указано дважды')
            current['times'] = sorted(clean)
    rules = patch.get('rules')
    if rules is not None:
        if not isinstance(rules, dict):
            raise ValueError('Некорректные правила просмотра')
        for key in RULE_KEYS:
            if key in rules:
                value = rules[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
                    raise ValueError('Правила просмотра: проценты от 0 до 100')
                out['rules'][key] = int(round(value))
    if not sum(out['rules'][k] for k in ('skip', 'half', 'full', 'halfPlus')):
        raise ValueError('Правила просмотра: хотя бы один вариант просмотра должен быть больше 0%')
    if out['rules']['like'] + out['rules']['comment'] > 100:
        raise ValueError('Лайк и «комментарий + лайк» вместе — не больше 100% роликов, досмотренных дальше середины')
    return out


def account_config(channel):
    with LOCK:
        return _load()['accounts'][channel]


def set_config(channel, patch):
    if channel not in CHANNELS:
        raise ValueError('Прогрев есть только у аккаунтов TikTok')
    with LOCK:
        data = _load()
        config = normalize(patch, data['accounts'][channel])
        data['accounts'][channel] = config
        if not config['enabled']:
            _stop(data, channel, 'Прогрев выключен')
        _save(data)
        return config


def active(data, channel):
    return next((s for s in data['sessions'] if s['channel'] == channel and s['status'] in ACTIVE), None)


def _stop(data, channel, reason):
    for session in data['sessions']:
        if session['channel'] != channel:
            continue
        if session['status'] == 'queued':
            session.update(status='stopped', finishedAt=time.time(), message=reason)
        elif session['status'] == 'running':
            session.update(stopRequested=True, stopReason=reason, message=f'{reason} — агент закончит ролик и остановится')


def _create(data, channel, trigger, minutes, now, slot=None):
    where = data['accounts'][channel].get('where') or 'pc'
    session = {'id': secrets.token_hex(12), 'channel': channel, 'trigger': trigger, 'slot': slot, 'status': 'queued',
               'where': where, 'createdAt': now, 'duration': minutes * 60,
               'message': 'Ждём браузер сервера…' if where == 'server' else 'Ждём компьютер…',
               'stats': {k: 0 for k in STAT_KEYS}, 'stopRequested': False}
    data['sessions'].append(session)
    return session


def start(channel, now=None):
    """«Запустить сейчас»: сеанс на время автоотключения."""
    if channel not in CHANNELS:
        raise ValueError('Прогрев есть только у аккаунтов TikTok')
    now = now or time.time()
    with LOCK:
        data = _load()
        config = data['accounts'][channel]
        if not config['enabled']:
            raise ValueError(f'{NAMES[channel]}: сначала включите автопрогрев')
        if active(data, channel):
            raise ValueError(f'{NAMES[channel]}: прогрев уже идёт')
        if not logged_in(config, channel):
            raise ValueError(login_hint(config, channel))
        session = _create(data, channel, 'manual', config['duration'], now)
        _save(data)
        return session


def logged_in(config, channel):
    return publish.account(channel, config.get('where') or 'pc')['state'] == 'ok'


def login_hint(config, channel):
    if (config.get('where') or 'pc') == 'server':
        return (f'{NAMES[channel]}: на сервере нет рабочей сессии — нажмите «Перенести на сервер» '
                '(здесь или в «Настройки» → «Аккаунты»; ПК должен быть включён один раз)')
    return f'Сначала войдите в {NAMES[channel]} в «Настройки» → «Аккаунты» — прогрев идёт в том же профиле браузера'


def stop(channel):
    if channel not in CHANNELS:
        raise ValueError('Прогрев есть только у аккаунтов TikTok')
    with LOCK:
        data = _load()
        _stop(data, channel, 'Остановлено вами')
        _save(data)
        return active(data, channel)


def slots(config, now):
    """Назначенные запуски: [(ключ «ГГГГ-ММ-ДД ЧЧ:ММ», время запуска в секундах)] на вчера, сегодня и завтра."""
    zone = _zone(config.get('timezone'))
    local = datetime.fromtimestamp(now, zone)
    out = []
    for shift in (-1, 0, 1):
        day = (local + timedelta(days=shift)).date()
        for value in config['schedule']['times']:
            hour, minute = map(int, value.split(':'))
            moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
            out.append((f'{day.isoformat()} {value}', moment.timestamp()))
    return sorted(out, key=lambda item: item[1])


def next_run(config, now):
    if not config['enabled'] or not config['schedule']['enabled']:
        return None
    return next((moment for _, moment in slots(config, now) if moment > now), None)


def tick(now=None):
    """Раз в 30 с: запуск сеансов по расписанию и уборка зависших. Возвращает созданные сеансы."""
    now = now or time.time()
    created = []
    with LOCK:
        data = _load()
        changed = False
        for session in data['sessions']:
            if session['status'] == 'queued' and now - session['createdAt'] > QUEUE_WAIT:
                session.update(status='missed', finishedAt=now,
                               message='Сервер так и не взял прогрев — проверьте «Браузер на сервере» в настройках'
                               if session.get('where') == 'server' else 'Компьютер так и не взял прогрев — он был не в сети или занят')
                changed = True
            elif session['status'] == 'running' and now - (session.get('leaseAt') or now) > LEASE:
                session.update(status='error', finishedAt=now,
                               message='Браузер сервера перестал отвечать во время прогрева (сервер могли перезапустить)'
                               if session.get('where') == 'server' else 'Компьютер перестал отвечать во время прогрева')
                changed = True
            elif session['status'] == 'running' and now > (session.get('until') or now) + GRACE:
                session.update(status='done', finishedAt=now, message='Время прогрева вышло')
                changed = True
        for channel in CHANNELS:
            config = data['accounts'][channel]
            if not config['enabled'] or not config['schedule']['enabled'] or active(data, channel):
                continue
            done = {s.get('slot') for s in data['sessions'] if s['channel'] == channel and s.get('slot')}
            for key, moment in slots(config, now):
                if moment <= now < moment + SLOT_WINDOW and key not in done:
                    if not logged_in(config, channel):
                        session = _create(data, channel, 'schedule', config['schedule']['duration'], now, key)
                        session.update(status='missed', finishedAt=now, message=login_hint(config, channel))
                    else:
                        created.append(_create(data, channel, 'schedule', config['schedule']['duration'], now, key))
                    changed = True
                    break
        if changed:
            _save(data)
    return created


def claim(agent_name='ПК', now=None, where='pc'):
    """Сеанс для свободного агента на ПК или браузера сервера (после команд входа и публикаций)."""
    now = now or time.time()
    with LOCK:
        data = _load()
        session = next((s for s in data['sessions'] if s['status'] == 'queued' and (s.get('where') or 'pc') == where), None)
        if not session:
            return None
        config = data['accounts'][session['channel']]
        if not config['enabled']:
            session.update(status='stopped', finishedAt=now, message='Прогрев выключен')
            _save(data)
            return None
        session.update(status='running', startedAt=now, leaseAt=now, until=now + session['duration'], agent=agent_name,
                       rules=dict(config['rules']), limits={**LIMITS, 'maxVideoDuration': config['maxVideoDuration']},
                       message='Сервер открывает ленту TikTok' if where == 'server' else f'Компьютер «{agent_name}» открывает ленту TikTok')
        _save(data)
        return {'kind': 'warmup', 'id': session['id'], 'platform': 'tiktok', 'channel': session['channel'], 'where': where,
                'seconds': session['duration'], 'rules': dict(config['rules']), 'limits': dict(session['limits']),
                'account': publish.account(session['channel'], where).get('account') or ''}


def _running(sid):
    if not re.fullmatch(r'[a-f0-9]{24}', str(sid or '')):
        raise FileNotFoundError(sid)
    data = _load()
    session = next((s for s in data['sessions'] if s['id'] == sid), None)
    if not session:
        raise FileNotFoundError(sid)
    return data, session


def _stats(session, data):
    stats = data.get('stats') if isinstance(data.get('stats'), dict) else {}
    for key in STAT_KEYS:
        value = stats.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 10 ** 7:
            session['stats'][key] = round(float(value), 1) if key == 'watchedSeconds' else int(value)
    if isinstance(data.get('warnings'), list):
        session['warnings'] = list(dict.fromkeys(str(w)[:200] for w in data['warnings'][:5] if isinstance(w, str) and w.strip()))


def stop_reason(data, session, now):
    """Почему агенту пора остановиться (None — продолжать).

    Прогрев уступает только тому, что ждёт этот же браузер: сеанс на сервере не останавливается из-за
    публикации, которая ждёт ПК (сервер её всё равно не возьмёт), и наоборот."""
    if session.get('stopRequested'):
        return session.get('stopReason') or 'Остановлено'
    if not data['accounts'][session['channel']]['enabled']:
        return 'Прогрев выключен'
    if now >= (session.get('until') or now):
        return 'Время вышло (автоотключение)'
    where = session.get('where') or 'pc'
    place = 'браузер сервера' if where == 'server' else 'компьютер'
    if any(job.get('status') == 'running' and any(t.get('status') == 'waiting' and (t.get('where') or 'pc') == where
                                                  for t in job['targets'].values())
           for job in publish.all_jobs()):
        return f'Ждёт публикация — прогрев уступил ей {place}'
    # Вход, проверка или перенос сессии, которые вы запустили, тоже важнее: иначе команда ждала бы конца
    # сеанса и истекла («… не взял команду»), хотя браузер просто занят прогревом.
    if publish.waiting_command(where, now):
        return f'Ждёт вход или проверка аккаунта — прогрев уступил им {place}'
    return None


def progress(sid, data, now=None):
    now = now or time.time()
    with LOCK:
        store, session = _running(sid)
        if session['status'] != 'running':
            return {'cancel': True, 'status': session['status']}
        session['leaseAt'] = now
        _stats(session, data)
        if data.get('message'):
            session['message'] = str(data['message'])[:300]
        url = str(data.get('url') or '')
        if re.fullmatch(r'https://www\.tiktok\.com/@[\w.-]+/video/\d+', url):
            session['current'] = url
        reason = stop_reason(store, session, now)
        _save(store)
        return {'cancel': bool(reason), 'reason': reason, 'status': 'running', 'until': session.get('until')}


def finish(sid, data, failed=False, now=None):
    now = now or time.time()
    with LOCK:
        store, session = _running(sid)
        if session['status'] not in ACTIVE:
            return session
        _stats(session, data)
        message = str(data.get('message') or '').strip()[:400]
        stats = session['stats']
        summary = f'Роликов: {stats["videos"]}, лайков: {stats["likes"]}, комментариев: {stats["comments"]}'
        if failed:
            session.update(status='error', message=message or 'Прогрев прервался')
            if data.get('reason') == 'login':
                where = session.get('where') or 'pc'
                session['message'] = (f'{NAMES[session["channel"]]}: сессия на сервере истекла — войдите на ПК и нажмите «Перенести на сервер»'
                                      if where == 'server' else f'{NAMES[session["channel"]]}: сессия истекла — войдите заново в «Настройки» → «Аккаунты»')
                publish.set_account(session['channel'], where, state='expired', checkedAt=now,
                                    message='Сессия истекла — ' + ('перенесите её с ПК заново' if where == 'server' else 'войдите заново'))
        elif session.get('stopRequested'):
            session.update(status='stopped', message=f'{session.get("stopReason") or "Остановлено"}. {summary}')
        else:
            reason = str(data.get('reason') or '').strip()[:200]
            session.update(status='done', message=f'{reason + ". " if reason else ""}{summary}')
        if session.get('warnings'):
            session['message'] += '. Не все действия выполнены: ' + '; '.join(session['warnings'])
        session['finishedAt'] = now
        _save(store)
        return session


def status(agent=None, now=None):
    now = now or time.time()
    tick(now)
    with LOCK:
        data = _load()
    accounts = publish.status(agent or {}, now)
    out = {'channels': list(CHANNELS), 'limits': dict(LIMITS), 'agent': accounts['agent'], 'accounts': {}}
    for channel in CHANNELS:
        config = data['accounts'][channel]
        sessions = [s for s in data['sessions'] if s['channel'] == channel]
        out['accounts'][channel] = {
            'name': NAMES[channel], 'login': {k: accounts[channel].get(k) for k in ('state', 'account', 'message')},
            'serverLogin': {k: accounts[channel]['server'].get(k) for k in ('state', 'account', 'message', 'command')},
            'pcCommand': accounts[channel].get('command'),
            'config': config, 'active': active(data, channel), 'sessions': sessions[-6:][::-1],
            'nextRun': next_run(config, now)}
    return out


def start_scheduler(interval=30):
    def loop():
        while True:
            try:
                tick()
            except Exception as error:  # noqa: BLE001 — планировщик не должен падать
                print(f'warmup scheduler: {type(error).__name__}: {error}', flush=True)
            time.sleep(interval)
    threading.Thread(target=loop, daemon=True, name='warmup-scheduler').start()
