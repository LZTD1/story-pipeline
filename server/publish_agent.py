"""Story Studio — публикация в YouTube Shorts и TikTok через браузер на этом ПК.

Модуль агента (его вызывает render_agent.py). Работает как «приложение через веб»:
- «Войти» — открывает обычное окно Chrome с отдельным профилем (profiles/youtube, profiles/tiktok) и
  страницей входа самой площадки. Автоматизации в этом окне нет: вы вводите пароль, код из SMS,
  проходите капчу сами — и закрываете окно. Сессия (cookies) остаётся в профиле на ПК.
- «Проверить» и каждая публикация — открывают тот же профиль через Playwright и сначала проверяют,
  что сессия жива (нет переадресации на вход). Истекла — сервер узнаёт «войдите заново».
- Публикация идёт в видимом окне YouTube Studio / TikTok Studio, как если бы вы загружали сами.
  Режим «проверю сам» заполняет всё и ждёт, пока вы нажмёте «Опубликовать».
Сайты меняют верстку: все селекторы собраны в SELECTORS, их можно переопределить файлом
selectors.json рядом с агентом, не дожидаясь обновления.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shorts  # noqa: E402

NAMES = {'youtube': 'YouTube', 'tiktok': 'TikTok'}
H = 'https:' + '//'
SITES = {
    'youtube': {
        'login': H + 'accounts.google.com/ServiceLogin?service=youtube&continue=' + urllib.parse.quote(H + 'studio.youtube.com/', safe=''),
        'check': H + 'studio.youtube.com/',
        'upload': H + 'www.youtube.com/upload',
        'loginMarks': ['accounts.google.com', '/ServiceLogin', '/signin'],
        'consentMarks': ['consent.youtube.com', 'consent.google.com'],
    },
    'tiktok': {
        'login': H + 'www.tiktok.com/login',
        'check': H + 'www.tiktok.com/tiktokstudio/upload?from=webapp',
        'upload': H + 'www.tiktok.com/tiktokstudio/upload?from=webapp',
        'account': H + 'www.tiktok.com/passport/web/account/info/',
        'loginMarks': ['/login'],
        'consentMarks': [],
    },
}
SELECTORS = {
    'youtube': {
        'channel': ['#entity-name', 'ytcp-entity-name #entity-name', '#channel-title'],
        'noChannel': ['ytcp-create-channel-dialog', '#create-channel-button'],
        'fileInput': ['input[type="file"]'],
        'title': ['#title-textarea #textbox'],
        'description': ['#description-textarea #textbox'],
        'kidsNo': ['tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]'],
        'kidsYes': ['tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_MFK"]'],
        'alteredNo': ['tp-yt-paper-radio-button[name="VIDEO_HAS_ALTERED_CONTENT_NO"]'],
        'next': ['#next-button'],
        'privacy': ['tp-yt-paper-radio-button[name="{value}"]'],
        'done': ['#done-button'],
        'progress': ['ytcp-video-upload-progress .progress-label', '.progress-label'],
        'error': ['ytcp-uploads-dialog .error-short', 'ytcp-uploads-dialog #error-message'],
        'link': ['ytcp-video-info a', 'a.ytcp-video-info'],
        'dialog': ['ytcp-uploads-dialog'],
        'published': ['ytcp-video-share-dialog', 'ytcp-uploads-still-processing-dialog'],
        'close': ['ytcp-video-share-dialog #close-button', 'ytcp-uploads-still-processing-dialog #close-button', '#close-button'],
    },
    'tiktok': {
        'fileInput': ['input[type="file"][accept*="video"]', 'input[type="file"]'],
        'caption': ['.public-DraftEditor-content[contenteditable="true"]', 'div[contenteditable="true"]'],
        'post': ['button[data-e2e="post_video_button"]'],
        'confirm': ['div[role="dialog"] button:has-text("Post now")', 'div[role="dialog"] button:has-text("Опубликовать")',
                    'div[role="dialog"] button:has-text("Post")'],
        'privacyOpen': ['[data-e2e="video_visibility_container"] [role="combobox"]', '[data-e2e="video_visibility_container"] button',
                        '.view-auth-container [role="combobox"]'],
        'privacyOption': ['[role="option"]:has-text("{label}")', '[role="listbox"] :text-is("{label}")'],
        'privacyLabels': {'everyone': ['Everyone', 'Все'], 'friends': ['Friends', 'Друзья'], 'self': ['Only you', 'Только я', 'Только вы']},
        'more': ['[data-e2e="advanced_settings_container"] [role="button"]', 'div[role="button"]:has-text("Show more")',
                 'div[role="button"]:has-text("Показать больше")'],
        'aigc': ['[data-e2e="aigc_container"] [role="switch"]', '[data-e2e="aigc_container"] input[type="checkbox"]'],
        'aigcConfirm': ['div[role="dialog"] button:has-text("Turn on")', 'div[role="dialog"] button:has-text("Включить")'],
        'captcha': ['#captcha-verify-container', '.captcha_verify_container', '#captcha_container', '.captcha-verify-container'],
        'cookies': ['tiktok-cookie-banner button:has-text("Decline optional cookies")',
                    'tiktok-cookie-banner button:has-text("Отклонить необязательные")'],
        'success': ['[data-e2e="post_success"]', 'div:text-matches("(Your video (has been|is being) (posted|uploaded))|(Видео опубликовано)", "i")'],
        'successUrl': ['/tiktokstudio/content'],
        'link': ['a[href*="/video/"]'],
    },
}
YT_PRIVACY = {'private': 'PRIVATE', 'unlisted': 'UNLISTED', 'public': 'PUBLIC'}
SHORTS_URL = H + 'www.youtube.com/shorts/'
TIKTOK_URL = H + 'www.tiktok.com/@'
COMMON_ARGS = ['--no-first-run', '--no-default-browser-check', '--password-store=basic', '--use-mock-keychain',
               '--disable-backgrounding-occluded-windows', '--disable-renderer-backgrounding',
               '--disable-background-timer-throttling']
LOGIN_TIMEOUT = 20 * 60
UPLOAD_TIMEOUT = 90 * 60
MANUAL_TIMEOUT = 30 * 60
CAPTCHA_TIMEOUT = 5 * 60
SHOT_LIMIT = 1536 * 1024


def say(text):
    print(time.strftime('[%H:%M:%S] ') + text, flush=True)


class Fail(Exception):
    reason = ''
    screenshot = None


class LoginNeeded(Fail):
    reason = 'login'


class Cancelled(Fail):
    reason = 'cancelled'


def selectors(platform):
    """Селекторы площадки + переопределения из selectors.json (если сайт поменял верстку)."""
    merged = {key: (list(value) if isinstance(value, list) else value) for key, value in SELECTORS[platform].items()}
    try:
        custom = json.loads((HERE / 'selectors.json').read_text('utf-8')).get(platform) or {}
    except (OSError, ValueError, AttributeError):
        custom = {}
    for key, value in custom.items():
        merged[key] = value
    return merged


def as_list(value):
    return list(value) if isinstance(value, (list, tuple)) else [value]


def profile_dir(platform, config=None):
    base = Path((config or {}).get('profiles') or HERE / 'profiles')
    return base / platform


def browser_path(config):
    """Один и тот же браузер для входа и публикаций: Chrome из системы, иначе Chromium от Playwright."""
    if config.get('browser') and Path(config['browser']).exists():
        return str(config['browser'])
    candidates = []
    for env in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        if os.environ.get(env):
            candidates.append(Path(os.environ[env]) / 'Google' / 'Chrome' / 'Application' / 'chrome.exe')
    candidates.append(Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'))
    for name in ('google-chrome', 'google-chrome-stable'):
        if shutil.which(name):
            candidates.append(Path(shutil.which(name)))
    for path in candidates:
        if path.exists():
            return str(path)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        return p.chromium.executable_path


def extra_args(config):
    return [str(a) for a in config.get('browserArgs') or []]


def marks(url, values):
    return any(mark in (url or '') for mark in values)


# --------------------------------------------------------------------------- #
# Отчёты серверу
# --------------------------------------------------------------------------- #
class Reporter:
    """Фоновый пинг серверу: сервер видит, что ПК жив, а агент узнаёт об отмене."""

    def __init__(self, api, path, every):
        self.api, self.path, self.every = api, path, every
        self.state = {'message': '', 'progress': None}
        self.cancelled = False
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def body(self):
        with self.lock:
            return {k: v for k, v in self.state.items() if v is not None}

    def set(self, message=None, progress=None):
        with self.lock:
            if message is not None:
                self.state['message'] = message
            if progress is not None:
                self.state['progress'] = progress
        if message:
            say(message)

    def ping(self):
        try:
            reply = self.api.json('POST', self.path, self.body(), timeout=20)
            if reply.get('cancel'):
                self.cancelled = True
        except urllib.error.HTTPError as error:
            if error.code == 404:
                self.cancelled = True
        except (urllib.error.URLError, OSError, ValueError):
            pass

    def loop(self):
        while not self.closed.wait(self.every):
            self.ping()

    def close(self):
        self.closed.set()

    def post(self, path, body):
        for attempt in range(5):
            try:
                return self.api.json('POST', path, body, timeout=60)
            except urllib.error.HTTPError as error:
                if error.code in (400, 404, 409):
                    say(f'Сервер не принял отчёт: {error.msg}')
                    return None
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(3 * (attempt + 1))
        say('Не удалось отправить отчёт серверу')
        return None


# --------------------------------------------------------------------------- #
# Браузер с профилем площадки
# --------------------------------------------------------------------------- #
class Browser:
    def __init__(self, platform, config):
        self.platform, self.config = platform, config
        self.pw = self.ctx = self.page = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        profile = profile_dir(self.platform, self.config)
        profile.mkdir(parents=True, exist_ok=True)
        executable = browser_path(self.config)
        self.pw = sync_playwright().start()
        try:
            self.ctx = self.pw.chromium.launch_persistent_context(
                str(profile), executable_path=executable, headless=bool(self.config.get('publishHeadless')),
                no_viewport=True, ignore_default_args=['--enable-automation'],
                args=['--disable-blink-features=AutomationControlled', *COMMON_ARGS, *extra_args(self.config)])
        except Exception as error:
            self.pw.stop()
            text = str(error)
            if 'ProcessSingleton' in text or 'already in use' in text or 'SingletonLock' in text:
                raise Fail(f'Окно браузера {NAMES[self.platform]} ещё открыто на ПК — закройте его и повторите') from error
            raise
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(30000)
        return self

    def screenshot(self):
        try:
            if self.page and not self.page.is_closed():
                for quality in (60, 35):
                    data = self.page.screenshot(type='jpeg', quality=quality, timeout=10000)
                    if len(data) <= SHOT_LIMIT:
                        return base64.b64encode(data).decode('ascii')
        except Exception:  # noqa: BLE001 — скриншот необязателен
            pass
        return None

    def __exit__(self, *exc):
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.pw:
                self.pw.stop()
        except Exception:  # noqa: BLE001
            pass
        return False


class Run:
    """Шаги сценария: поиск элементов во всех фреймах, ожидания с проверкой отмены."""

    def __init__(self, browser, platform, reporter=None):
        self.browser, self.page, self.platform = browser, browser.page, platform
        self.S = selectors(platform)
        self.site = SITES[platform]
        self.reporter = reporter

    def say(self, message, progress=None):
        if self.reporter:
            self.reporter.set(message, progress)
        else:
            say(message)

    def check(self):
        if self.reporter and self.reporter.cancelled:
            raise Cancelled('Отменено')
        if self.page.is_closed():
            raise Fail('Окно браузера закрыли до конца публикации')

    def sleep(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.check()
            time.sleep(min(0.25, max(0.0, end - time.time())))

    def find(self, key, visible=True, **fmt):
        values = as_list(self.S.get(key, key) if isinstance(key, str) else key)
        for frame in list(self.page.frames):
            for selector in values:
                try:
                    locator = frame.locator(selector.format(**fmt) if fmt else selector)
                    count = locator.count()
                    for index in range(min(count, 6)):
                        item = locator.nth(index)
                        if not visible or item.is_visible():
                            return item
                except Exception:  # noqa: BLE001 — фрейм мог исчезнуть, селектор — не подойти
                    continue
        return None

    def wait(self, key, timeout, error, visible=True, **fmt):
        end = time.time() + timeout
        while True:
            self.check()
            item = self.find(key, visible=visible, **fmt)
            if item:
                return item
            if time.time() > end:
                raise Fail(error)
            self.guard()
            time.sleep(0.4)

    def text(self, key):
        item = self.find(key)
        try:
            return (item.inner_text(timeout=3000) if item else '').strip()
        except Exception:  # noqa: BLE001
            return ''

    def goto(self, url):
        self.check()
        try:
            self.page.goto(url, wait_until='domcontentloaded', timeout=90000)
        except Exception as error:  # noqa: BLE001
            raise Fail(f'Сайт {NAMES[self.platform]} не открылся: {str(error).splitlines()[0][:200]}') from error

    def guard(self):
        """Сессия пропала, баннер cookies (EU) или капча — проверяется в каждом ожидании."""
        url = self.page.url
        if marks(url, self.site['loginMarks']):
            raise LoginNeeded(f'{NAMES[self.platform]}: сессия истекла — войдите заново')
        if marks(url, self.site.get('consentMarks') or []):
            raise LoginNeeded('Google просит принять условия cookies — нажмите «Войти» и примите их в окне')
        banner = self.find('cookies') if 'cookies' in self.S else None
        if banner:
            try:
                banner.click(timeout=3000)
            except Exception:  # noqa: BLE001
                pass
        if 'captcha' in self.S and self.find('captcha'):
            self.say(f'{NAMES[self.platform]} показал проверку «я не робот» — пройдите её в окне браузера на ПК')
            end = time.time() + CAPTCHA_TIMEOUT
            while self.find('captcha'):
                self.check()
                if time.time() > end:
                    raise Fail('Проверку «я не робот» не прошли за 5 минут')
                time.sleep(1)

    def click(self, item):
        self.check()
        try:
            item.scroll_into_view_if_needed(timeout=5000)
        except Exception:  # noqa: BLE001
            pass
        item.click(timeout=15000)

    def type_into(self, item, text):
        """Поле contenteditable: очистить и вставить текст целиком (без Enter — иначе выберется подсказка хештега)."""
        self.click(item)
        keyboard = self.page.keyboard
        keyboard.press('ControlOrMeta+A')
        keyboard.press('Backspace')
        if text:
            keyboard.insert_text(text)
        self.sleep(0.3)
        probe = re.sub(r'\s+', ' ', text or '').strip()[:20]
        try:
            current = re.sub(r'\s+', ' ', item.inner_text(timeout=3000)).strip()
        except Exception:  # noqa: BLE001
            current = ''
        if probe and probe not in current:
            try:
                item.fill(text)
            except Exception:  # noqa: BLE001
                keyboard.press('ControlOrMeta+A')
                keyboard.press('Backspace')
                keyboard.type(text.replace('\n', ' '), delay=5)


ENABLED_JS = ("el => !el.matches(':disabled') && el.getAttribute('aria-disabled') !== 'true'"
              " && el.getAttribute('data-disabled') !== 'true'")


def enabled(item):
    # Сперва спрашиваем саму страницу: is_enabled() в некоторых версиях Playwright
    # падает на обычной <button> с неверной ошибкой про aria-readonly.
    try:
        return bool(item.evaluate(ENABLED_JS))
    except Exception:  # noqa: BLE001
        pass
    try:
        return item.is_enabled() and (item.get_attribute('aria-disabled') or 'false') != 'true' \
            and (item.get_attribute('data-disabled') or 'false') != 'true'
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- #
# Вход, проверка сессии, выход
# --------------------------------------------------------------------------- #
def tiktok_name(run):
    try:
        response = run.browser.ctx.request.get(run.site['account'], timeout=15000)
        user = (response.json() or {}).get('data') or {}
        name = user.get('username') or user.get('unique_id') or ''
        return '@' + name.lstrip('@') if name else ''
    except Exception:  # noqa: BLE001 — имя аккаунта необязательно
        return ''


def probe_session(run, timeout=45):
    """Имя аккаунта, если сессия жива. LoginNeeded — если площадка отправила на вход."""
    run.goto(run.site['check'])
    end = time.time() + timeout
    while time.time() < end:
        run.check()
        run.guard()
        if run.platform == 'youtube':
            if run.find('noChannel'):
                raise Fail('У аккаунта Google нет канала YouTube — создайте канал на youtube.com и нажмите «Проверить»')
            item = run.find('channel', visible=False)
            if item:
                try:
                    return (item.text_content(timeout=3000) or '').strip()
                except Exception:  # noqa: BLE001
                    return ''
        elif run.find('fileInput', visible=False):
            return tiktok_name(run)
        time.sleep(0.5)
    raise Fail(f'{NAMES[run.platform]} Studio не открылся за {timeout} с — нажмите «Проверить» ещё раз')


def check(platform, config, reporter=None):
    if not profile_dir(platform, config).exists():
        return {'state': 'none', 'message': 'На этом ПК ещё не входили — нажмите «Войти»'}
    try:
        with Browser(platform, config) as browser:
            name = probe_session(Run(browser, platform, reporter))
        return {'state': 'ok', 'account': name, 'message': ''}
    except LoginNeeded as error:
        return {'state': 'expired', 'message': str(error)}
    except Fail as error:
        return {'state': 'error', 'message': str(error)}
    except Exception as error:  # noqa: BLE001
        traceback.print_exc()
        return {'state': 'error', 'message': f'Не удалось запустить браузер: {str(error).splitlines()[0][:200] if str(error) else type(error).__name__}'}


def login(platform, config, reporter):
    """Обычное окно браузера без автоматизации: Google и TikTok не пускают в аккаунт «управляемый» браузер."""
    profile = profile_dir(platform, config)
    profile.mkdir(parents=True, exist_ok=True)
    executable = browser_path(config)
    reporter.set(f'Окно входа в {NAMES[platform]} открыто на компьютере — войдите в аккаунт и закройте окно браузера')
    process = subprocess.Popen([executable, f'--user-data-dir={profile}', *COMMON_ARGS, *extra_args(config), '--new-window',
                                SITES[platform]['login']], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + LOGIN_TIMEOUT
    while process.poll() is None:
        if time.time() > end:
            process.terminate()
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
            break
        time.sleep(1)
    time.sleep(2)  # браузер дописывает cookies на диск
    reporter.set('Окно закрыто — проверяем вход…')
    result = check(platform, config, reporter)
    if result['state'] == 'expired':
        result['message'] = 'Вход не завершён — нажмите «Войти» и закройте окно только после входа'
    return result


def logout(platform, config):
    profile = profile_dir(platform, config)
    for _ in range(5):
        try:
            if profile.exists():
                shutil.rmtree(profile)
            return {'state': 'none', 'message': 'Профиль браузера с сессией удалён с этого компьютера'}
        except OSError:
            time.sleep(2)
    return {'state': 'error', 'message': 'Не удалось удалить профиль — закройте окно браузера и нажмите «Выйти» ещё раз'}


# --------------------------------------------------------------------------- #
# Публикация
# --------------------------------------------------------------------------- #
def download(api, path, target, reporter, size=None):
    request = urllib.request.Request(api.server + path, headers={'Authorization': 'Bearer ' + api.key,
                                                                 'User-Agent': 'StoryStudioAgent/1'})
    done, last = 0, 0.0
    with urllib.request.urlopen(request, timeout=120) as response, open(target, 'wb') as file:
        size = size or int(response.headers.get('Content-Length') or 0)
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            file.write(chunk)
            done += len(chunk)
            if reporter.cancelled:
                raise Cancelled('Отменено')
            if size and time.time() - last > 2:
                reporter.set(f'Скачиваем ролик с сервера… {done * 100 // size}%', 0.01 + 0.07 * done / size)
                last = time.time()


def prepare(api, task, reporter, work):
    source = task['source']
    if source['kind'] == 'pc':
        path = Path(source.get('path') or '')
        if not path.is_file():
            raise Fail(f'Файл не найден на этом компьютере: {path} — его могли переместить. Выберите файл вручную')
    else:
        path = work / 'source.mp4'
        reporter.set('Скачиваем ролик с сервера…', 0.01)
        download(api, source['path'], path, reporter, source.get('size'))
    try:
        meta = shorts.probe_video(path)
    except ValueError as error:
        raise Fail(str(error)) from error
    if task['platform'] == 'youtube':
        limit = float(task.get('shortsMax') or shorts.SHORTS_MAX)
        trim = task.get('trim')
        if trim and meta['duration'] > float(trim['keep']):
            reporter.set(f'Обрезаем конец для YouTube Shorts: {shorts.clock(meta["duration"])} → {shorts.clock(trim["keep"])}', 0.09)
            output = work / 'youtube-shorts.mp4'
            try:
                meta = shorts.trim_end(path, output, float(trim['keep']), fade=trim.get('fade'), limit=limit)
            except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as error:
                raise Fail(f'Не удалось обрезать ролик: {error}') from error
            path = output
        elif meta['duration'] > limit + 0.05:
            raise Fail(f'Ролик длится {shorts.clock(meta["duration"])}, а YouTube Shorts принимает до {shorts.clock(limit)} — включите обрезку конца')
    return path, meta


def shorts_url(link):
    match = re.search(r'(?:youtu\.be/|/shorts/|[?&]v=)([\w-]{6,})', link or '')
    return SHORTS_URL + match.group(1) if match else None


def youtube_link(run):
    item = run.find('link', visible=False)
    try:
        return (item.get_attribute('href') or item.text_content() or '').strip() if item else ''
    except Exception:  # noqa: BLE001
        return ''


def youtube(run, task, path):
    run.say('Открываем YouTube Studio и проверяем сессию…', 0.1)
    run.goto(run.site['upload'])
    run.guard()
    field = run.wait('fileInput', 90, 'Не нашли поле загрузки в YouTube Studio', visible=False)
    run.say('Сессия YouTube действительна — загружаем ролик…', 0.12)
    field.set_input_files(str(path))
    title = run.wait('title', 180, 'YouTube не открыл форму с названием — возможно, достигнут дневной лимит загрузок')
    run.type_into(title, task['title'])
    description = run.find('description')
    if description:
        run.type_into(description, task.get('description') or '')
    kids = run.wait('kidsYes' if task.get('madeForKids') else 'kidsNo', 60, 'Не нашли вопрос «Видео для детей?»')
    run.click(kids)
    altered = run.find('alteredNo')
    if altered:
        try:
            run.click(altered)
        except Exception:  # noqa: BLE001 — вопрос про изменённый контент есть не везде
            pass
    value = YT_PRIVACY.get(task.get('privacy'), 'PRIVATE')
    radio = None
    for _ in range(6):
        radio = run.find('privacy', value=value)
        if radio:
            break
        run.click(run.wait('next', 30, 'Не нашли кнопку «Далее»'))
        run.sleep(1.5)
    if not radio:
        raise Fail('Не дошли до шага «Параметры доступа»')
    run.click(radio)
    end, last, done = time.time() + UPLOAD_TIMEOUT, '', None
    while True:
        run.check()
        run.guard()
        error = run.text('error')
        if error:
            raise Fail(f'YouTube: {error}')
        label = run.text('progress')
        percent = re.search(r'(\d+)\s*%', label)
        uploading = bool(percent) and not re.search(r'complete|заверш|готов|обработ|process|провер|check', label, re.I)
        done = run.find('done')
        if done and enabled(done) and not uploading:
            break
        if label and label != last:
            run.say(f'YouTube: {label}', 0.12 + 0.8 * int(percent.group(1)) / 100 if percent and uploading else None)
            last = label
        if time.time() > end:
            raise Fail('Загрузка в YouTube не закончилась за 90 минут')
        time.sleep(1)
    link = youtube_link(run)
    manual = task.get('confirm') == 'manual'
    if manual:
        run.say('Всё заполнено — проверьте ролик и нажмите «Опубликовать» в окне на ПК', 0.95)
        end = time.time() + MANUAL_TIMEOUT
        while not run.find('published'):
            run.check()
            if not run.find('dialog'):
                raise Fail('Окно загрузки закрыли без публикации — ролик остался черновиком в YouTube Studio')
            if time.time() > end:
                raise Fail('За 30 минут публикацию так и не подтвердили')
            time.sleep(1)
    else:
        run.say('Публикуем в YouTube Shorts…', 0.95)
        run.click(done)
        end = time.time() + 120
        while not (run.find('published') or not run.find('dialog')):
            run.check()
            error = run.text('error')
            if error:
                raise Fail(f'YouTube: {error}')
            if time.time() > end:
                raise Fail('YouTube не подтвердил публикацию за 2 минуты')
            time.sleep(0.5)
    link = link or youtube_link(run)
    close = run.find('close')
    if close:
        try:
            close.click(timeout=5000)
        except Exception:  # noqa: BLE001
            pass
    time.sleep(2)  # Studio досохраняет изменения
    url = shorts_url(link)
    return {'url': url, 'manual': manual, 'note': '' if url else 'Ссылку на ролик смотрите в YouTube Studio.'}


def tiktok_success(run):
    return marks(run.page.url, as_list(run.S.get('successUrl') or [])) or bool(run.find('success'))


def tiktok_privacy(run, privacy):
    labels = (run.S.get('privacyLabels') or {}).get(privacy) or []
    opener = run.find('privacyOpen')
    if not opener or not labels:
        return False
    try:
        run.click(opener)
        run.sleep(0.6)
        for label in labels:
            option = run.find('privacyOption', label=label)
            if option:
                run.click(option)
                run.sleep(0.5)
                current = run.text('privacyOpen')
                return any(item in current for item in labels) or not current
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        pass
    return False


def tiktok_aigc(run):
    try:
        switch = run.find('aigc')
        if not switch:
            more = run.find('more')
            if more:
                run.click(more)
                run.sleep(0.6)
            switch = run.find('aigc')
        if not switch:
            return False
        if not switch.is_checked():
            run.click(switch)
            run.sleep(0.5)
            confirm = run.find('aigcConfirm')
            if confirm:
                run.click(confirm)
                run.sleep(0.3)
        return True
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 — метка необязательна
        return False


def tiktok(run, task, path):
    run.say('Открываем TikTok Studio и проверяем сессию…', 0.1)
    run.goto(run.site['upload'])
    field = run.wait('fileInput', 90, 'Не нашли поле загрузки в TikTok Studio', visible=False)
    name = tiktok_name(run)
    run.say(f'Сессия TikTok действительна{" (" + name + ")" if name else ""} — загружаем ролик целиком…', 0.12)
    field.set_input_files(str(path))
    editor = run.wait('caption', 180, 'TikTok не открыл форму с описанием')
    run.type_into(editor, task.get('caption') or '')
    notes = []
    privacy = task.get('privacy') or 'everyone'
    if privacy != 'everyone' and not tiktok_privacy(run, privacy):
        if task.get('confirm') != 'manual':
            raise Fail('Не удалось выбрать «Кто может смотреть» — включите режим «Проверю и опубликую сам»')
        notes.append('Выберите «Кто может смотреть» вручную.')
    if task.get('aigc') and not tiktok_aigc(run):
        notes.append('Метку «Создано ИИ» поставить не удалось — включите её в TikTok Studio.')
    end, started, last, posted = time.time() + UPLOAD_TIMEOUT, time.time(), 0.0, False
    while True:
        run.check()
        if tiktok_success(run):
            posted = True
            break
        run.guard()
        post = run.find('post')
        if post and enabled(post):
            break
        if time.time() - last > 15:
            run.say(f'Загружаем в TikTok… {int((time.time() - started) // 60)} мин', 0.5)
            last = time.time()
        if time.time() > end:
            raise Fail('Загрузка в TikTok не закончилась за 90 минут')
        time.sleep(1)
    manual = task.get('confirm') == 'manual'
    if posted:
        run.say('TikTok уже подтвердил публикацию', 0.98)
        manual = True
    elif manual:
        run.say(' '.join(['Всё заполнено — проверьте и нажмите «Опубликовать» в окне на ПК.', *notes]), 0.95)
        end = time.time() + MANUAL_TIMEOUT
        while not tiktok_success(run):
            run.check()
            if time.time() > end:
                raise Fail('За 30 минут публикацию так и не подтвердили')
            time.sleep(1)
    else:
        run.say('Публикуем в TikTok…', 0.95)
        run.click(post)
        end = time.time() + 180
        while not tiktok_success(run):
            run.check()
            run.guard()
            confirm = run.find('confirm')
            if confirm:
                try:
                    confirm.click(timeout=5000)
                except Exception:  # noqa: BLE001
                    pass
            if time.time() > end:
                raise Fail('TikTok не подтвердил публикацию за 3 минуты')
            time.sleep(0.5)
    url = TIKTOK_URL + name.lstrip('@') if name else None
    return {'url': url, 'account': name, 'manual': manual, 'note': ' '.join(notes)}


def publish(api, task, config):
    platform, jid = task['platform'], task['jid']
    base = f'/api/agent/publish/{jid}/{platform}'
    reporter = Reporter(api, base + '/progress', 3)
    work = HERE / 'publish-work' / jid
    work.mkdir(parents=True, exist_ok=True)
    shot, result, failure = None, None, None
    say(f'Публикация в {NAMES[platform]}: {task.get("title") or task.get("caption") or jid}')
    try:
        path, _meta = prepare(api, task, reporter, work)
        with Browser(platform, config) as browser:
            run = Run(browser, platform, reporter)
            try:
                result = (youtube if platform == 'youtube' else tiktok)(run, task, path)
            except Exception as error:
                if not isinstance(error, Cancelled):
                    shot = browser.screenshot()
                raise
    except Cancelled:
        failure = {'reason': 'cancelled', 'message': 'Отменено'}
    except Fail as error:
        failure = {'reason': error.reason, 'message': str(error)}
    except Exception as error:  # noqa: BLE001 — любая ошибка должна дойти до приложения
        traceback.print_exc()
        text = str(error).strip().splitlines()[0][:300] if str(error).strip() else type(error).__name__
        failure = {'reason': '', 'message': f'Ошибка агента: {text}'}
    finally:
        reporter.close()
        shutil.rmtree(work, ignore_errors=True)
    if failure:
        say(f'{NAMES[platform]}: {failure["message"]}')
        reporter.post(base + '/fail', {**failure, 'screenshot': shot})
    else:
        say(f'{NAMES[platform]}: опубликовано {result.get("url") or ""}')
        reporter.post(base + '/done', result)
    return result, failure


def command(api, task, config):
    path = f'/api/agent/publish/command/{task["id"]}'
    reporter = Reporter(api, path, 10)
    platform, kind = task['platform'], task['kind']
    say(f'{NAMES[platform]}: {"вход" if kind == "login" else "проверка сессии" if kind == "check" else "выход"}')
    try:
        if kind == 'login':
            result = login(platform, config, reporter)
        elif kind == 'check':
            reporter.set('Проверяем сессию в браузере на ПК…')
            result = check(platform, config, reporter)
        else:
            result = logout(platform, config)
    except Exception as error:  # noqa: BLE001
        traceback.print_exc()
        result = {'state': 'error', 'message': f'Ошибка агента: {str(error)[:300] or type(error).__name__}'}
    finally:
        reporter.close()
    say(f'{NAMES[platform]}: {result.get("message") or ("вход выполнен " + (result.get("account") or "")).strip()}')
    reporter.post(path, {**result, 'final': True})
    return result


def handle(api, task, config):
    """Точка входа для render_agent.py: задача из heartbeat (publish / login / check / logout)."""
    if task.get('kind') == 'publish':
        return publish(api, task, config)
    if task.get('kind') in ('login', 'check', 'logout') and task.get('platform') in NAMES:
        return command(api, task, config)
    say(f'Неизвестная задача публикации: {task.get("kind")}')
    return None
