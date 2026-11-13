"""One-use manual captcha pages on this application; Telegram contains the page URL only."""
import atexit
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
TIMEOUT = 300
_settings = lambda: {}
_lock = threading.Lock()
_tickets = {}
_completed = {}
ROUTE = re.compile(r'/captcha/([a-f0-9]{64})(/state|/input|/refresh|/)?')


def configure(settings):
    global _settings
    _settings = settings


def validate(patch):
    """Validate only supplied values. A blank bot token preserves the saved secret."""
    for field in ('telegramBotToken', 'telegramUserId', 'captchaPublicUrl'):
        if field not in patch:
            continue
        if not isinstance(patch[field], (str, int)) or isinstance(patch[field], bool):
            raise ValueError('Настройки Telegram должны быть текстом')
        patch[field] = str(patch[field]).strip()
    token = patch.get('telegramBotToken')
    if token and not re.fullmatch(r'\d{5,20}:[A-Za-z0-9_-]{20,100}', token):
        raise ValueError('Неверный формат токена Telegram-бота')
    uid = patch.get('telegramUserId')
    if uid and not re.fullmatch(r'-?[1-9]\d{0,19}', uid):
        raise ValueError('Telegram User ID / Chat ID должен быть числом')
    if patch.get('captchaPublicUrl'):
        try:
            u = urlsplit(patch['captchaPublicUrl'])
            valid = u.scheme in ('http', 'https') and u.hostname and u.port != 0 and not (
                u.username or u.password or u.query or u.fragment or u.path.strip('/') or
                any(c.isspace() for c in patch['captchaPublicUrl']))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('Публичный адрес: http(s)://домен или http://IP:порт, без пути и параметров')
        patch['captchaPublicUrl'] = patch['captchaPublicUrl'].rstrip('/')


def enabled():
    settings = _settings()
    return bool(settings.get('telegramBotToken') and settings.get('telegramUserId') and settings.get('captchaPublicUrl'))


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def send(settings, text, link=None):
    token, uid = settings.get('telegramBotToken'), settings.get('telegramUserId')
    if not token or not uid:
        raise ValueError('Сохраните токен бота и Telegram User ID в настройках')
    body = {'chat_id': uid, 'text': text, 'disable_web_page_preview': True}
    if link:
        body['reply_markup'] = {'inline_keyboard': [[{'text': 'Пройти каптчу', 'url': link}]]}
    request = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage',
                                     data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            result = json.load(response)
        if not result.get('ok'):
            raise ValueError('Telegram не подтвердил доставку сообщения')
    except urllib.error.HTTPError as error:
        # HTTPError includes the bot token in its URL: never propagate or log it.
        raise ValueError(f'Telegram вернул HTTP {error.code}. Проверьте токен, ID и нажмите /start у бота') from None
    except (OSError, ValueError) as error:
        if isinstance(error, ValueError) and str(error) == 'Telegram не подтвердил доставку сообщения':
            raise
        raise ValueError('Не удалось связаться с Telegram') from None


class Ticket:
    def __init__(self, cdp, origin):
        self.token = secrets.token_hex(32)
        self.expires = time.monotonic() + TIMEOUT
        self.port = free_port()
        self.folder = tempfile.TemporaryDirectory(prefix='story-captcha-')
        self.process = None
        path = Path(self.folder.name) / 'path'
        path.write_text('/' + self.token, encoding='utf8')
        path.chmod(0o600)
        node = shutil.which('node')
        if not node:
            self.folder.cleanup()
            raise ValueError('Для страницы ручной капчи нужен Node.js 22 или новее на сервере')
        env = {**os.environ, 'CAPTCHA_PATH_FILE': str(path), 'CAPTCHA_PORT': str(self.port),
               'CAPTCHA_CDP': cdp, 'CAPTCHA_ORIGIN': origin, 'CAPTCHA_TTL_SECONDS': str(TIMEOUT)}
        try:
            self.process = subprocess.Popen([node, str(HERE / 'tiktok_captcha_relay.mjs')], env=env,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            end = time.monotonic() + 8
            while time.monotonic() < end:
                if self.process.poll() is not None:
                    raise ValueError('Не удалось запустить страницу капчи (нужен Node.js 22+)')
                try:
                    with urllib.request.urlopen(self.url(), timeout=.5) as response:
                        if response.status == 200:
                            return
                except OSError:
                    time.sleep(.05)
            raise ValueError('Страница капчи не запустилась вовремя')
        except Exception:
            self.close()
            raise

    def url(self, suffix=''):
        return f'http://127.0.0.1:{self.port}/{self.token}{suffix}'

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self.folder.cleanup()


def handle(run):
    """Called on the browser's own thread. Node uses CDP, never Playwright across threads."""
    if run.platform != 'tiktok' or not enabled():
        return False
    run.captcha_handoff_attempted = True
    from publish_agent import Fail
    settings = _settings()
    try:
        ticket = Ticket(run.browser.config['captchaCdp'], settings['captchaPublicUrl'])
    except (OSError, ValueError, KeyError) as error:
        raise Fail('Не удалось открыть ручную капчу: ' + str(error)) from None
    link = settings['captchaPublicUrl'] + '/captcha/' + ticket.token
    with _lock:
        _tickets[ticket.token] = ticket
    try:
        profile = run.browser.profile
        run.say(f'Нужно пройти каптчу TikTok ({profile}). Ожидаем до 5 минут: {link}')
        try:
            send(settings, f'Нужно пройти каптчу TikTok ({profile}).\nОткройте ссылку и нажмите «Проверить» после совмещения картинки.\n'
                           f'Ссылка действует до 5 минут, пока задание ожидает проверки.\n{link}', link)
        except ValueError as error:
            run.say(f'Уведомление о капче не доставлено: {error}. Страница проверки: {link}')
        while run.find('captcha'):
            run.check()
            if time.monotonic() >= ticket.expires:
                raise Fail('Капчу не прошли за 5 минут; временная ссылка закрыта')
            if ticket.process.poll() is not None:
                raise Fail('Страница ручной капчи остановилась; повторите задание')
            run.page.wait_for_timeout(250)
        run.say('Окно капчи закрылось; продолжаем задание и проверяем результат действий')
        # Let the helper finish the user's touchEnd HTTP response before stopping it.
        run.page.wait_for_timeout(500)
        with _lock:
            current = time.monotonic()
            for old in list(_completed):
                if _completed[old] < current or len(_completed) >= 256:
                    _completed.pop(old, None)
            _completed[ticket.token] = current + 60
        return True
    finally:
        with _lock:
            _tickets.pop(ticket.token, None)
        ticket.close()


def proxy(token, suffix, method='GET', body=None, origin=None):
    """Restricted proxy to the live helper; arbitrary browser endpoints are never exposed."""
    with _lock:
        ticket = _tickets.get(token)
        completed = _completed.get(token, 0) > time.monotonic()
    if not ticket or time.monotonic() >= ticket.expires:
        if completed and method == 'GET' and suffix.split('?')[0] == '/state':
            return 200, 'application/json', b'{"active":false,"completed":true}'
        return 410, 'application/json', json.dumps({'error': 'Ссылка на капчу истекла или задание уже завершено'}, ensure_ascii=False).encode()
    headers = {'Content-Type': 'application/json'}
    if origin:
        headers['Origin'] = origin
    request = urllib.request.Request(ticket.url(suffix), data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            return response.status, response.headers.get('Content-Type', 'application/json'), response.read(5_000_000)
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get('Content-Type', 'application/json'), error.read(4096)
    except OSError:
        return 410, 'application/json', json.dumps({'error': 'Сеанс ручной проверки завершён'}, ensure_ascii=False).encode()


@atexit.register
def close_all():
    with _lock:
        tickets = list(_tickets.values())
        _tickets.clear()
    for ticket in tickets:
        ticket.close()
