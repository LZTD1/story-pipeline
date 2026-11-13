"""Браузер на сервере: публикация и прогрев, когда ПК выключен.

Сессию аккаунта один раз переносит агент с ПК (кнопка «Перенести на сервер»): cookies и localStorage
профиля ПК → server/publish/server-sessions/<аккаунт>.json → при первом запуске импортируются в профиль
браузера сервера server/publish/server-profiles/<аккаунт>. Дальше этот поток берёт задания «на сервере»
(проверка сессии, публикация, прогрев) по одному и выполняет их тем же кодом, что и агент на ПК
(publish_agent), отчитываясь напрямую в publish / warmup — без HTTP и ключа агента.

Перед каждым заданием проверяется браузер (browser_runtime.ensure): если Playwright или Chromium не
установлены — ставятся автоматически, а если не получилось, задание завершается понятной ошибкой с
командами. При настроенном Telegram капча TikTok ожидает ручного прохождения по одноразовой ссылке
на этом сервере. Без настройки остаётся подсказка выполнить действие на ПК (config['unattended'])."""
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
import urllib.error

import browser_runtime
import publish
import warmup
import captcha_service

NAME = 'Сервер'
STATE = {'busy': None, 'since': 0, 'last': None, 'display': None}
LOCK = threading.Lock()
_xvfb = None


class LocalApi:
    """То же API, что агент на ПК вызывает по HTTP, но прямо в процессе сервера."""
    server, key = 'local', ''

    def json(self, method, path, body, timeout=20):
        """Те же ответы, что у HTTP-маршрутов агента: «задание уже не актуально» — это 404, а не сбой сети.
        Иначе отчёты (publish_agent.Reporter) не увидели бы отмену и повторяли бы итог, которого никто не ждёт."""
        try:
            return self._route(path, body if isinstance(body, dict) else {})
        except (FileNotFoundError, ValueError) as error:
            raise urllib.error.HTTPError(path, 404, str(error) or 'Задание уже не актуально', None, None) from error

    def _route(self, path, body):
        command = re.fullmatch(r'/api/agent/publish/command/([a-f0-9]{16})', path)
        if command:
            return publish.command_report(command[1], body)
        action = re.fullmatch(r'/api/agent/publish/([a-f0-9]{24})/(youtube2?|tiktok2?)/(progress|done|fail)', path)
        if action:
            jid, channel, name = action.groups()
            handler = {'progress': publish.agent_progress, 'done': publish.agent_done, 'fail': publish.agent_fail}[name]
            return handler(jid, channel, body)
        heat = re.fullmatch(r'/api/agent/warmup/([a-f0-9]{24})/(progress|done|fail)', path)
        if heat:
            if heat[2] == 'progress':
                return warmup.progress(heat[1], body)
            return warmup.finish(heat[1], body, failed=heat[2] == 'fail')
        raise ValueError(f'Неизвестный адрес отчёта: {path}')

    def call(self, method, path, timeout=20):
        raise ValueError('Браузеру сервера скачивание не нужно: файлы уже на сервере')


def display():
    """Виртуальный экран Xvfb, если он установлен: браузер сервера работает «с окном», как на ПК.
    Без Xvfb — режим без окна (headless)."""
    global _xvfb
    if os.name != 'posix' or os.environ.get('DISPLAY') or os.environ.get('STORY_SERVER_HEADLESS') == '1':
        return os.environ.get('DISPLAY')
    if _xvfb and _xvfb.poll() is None:
        return STATE['display']
    binary = shutil.which('Xvfb')
    if not binary:
        return None
    for number in range(93, 110):
        if os.path.exists(f'/tmp/.X{number}-lock'):
            continue
        try:
            _xvfb = subprocess.Popen([binary, f':{number}', '-screen', '0', '1440x900x24', '-nolisten', 'tcp'],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return None
        time.sleep(1)
        if _xvfb.poll() is None:
            STATE['display'] = f':{number}'
            return STATE['display']
    return None


def config(runtime):
    """Настройки браузера сервера для publish_agent: свой профиль, импорт сессий с ПК, без человека у окна."""
    pending = {path.stem: str(path) for path in publish.server_sessions_dir().glob('*.json')} \
        if publish.server_sessions_dir().exists() else {}
    browser = os.environ.get('STORY_CHROMIUM') or runtime.get('chrome') or runtime.get('chromium') or ''
    screen = display()
    args = ['--disable-dev-shm-usage', *os.environ.get('STORY_BROWSER_ARGS', '').split()]
    if hasattr(os, 'geteuid') and os.geteuid() == 0 and '--no-sandbox' not in args:
        args.append('--no-sandbox')  # Chromium не запускается от root без этого флага
    out = {'profiles': str(publish.server_profiles_dir()), 'browser': browser, 'browserArgs': args,
           'publishHeadless': not screen, 'unattended': True, 'importStates': pending}
    if captcha_service.enabled():
        port = captcha_service.free_port()
        args.extend(['--remote-debugging-address=127.0.0.1', f'--remote-debugging-port={port}'])
        out.update(captchaHandler=captcha_service.handle, captchaCdp=f'http://127.0.0.1:{port}')
    if screen and not os.environ.get('DISPLAY'):
        out['browserEnv'] = {'DISPLAY': screen}
    return out


def run(task):
    """Одно задание в браузере сервера. Любая ошибка — в отчёт задания, поток не падает."""
    import publish_agent
    api = LocalApi()
    with LOCK:
        STATE.update(busy=task.get('kind'), since=time.time())
    try:
        try:
            runtime = browser_runtime.ensure(want_chrome=task.get('kind') == 'warmup',
                                             log=lambda text: print(f'[server browser] {text}', flush=True))
        except browser_runtime.DependencyMissing as error:
            publish_agent.refuse(api, task, 'На сервере не готов браузер: ' + error.text())
            return
        publish_agent.handle(api, task, config(runtime))
    except Exception as error:  # noqa: BLE001
        traceback.print_exc()
        publish_agent.refuse(api, task, f'Браузер сервера: {type(error).__name__}: {str(error)[:300]}')
    finally:
        with LOCK:
            STATE.update(busy=None, last=time.time())


def step():
    """Взять и выполнить одно задание «на сервере». True — задание было."""
    task = publish.claim(NAME, where='server')
    if not task:
        return False
    run(task)
    return True


def status():
    with LOCK:
        state = dict(STATE)
    return {'busy': state['busy'], 'since': state['since'], 'display': bool(state['display'] or os.environ.get('DISPLAY')),
            'browser': browser_runtime.summary()}


def start(interval=3):
    def loop():
        while True:
            try:
                if not step():
                    time.sleep(interval)
            except Exception as error:  # noqa: BLE001 — поток не должен умирать
                print(f'server browser: {type(error).__name__}: {error}', flush=True)
                time.sleep(interval)
    threading.Thread(target=loop, daemon=True, name='server-browser').start()
