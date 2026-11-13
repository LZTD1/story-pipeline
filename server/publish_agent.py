"""Story Studio — публикация в YouTube Shorts и TikTok через браузер на этом ПК.

Модуль агента (его вызывает render_agent.py). Работает как «приложение через веб»:
- «Войти» — открывает обычное окно Chrome с отдельным профилем (profiles/youtube, profiles/tiktok) и
  страницей входа самой площадки. Автоматизации в этом окне нет: вы вводите пароль, код из SMS,
  проходите капчу сами — и закрываете окно. Сессия (cookies) остаётся в профиле на ПК.
- «Проверить» и каждая публикация — открывают тот же профиль через Playwright и сначала проверяют,
  что сессия жива (нет переадресации на вход). Истекла — сервер узнаёт «войдите заново».
- Публикация идёт в видимом окне YouTube Studio / TikTok Studio, как если бы вы загружали сами.
  Режим «проверю сам» заполняет всё и ждёт, пока вы нажмёте «Опубликовать».
- TikTok: агент закрывает окна поверх формы (предложение автопроверок, обучающие подсказки), вставляет
  описание вместо имени файла, включает все проверки из блока «Проверки» и нажимает «Опубликовать»
  только после того, как закончится «Идет проверка…». Нашлись замечания — последнее слово за вами.
- Если публикация упала, рядом с агентом в папке publish-debug остаётся HTML страницы на момент ошибки.
Сайты меняют верстку: все селекторы собраны в SELECTORS, их можно переопределить файлом
selectors.json рядом с агентом, не дожидаясь обновления.
"""
import base64
import difflib
import json
import math
import os
import random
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
import uuid
from collections import deque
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
        # Прогрев: лента рекомендаций, как у обычного зрителя.
        'feed': H + 'www.tiktok.com/foryou',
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
    # Селекторы TikTok сверены с вёрсткой и кодом формы TikTok Studio (страница «Загрузить», ноябрь 2026).
    'tiktok': {
        'fileInput': ['input[type="file"][accept*="video"]', 'input[type="file"]'],
        # «Описание»: редактор Draft.js, TikTok сам подставляет в него имя файла.
        'caption': ['[data-e2e="caption_container"] .public-DraftEditor-content[contenteditable="true"]',
                    '.public-DraftEditor-content[contenteditable="true"]',
                    '[data-e2e="caption_container"] [contenteditable="true"]', 'div[contenteditable="true"]'],
        'captionCount': ['[data-e2e="caption_container"] .word-count'],
        'post': ['button[data-e2e="post_video_button"]'],
        # Карточка файла вверху страницы: идёт загрузка / загружено / загрузка остановилась.
        'uploadFailed': ['[data-e2e="upload_status_container"] .info-status.fail'],
        'uploadPercent': ['[data-e2e="upload_status_container"] .info-progress-num'],
        # Окна поверх формы, которые перехватывают клики. «Включить автоматическую проверку контента?» —
        # соглашаемся («Включить»); обучающие подсказки react-joyride — «Понятно».
        'autoCheck': ['.common-modal:has(.modal-form-item) .common-modal-footer button.Button__root--type-primary',
                      '.common-modal:has(.modal-form-item) .common-modal-footer button:last-child',
                      '[role="dialog"]:has(.modal-form-item) button.Button__root--type-primary',
                      '[role="dialog"]:has-text("автоматическую проверку") button:has-text("Включить")',
                      '[role="dialog"]:has-text("automatic content checks") button:has-text("Turn on")'],
        'tutorial': ['.react-joyride__tooltip .tutorial-tooltip__footer button',
                     '.react-joyride__tooltip button.Button__root--type-primary',
                     '.react-joyride__tooltip button:has-text("Понятно")', '.react-joyride__tooltip button:has-text("Got it")'],
        'tutorialOverlay': ['.react-joyride__overlay'],
        # «Проверки»: строка с переключателем каждой проверки (их бывает одна или две) — только CSS,
        # эти селекторы выполняет сама страница. «Проверку контента» человеком (до 24 часов) агент не трогает.
        'checkMusic': ['[data-e2e="copyright_container"]'],
        'checkLite': ['.headline-wrapper:has(.headline-switch):has(+ .status-wrapper .status-checking)'],
        'checkSwitch': ['.Switch__content', '[role="switch"]', 'input[type="checkbox"]'],
        # «Продолжить публикацию?» — TikTok спрашивает, если проверка ещё идёт. Агент отвечает «Отмена» и ждёт.
        # Последний селектор не зависит от языка: в этом окне причины перечислены строками с <br> в начале.
        'postNow': ['.common-modal button:has-text("Post now")', '.common-modal button:has-text("Опубликовать сейчас")',
                    '[role="dialog"] button:has-text("Post now")', '[role="dialog"] button:has-text("Опубликовать сейчас")',
                    '.common-modal-confirm-modal:has(.common-modal-body div > br:first-child) .common-modal-footer button:last-child'],
        'toast': ['.TUXToastProvider-topOutlet', '.TUXToastProvider-center-outlet', '.TUXToastProvider-bottomOutlet',
                  '.TUXToastProvider-noticeOutlet'],
        # «Кто может видеть эту публикацию»: пункты открытого списка идут по порядку — все, друзья, только я.
        'privacyOpen': ['[data-e2e="video_visibility_container"] [role="combobox"]', '[data-e2e="video_visibility_container"] button',
                        '.view-auth-container [role="combobox"]'],
        'privacyItems': ['.select-option'],
        'privacyOption': ['[role="option"]:has-text("{label}")', '[role="listbox"] :text-is("{label}")'],
        'privacyLabels': {'everyone': ['Everyone', 'Все', 'Followers', 'Подписчики'], 'friends': ['Friends', 'Друзья'],
                          'self': ['Only you', 'Только я', 'Только вы']},
        # «Загрузки в высоком качестве» (HD): в TikTok Studio включено всегда, агент только проверяет.
        'hd': ['[data-e2e="video_visibility_container"] ~ .headline-wrapper .headline-switch .Switch__content'],
        # «Показать больше»: пока блок свёрнут, метка «Контент, сгенерированный ИИ» скрыта.
        'collapsed': ['[data-e2e="advanced_settings_container"].collapsed .more-btn',
                      '[data-e2e="advanced_settings_container"].collapsed'],
        'more': ['[data-e2e="advanced_settings_container"] .more-btn', '[data-e2e="advanced_settings_container"] [role="button"]',
                 'div[role="button"]:has-text("Show more")', 'div[role="button"]:has-text("Показать больше")'],
        'aigc': ['[data-e2e="aigc_container"] .Switch__content', '[data-e2e="aigc_container"] [role="switch"]',
                 '[data-e2e="aigc_container"] input[type="checkbox"]'],
        'aigcConfirm': ['.common-modal:has(.modal-bullet) .common-modal-footer button.Button__root--type-primary',
                        'div[role="dialog"] button:has-text("Turn on")', 'div[role="dialog"] button:has-text("Включить")'],
        'captcha': ['#captcha-verify-container', '.captcha_verify_container', '#captcha_container', '.captcha-verify-container'],
        'cookies': ['tiktok-cookie-banner button:has-text("Decline optional cookies")',
                    'tiktok-cookie-banner button:has-text("Отклонить необязательные")'],
        'success': ['[data-e2e="post_success"]',
                    'div:text-matches("(Your video (has been|is being) (posted|uploaded|published))|(Видео опубликовано)", "i")'],
        'successUrl': ['/tiktokstudio/content'],
        'link': ['a[href*="/video/"]'],
        # Прогрев (лента «Для вас»). [data-warmup-item] — карточка ролика, который сейчас на экране:
        # агент помечает её сам. В режиме просмотра одного ролика кнопки на странице одни.
        'warmupLoggedOut': ['[data-e2e="top-login-button"]', '#header-login-button', 'button:has-text("Log in")',
                            'button:has-text("Войти")'],
        'warmupLike': ['[data-warmup-item] [data-e2e="like-icon"]', '[data-warmup-item] [data-e2e="browse-like-icon"]',
                       '[data-e2e="browse-like-icon"]', '[data-warmup-item] button[aria-label*="like" i]'],
        'warmupCommentOpen': ['[data-warmup-item] [data-e2e="comment-icon"]', '[data-e2e="browse-comment-icon"]',
                              '[data-warmup-item] button[aria-label*="comment" i]'],
        'warmupCommentInput': ['[data-e2e="comment-input"] [contenteditable="true"]', '[data-e2e="comment-text"] [contenteditable="true"]',
                               'div[contenteditable="true"][role="textbox"]', '.public-DraftEditor-content[contenteditable="true"]'],
        'warmupCommentPost': ['[data-e2e="comment-post"]', 'div[role="button"][data-e2e="comment-post"]',
                              'button:has-text("Post")', 'button:has-text("Опубликовать")'],
        'warmupNext': ['[data-e2e="feed-navigation-next"]', '[data-e2e="arrow-right"]', 'button[aria-label*="next video" i]', 'button[aria-label*="следующ" i]'],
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
# Проверки TikTok перед публикацией. Сайт обещает «около 10 минут», сам ждёт результат до 15 минут
# и при сбое предлагает «Повторить попытку» — поэтому общий запас больше.
CHECKS_TIMEOUT = 50 * 60
CHECKS_APPEAR = 6     # столько ждём блок «Проверки» после загрузки файла (у части аккаунтов его нет)
CHECK_START = 90      # столько ждём, что включённая проверка начнётся
CHECK_RETRIES = 2     # сколько раз нажимаем «Повторить попытку»
POST_TIMEOUT = 3 * 60
POST_RECHECK = 15     # пауза перед повторным «Опубликовать», если TikTok ответил «проверка ещё идёт»
TT_CAPTION_MAX = 4000  # запасной лимит описания, если счётчик на странице не прочитался
DEBUG_KEEP = 6        # сколько страниц с ошибками хранить в папке publish-debug
CAPTCHA_DEBUG_KEEP = 10
CAPTCHA_DEBUG_BYTES = 200 * 1024 * 1024
DEBUG_FILE_LIMIT = 20 * 1024 * 1024
DEBUG_BUNDLE_LIMIT = 40 * 1024 * 1024


def debug_url(value):
    """В журнале нужны путь и имена параметров, но не токены из query/fragment."""
    try:
        parts = urllib.parse.urlsplit(str(value))
        if parts.scheme not in ('http', 'https'):
            return parts.scheme + ':' if parts.scheme else str(value)[:500]
        host = parts.netloc.rsplit('@', 1)[-1]
        query = urllib.parse.urlencode([(key, '[redacted]') for key, _ in urllib.parse.parse_qsl(parts.query)])
        return urllib.parse.urlunsplit((parts.scheme, host, parts.path, query, ''))[:2000]
    except ValueError:
        return '[invalid URL]'


def debug_text(value):
    text = re.sub(r'https?://[^\s\"<>]+', lambda match: debug_url(match[0]), str(value))
    return re.sub(r'(?i)(authorization|cookie|token|password|sessionid)([\"\s:=]+)[^\s,;\"}]+',
                  r'\1\2[redacted]', text)[:1500]


CAPTCHA_PAGE_JS = r"""selectors => {
  const visible = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'; };
  const matches = [];
  for (const selector of selectors) {
    try { for (const el of [...document.querySelectorAll(selector)].slice(0, 6)) {
      if (visible(el) && matches.length < 6) matches.push({selector, tag:el.tagName, id:el.id,
        text:(el.innerText || '').slice(0, 8000), html:el.outerHTML.slice(0, 50000),
        rect:el.getBoundingClientRect().toJSON()});
    }} catch (_) {}
  }
  return {title:document.title, readyState:document.readyState, language:navigator.language,
    userAgent:navigator.userAgent, viewport:{width:innerWidth, height:innerHeight, dpr:devicePixelRatio},
    text:(document.body?.innerText || '').slice(0, 40000), matches,
    frames:[...document.querySelectorAll('iframe')].slice(0, 30).map(el =>
      ({title:el.title, src:el.src, visible:visible(el)})),
    links:[...document.querySelectorAll('a[href]')].filter(el =>
      /captcha|verify|challenge/i.test(el.href)).slice(0, 30).map(el => ({text:el.innerText, url:el.href}))};
}"""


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
        self.reason = ''  # почему сервер просит остановиться (прогрев: «время вышло», «ждёт публикация»…)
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

    def update(self, **fields):
        """Дополнительные поля отчёта (статистика прогрева, ссылка на текущий ролик)."""
        with self.lock:
            self.state.update(fields)

    def ping(self):
        try:
            reply = self.api.json('POST', self.path, self.body(), timeout=20)
            if reply.get('cancel'):
                self.reason = str(reply.get('reason') or '')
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
    def __init__(self, platform, config, profile=None):
        # profile — аккаунт: второй аккаунт площадки (youtube2, tiktok2) живёт в своём профиле браузера.
        self.platform, self.config, self.profile = platform, config, profile or platform
        self.pw = self.ctx = self.page = None
        self.run = None
        self.events = deque(maxlen=200)
        self.network = deque(maxlen=200)

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        profile = profile_dir(self.profile, self.config)
        profile.mkdir(parents=True, exist_ok=True)
        executable = browser_path(self.config)
        self.pw = sync_playwright().start()
        options = {}
        if self.config.get('browserEnv'):
            options['env'] = {**os.environ, **self.config['browserEnv']}  # браузер сервера: виртуальный экран Xvfb
        try:
            self.ctx = self.pw.chromium.launch_persistent_context(
                str(profile), executable_path=executable, headless=bool(self.config.get('publishHeadless')),
                no_viewport=True, ignore_default_args=['--enable-automation'],
                args=['--disable-blink-features=AutomationControlled', *COMMON_ARGS, *extra_args(self.config)], **options)
        except Exception as error:
            self.pw.stop()
            text = str(error)
            if 'ProcessSingleton' in text or 'already in use' in text or 'SingletonLock' in text:
                raise Fail(f'Окно браузера {NAMES[self.platform]} ещё открыто на ПК — закройте его и повторите') from error
            raise
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(30000)
        for page in self.ctx.pages:
            self.observe(page)
        self.ctx.on('page', self.observe)
        self.import_session()
        return self

    def record(self, kind, **data):
        target = self.network if kind in ('request', 'response', 'requestfailed') else self.events
        target.append({'time': time.time(), 'kind': kind, **data})

    def observe(self, page):
        """Кольцевой журнал без тел запросов, заголовков авторизации и cookies."""
        def safely(callback):
            def handle(value):
                try:
                    callback(value)
                except Exception:  # noqa: BLE001 — диагностика не ломает работу браузера
                    pass
            return handle
        page.on('console', safely(lambda msg: self.record('console', level=msg.type, text=debug_text(msg.text))))
        page.on('pageerror', safely(lambda error: self.record('pageerror', text=debug_text(error))))
        page.on('request', safely(lambda req: self.record('request', url=debug_url(req.url),
                method=req.method, resource=req.resource_type)))
        page.on('requestfailed', safely(lambda req: self.record('requestfailed', url=debug_url(req.url),
                method=req.method, resource=req.resource_type, error=debug_text(req.failure))))
        page.on('response', safely(lambda response: self.record('response', url=debug_url(response.url),
                status=response.status, method=response.request.method, resource=response.request.resource_type)))
        page.on('framenavigated', safely(lambda frame: self.record('navigation', url=debug_url(frame.url), name=frame.name)))

    def capture_captcha(self, run, captcha):
        """Снимок делается в guard, пока окно и cross-origin фреймы ещё открыты."""
        folder = None
        try:
            root = HERE / 'publish-debug'
            root.mkdir(mode=0o700, exist_ok=True)
            name = f'{self.profile}-captcha-{time.strftime("%Y%m%dT%H%M%S", time.gmtime())}-{uuid.uuid4().hex[:12]}'
            folder = root / name
            folder.mkdir(mode=0o700)
            os.chmod(folder, 0o700)
            report = {'id': name, 'capturedAt': time.time(), 'platform': self.platform, 'profile': self.profile,
                      'url': debug_url(self.page.url), 'unattended': bool(self.config.get('unattended')),
                      'captchaLocator': debug_text(captcha),
                      'task': getattr(run.reporter, 'path', None),
                      'operation': run.diagnostic_context,
                      'stack': traceback.format_stack(limit=20), 'files': [], 'errors': [], 'frames': []}
            error_type, error, error_traceback = sys.exc_info()
            if error_type:
                report['exception'] = {'type': error_type.__name__, 'message': debug_text(error),
                    'stack': [debug_text(line) for line in traceback.format_exception(error_type, error, error_traceback, limit=20)]}
            say(f'CAPTCHA обнаружена: {self.profile}; сохраняем диагностику в {folder}')
            if run.reporter:
                report['progress'] = run.reporter.body()
            written_bytes = 0

            def write(name, data):
                nonlocal written_bytes
                data = data.encode('utf-8', errors='replace') if isinstance(data, str) else data
                if len(data) > DEBUG_FILE_LIMIT or written_bytes + len(data) > DEBUG_BUNDLE_LIMIT:
                    raise ValueError(f'{name}: diagnostic size limit exceeded')
                target = folder / name
                with target.open('xb') as stream:
                    os.chmod(target, 0o600)
                    stream.write(data)
                report['files'].append(name)
                written_bytes += len(data)

            def save_report():
                target = folder / 'report.json.tmp'
                target.touch(mode=0o600, exist_ok=True)
                target.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
                os.replace(target, folder / 'report.json')

            def attempt(label, callback):
                try:
                    return callback()
                except Exception as error:  # noqa: BLE001 — сохраняем всё остальное при частичном сбое
                    report['errors'].append({'step': label, 'error': debug_text(error)})
                    return None
                finally:
                    save_report()

            # Даже при сбое скриншота останется исходный отчёт и уже собранный журнал.
            report['events'] = list(self.events)
            report['network'] = list(self.network)
            save_report()
            attempt('screenshot', lambda: write('viewport.png', self.page.screenshot(timeout=8000)))
            attempt('captcha screenshot', lambda: write('captcha.png', captcha.screenshot(timeout=3000)))
            attempt('HTML', lambda: write('page.html', self.page.content()))
            frames = list(self.page.frames)
            report['frameCount'] = len(frames)
            for index, frame in enumerate(frames[:12]):
                item = {'index': index, 'name': frame.name, 'url': debug_url(frame.url),
                        'parent': debug_url(frame.parent_frame.url) if frame.parent_frame else None}
                report['frames'].append(item)
                if frame != self.page.main_frame:
                    attempt(f'frame {index} HTML', lambda frame=frame, index=index:
                            write(f'frame-{index}.html', frame.content()))
                item['page'] = attempt(f'frame {index} details', lambda frame=frame:
                                      frame.evaluate(CAPTCHA_PAGE_JS, as_list(run.S.get('captcha', []))))

            # MHTML включает загруженные картинки, стили и фреймы, в отличие от одного HTML.
            def mhtml():
                session = self.ctx.new_cdp_session(self.page)
                try:
                    write('page.mhtml', session.send('Page.captureSnapshot', {'format': 'mhtml'})['data'])
                finally:
                    session.detach()
            attempt('MHTML', mhtml)
            report['events'] = list(self.events)
            report['network'] = list(self.network)
            report['completedAt'] = time.time()
            save_report()
            say(f'CAPTCHA: {self.profile}, task={report["task"]}, url={report["url"]}; '
                f'диагностика: {folder} (файлов {len(report["files"])}, ошибок {len(report["errors"])})')
            self.prune_captcha_debug(root)
            return folder
        except Exception as error:  # noqa: BLE001 — исходная причина остановки всегда остаётся капчей
            say(f'CAPTCHA: не удалось полностью сохранить диагностику ({folder}): {debug_text(error)}')
            return folder

    @staticmethod
    def prune_captcha_debug(root):
        folders = []
        for item in root.iterdir():
            if (item.is_dir() and not item.is_symlink()
                    and re.fullmatch(r'(?:tiktok2?|youtube2?)-captcha-\d{8}T\d{6}-[a-f0-9]{12}', item.name)):
                size = sum(p.stat().st_size for p in item.iterdir() if p.is_file())
                folders.append((item, size))
        folders.sort(key=lambda pair: pair[0].name.split('-captcha-', 1)[1])
        total = sum(size for _, size in folders)
        while len(folders) > 1 and (len(folders) > CAPTCHA_DEBUG_KEEP or total > CAPTCHA_DEBUG_BYTES):
            old, size = folders.pop(0)
            shutil.rmtree(old)
            total -= size

    def import_session(self):
        """Сервер: сессия, перенесённая с ПК (cookies + localStorage), попадает в профиль браузера сервера
        при первом запуске; файл после импорта удаляется — дальше сессия живёт в профиле."""
        source = (self.config.get('importStates') or {}).get(self.profile)
        if not source or not Path(source).is_file():
            return
        state = json.loads(Path(source).read_text(encoding='utf-8'))
        cookies = [c for c in state.get('cookies') or [] if isinstance(c, dict) and c.get('name') and c.get('domain')]
        if cookies:
            self.ctx.add_cookies(cookies)
        for origin in state.get('origins') or []:
            items = {i['name']: i['value'] for i in origin.get('localStorage') or [] if isinstance(i, dict) and 'name' in i}
            if items and str(origin.get('origin', '')).startswith('https://'):
                # localStorage заполняется при первом открытии сайта этого адреса (если значения ещё нет).
                self.ctx.add_init_script(script='''(() => { const data = %s; if (location.origin !== %s) return;
                  for (const [k, v] of Object.entries(data)) if (localStorage.getItem(k) === null) localStorage.setItem(k, v); })();'''
                                         % (json.dumps(items), json.dumps(origin['origin'])))
        Path(source).unlink(missing_ok=True)
        say(f'{NAMES[self.platform]}: сессия с ПК импортирована в браузер сервера ({len(cookies)} cookies)')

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

    def save_page(self):
        """HTML страницы на момент ошибки — в папку publish-debug рядом с агентом (на сервер не уходит)."""
        try:
            if not self.page or self.page.is_closed():
                return None
            folder = HERE / 'publish-debug'
            folder.mkdir(exist_ok=True)
            target = folder / f'{self.platform}-{time.strftime("%Y%m%d-%H%M%S")}.html'
            target.write_text(self.page.content(), encoding='utf-8', errors='replace')
            for old in sorted(folder.glob('*.html'), key=lambda item: item.stat().st_mtime)[:-DEBUG_KEEP]:
                old.unlink(missing_ok=True)
            return target
        except Exception:  # noqa: BLE001 — копия страницы необязательна
            return None

    def __exit__(self, *exc):
        # Капча могла появиться внутри долгого click/ожидания: guard ещё не успел
        # выполниться. Последняя попытка снимает её перед закрытием контекста.
        if exc[0] is not None and self.run:
            try:
                captcha = self.run.capture_visible_captcha()
                handler = self.config.get('captchaHandler')
                if (captcha and self.config.get('unattended') and callable(handler)
                        and not self.run.captcha_handoff_attempted and not isinstance(exc[1], Cancelled)):
                    handler(self.run)
            except Exception as error:  # noqa: BLE001 — не подменять исходную ошибку
                say(f'CAPTCHA: проверка перед закрытием браузера не удалась: {debug_text(error)}')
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
        self.closed = {}  # сколько раз закрывали каждое окно поверх формы
        self.captcha_evidence = None
        self.captcha_handoff_attempted = False
        self.diagnostic_context = {}
        browser.run = self

    def say(self, message, progress=None):
        self.browser.record('action', message=debug_text(message))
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

    def find_all(self, key, limit=12):
        """Все видимые элементы по первому подошедшему селектору (например, пункты открытого списка)."""
        for frame in list(self.page.frames):
            for selector in as_list(self.S.get(key, key)):
                try:
                    locator = frame.locator(selector)
                    items = [locator.nth(index) for index in range(min(locator.count(), limit))]
                    items = [item for item in items if item.is_visible()]
                except Exception:  # noqa: BLE001
                    continue
                if items:
                    return items
        return []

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
        self.dismiss()
        if self.capture_visible_captcha():
            if self.browser.config.get('unattended'):
                handler = self.browser.config.get('captchaHandler')
                if callable(handler) and handler(self):
                    self.captcha_evidence = None
                    return
                raise Fail(f'{NAMES[self.platform]} показал проверку «я не робот» в браузере сервера — её некому пройти. '
                           'Выполните это действие на ПК (там капчу можно решить) или перенесите сессию на сервер заново')
            self.say(f'{NAMES[self.platform]} показал проверку «я не робот» — пройдите её в окне браузера на ПК')
            end = time.time() + CAPTCHA_TIMEOUT
            while self.find('captcha'):
                self.check()
                if time.time() > end:
                    raise Fail('Проверку «я не робот» не прошли за 5 минут')
                time.sleep(1)
            self.captcha_evidence = None

    def capture_visible_captcha(self):
        captcha = self.find('captcha') if 'captcha' in self.S else None
        if not captcha:
            self.captcha_evidence = None
            self.captcha_handoff_attempted = False
        elif not self.captcha_evidence:
            self.captcha_evidence = True  # одна попытка на появление, даже если диск недоступен
            self.browser.record('captcha', url=debug_url(self.page.url))
            self.browser.capture_captcha(self, captcha)
        return captcha

    def dismiss(self):
        """Закрывает окна, которые сайт показывает поверх формы и которые перехватывают клики.

        TikTok Studio: «Включить автоматическую проверку контента?» (нажимаем «Включить» — проверки и так нужны
        перед каждой публикацией) и обучающие подсказки («Понятно»). Из-за них клик по полю описания
        заканчивался ошибкой «Locator.click: Timeout». У YouTube таких окон в SELECTORS нет.
        """
        closed = False
        for key in ('autoCheck', 'tutorial'):
            for _ in range(4 if key in self.S else 0):  # подсказки идут одна за другой
                item = self.find(key) if self.closed.get(key, 0) < 8 else None  # не закрывается — больше не трогаем
                if not item:
                    break
                try:
                    item.click(timeout=3000)
                except Exception:  # noqa: BLE001 — кнопку может перекрывать соседнее окно
                    try:
                        item.evaluate('el => el.click()')
                    except Exception:  # noqa: BLE001
                        break
                self.closed[key] = self.closed.get(key, 0) + 1
                closed = True
                time.sleep(0.4)
        overlay = self.find('tutorialOverlay') if 'tutorialOverlay' in self.S else None
        try:
            if overlay and overlay.evaluate("el => getComputedStyle(el).pointerEvents !== 'none'"):
                # Подсказка не закрылась кнопкой (или кнопка незнакомая): Esc её закрывает,
                # а если нет — затемнение хотя бы перестаёт перехватывать клики по форме.
                self.page.keyboard.press('Escape')
                time.sleep(0.3)
                overlay = self.find('tutorialOverlay')
                if overlay:
                    overlay.evaluate("el => { el.style.pointerEvents = 'none'; }")
                closed = True
        except Exception:  # noqa: BLE001
            pass
        return closed

    def click(self, item):
        self.check()
        self.browser.record('click', locator=debug_text(item))
        try:
            item.scroll_into_view_if_needed(timeout=5000)
        except Exception:  # noqa: BLE001
            pass
        item.click(timeout=15000)

    def tap(self, item):
        """Клик, который переживает внезапное окно поверх формы: закрыть окно и повторить, в конце — клик из страницы."""
        self.check()
        self.browser.record('tap', locator=debug_text(item))
        for attempt in range(3):
            try:
                item.scroll_into_view_if_needed(timeout=3000)
            except Exception:  # noqa: BLE001
                pass
            try:
                item.click(timeout=4000 if attempt < 2 else 8000)
                return
            except Exception:  # noqa: BLE001
                self.check()
                self.dismiss()
        item.evaluate('el => el.click()')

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


def check(platform, config, reporter=None, profile=None):
    pending = (config.get('importStates') or {}).get(profile or platform)  # сервер: сессия с ПК ждёт импорта
    if not profile_dir(profile or platform, config).exists() and not (pending and Path(pending).is_file()):
        return {'state': 'none', 'message': 'На этом ПК ещё не входили — нажмите «Войти»'}
    try:
        with Browser(platform, config, profile) as browser:
            name = probe_session(Run(browser, platform, reporter))
        return {'state': 'ok', 'account': name, 'message': ''}
    except LoginNeeded as error:
        return {'state': 'expired', 'message': str(error)}
    except Fail as error:
        return {'state': 'error', 'message': str(error)}
    except Exception as error:  # noqa: BLE001
        traceback.print_exc()
        return {'state': 'error', 'message': f'Не удалось запустить браузер: {str(error).splitlines()[0][:200] if str(error) else type(error).__name__}'}


def login(platform, config, reporter, profile=None):
    """Обычное окно браузера без автоматизации: Google и TikTok не пускают в аккаунт «управляемый» браузер."""
    channel = profile or platform
    profile = profile_dir(channel, config)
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
    result = check(platform, config, reporter, channel)
    if result['state'] == 'expired':
        result['message'] = 'Вход не завершён — нажмите «Войти» и закройте окно только после входа'
    return result


def logout(platform, config, profile=None):
    profile = profile_dir(profile or platform, config)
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


def squash(text):
    return re.sub(r'\s+', ' ', text or '').strip()


# Переключатель TikTok Studio — это div.Switch__content с aria-checked и скрытым input внутри.
SWITCH_JS = """el => {
  const box = el.matches('[aria-checked]') ? el : (el.querySelector('[aria-checked]') || el.closest('[aria-checked]') || el);
  const input = el.matches('input') ? el : (box.querySelector('input') || el.querySelector('input'));
  const root = el.closest('.Switch__root');
  const aria = box.getAttribute('aria-checked');
  return {
    checked: aria !== null ? aria === 'true' : !!(input && input.checked),
    disabled: box.getAttribute('data-disabled') === 'true' || box.getAttribute('aria-disabled') === 'true'
      || !!(input && input.disabled) || !!(root && /disabled-true/.test(root.className)),
  };
}"""


def switch_state(item):
    """(включён, заблокирован); включён = None, если состояние прочитать не удалось."""
    try:
        state = item.evaluate(SWITCH_JS)
        return bool(state.get('checked')), bool(state.get('disabled'))
    except Exception:  # noqa: BLE001
        return None, False


def turn_on(run, item, confirm=None):
    """Включает переключатель и проверяет, что он включился. confirm — кнопка окна, которым сайт переспрашивает."""
    checked, disabled = switch_state(item)
    if checked:
        return True
    if checked is None or disabled:
        return False
    for _ in range(2):
        run.tap(item)
        end = time.time() + 2.5
        while time.time() < end:
            run.sleep(0.3)
            if switch_state(item)[0]:
                return True
            button = run.find(confirm) if confirm else None
            if button:
                run.tap(button)
                run.sleep(0.4)
                break
        if switch_state(item)[0]:
            return True
    return False


# --- описание --------------------------------------------------------------- #
# Вставка «как из буфера обмена»: Draft.js сам делит текст на абзацы, клавиша Enter
# (в TikTok она выбирает подсказку хештега) не нужна. Хештеги из текста TikTok распознаёт сам.
PASTE_JS = """(el, text) => {
  const data = new DataTransfer();
  data.setData('text/plain', text);
  el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
}"""


def clean_caption(text):
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    return re.sub(r'[\x00-\x09\x0b-\x1f\x7f]', ' ', text).strip()


def clip(text, limit):
    """Обрезает по счёту TikTok: эмодзи вне базовой плоскости занимает два символа."""
    out, used = [], 0
    for char in text:
        used += 2 if ord(char) > 0xFFFF else 1
        if used > limit:
            break
        out.append(char)
    return ''.join(out)


def caption_limit(run):
    """Лимит описания со счётчика под полем («13/4000»)."""
    numbers = re.findall(r'\d+', run.text('captionCount'))
    limit = int(numbers[-1]) if len(numbers) >= 2 else 0
    return limit if limit >= 100 else TT_CAPTION_MAX


def caption_text(run, editor=None):
    editor = editor or run.find('caption')
    try:
        return squash(editor.inner_text(timeout=3000)) if editor else None
    except Exception:  # noqa: BLE001
        return None


def caption_match(got, want):
    """exact — в поле ровно наш текст; close — почти (сайт мог оформить его по-своему); no — не тот текст."""
    if got is None:
        return 'no'
    if got == want or got.replace(' ', '') == want.replace(' ', ''):
        return 'exact'
    if want and difflib.SequenceMatcher(None, got, want).ratio() >= 0.9:
        return 'close'
    return 'no'


def tiktok_caption(run, text):
    """Заменяет подставленное TikTok имя файла своим описанием и проверяет, что в поле именно оно."""
    want, result, editor = squash(text), 'no', None
    keyboard = run.page.keyboard
    for method in ('paste', 'insert', 'type'):
        run.check()
        run.dismiss()
        editor = run.wait('caption', 30, 'TikTok не показал поле «Описание»')
        try:
            editor.scroll_into_view_if_needed(timeout=3000)
        except Exception:  # noqa: BLE001
            pass
        try:
            editor.click(timeout=5000)
        except Exception:  # noqa: BLE001 — поверх формы появилось окно
            run.dismiss()
            try:
                editor.click(timeout=5000)
            except Exception:  # noqa: BLE001
                try:
                    editor.focus(timeout=3000)  # фокусу и вводу с клавиатуры окно не мешает
                except Exception:  # noqa: BLE001
                    continue
        keyboard.press('ControlOrMeta+A')
        keyboard.press('Backspace')
        run.sleep(0.2)
        if text:
            if method == 'paste':
                try:
                    editor.evaluate(PASTE_JS, text)
                except Exception:  # noqa: BLE001
                    pass
            elif method == 'insert':
                keyboard.insert_text(text)
            else:
                keyboard.type(text.replace('\n', ' '), delay=5)
        run.sleep(0.4)
        result = caption_match(caption_text(run, editor), want)
        if result == 'exact':
            break
    try:
        editor.evaluate('el => el.blur()')  # закрывает список подсказок хештегов, чтобы он не перекрыл форму
    except Exception:  # noqa: BLE001
        pass
    return result


def fill_caption(run, caption, manual, notes):
    filled = tiktok_caption(run, caption)
    if filled == 'no' and not manual:
        raise Fail('Не удалось заполнить «Описание» в TikTok Studio, ролик не опубликован — '
                   'попробуйте режим «Я — в окне на ПК»')
    note = {'no': 'Заполните «Описание» вручную: вставить его не удалось.',
            'close': 'Проверьте «Описание» в TikTok: текст мог вставиться с отличиями.'}.get(filled)
    if note and note not in notes:
        notes.append(note)


# --- настройки -------------------------------------------------------------- #
PRIVACY_ORDER = ('everyone', 'friends', 'self')


def tiktok_privacy(run, privacy):
    """«Кто может видеть эту публикацию». True — нужное значение стоит (или стояло сразу)."""
    names = (run.S.get('privacyLabels') or {}).get(privacy) or []
    labels = [label.lower() for label in names]
    opener = run.find('privacyOpen')
    if not opener:
        return False
    if run.text('privacyOpen').lower() in labels:
        return True
    try:
        run.tap(opener)
        run.sleep(0.6)
        items = run.find_all('privacyItems')
        option = items[PRIVACY_ORDER.index(privacy)] if len(items) == len(PRIVACY_ORDER) else None
        for label in names:
            option = option or run.find('privacyOption', label=label)
        if not option:
            run.page.keyboard.press('Escape')
            return False
        picked = (option.inner_text(timeout=3000) or '').strip().splitlines()
        picked = picked[0].strip().lower() if picked else ''
        run.tap(option)
        run.sleep(0.5)
        current = run.text('privacyOpen').lower()
        return bool(current) and ((bool(picked) and picked in current) or any(label in current for label in labels))
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        return False


def tiktok_aigc(run):
    try:
        # Блок «Показать больше» свёрнут: переключатель может быть в вёрстке, но скрыт — сначала раскрываем.
        more = run.find('collapsed') or (None if run.find('aigc') else run.find('more'))
        if more:
            run.tap(more)
            run.sleep(0.6)
        switch = run.find('aigc')
        return bool(switch) and turn_on(run, switch, 'aigcConfirm')
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 — метка необязательна
        return False


def tiktok_hd(run):
    """«Загрузки в высоком качестве». True — включено, False — выключено и включить не дали, None — строки нет."""
    try:
        item = run.find('hd')
        checked = switch_state(item)[0] if item else None
        if checked is None or checked:
            return checked
        return turn_on(run, item)
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        return False


# --- загрузка файла --------------------------------------------------------- #
def tiktok_wait_upload(run):
    """Ждёт, пока файл загрузится: тогда «Опубликовать» становится активной. True — ролик уже опубликовали в окне сами."""
    end, started, last = time.time() + UPLOAD_TIMEOUT, time.time(), 0.0
    while True:
        run.check()
        if tiktok_success(run):
            return True
        run.guard()
        if run.find('uploadFailed'):
            reason = run.text('uploadFailed')
            raise Fail('TikTok остановил загрузку файла' + (f' («{reason}»)' if reason else '') + ' — нажмите «Повторить»')
        post = run.find('post')
        if post and enabled(post):
            return False
        if time.time() - last > 15:
            percent = re.search(r'(\d+(?:[.,]\d+)?)\s*%', run.text('uploadPercent'))
            if percent:
                share = min(100.0, float(percent.group(1).replace(',', '.')))
                run.say(f'Загружаем в TikTok… {share:.0f}%', 0.12 + 0.6 * share / 100)
            else:
                run.say(f'Загружаем в TikTok… {int((time.time() - started) // 60)} мин', 0.5)
            last = time.time()
        if time.time() > end:
            raise Fail('Загрузка в TikTok не закончилась за 90 минут')
        time.sleep(1)


# --- проверки перед публикацией --------------------------------------------- #
# Блок «Проверки»: «Проверка авторских прав на музыку» и «Быстрая проверка контента» (бывает одна из них).
# У каждой — строка с переключателем и под ней статус: готова / «Идет проверка…» / ошибка / замечания / пройдена.
# У быстрой проверки все статусы лежат в вёрстке сразу, виден тот, у которого data-show="true".
CHECKS_JS = r"""sel => {
  const pick = (root, list) => {
    for (const css of list || []) {
      try {
        const found = [...root.querySelectorAll(css)];
        if (found.length) return found;
      } catch (error) { /* селектор не для этой страницы */ }
    }
    return [];
  };
  const shown = el => {
    const flag = el.getAttribute('data-show');
    if (flag !== null) return flag === 'true';
    return el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  };
  const clean = text => (text || '').replace(/\s+/g, ' ').trim();
  const out = [];
  for (const kind of ['music', 'lite']) {
    pick(document, sel[kind]).filter(head => head.getClientRects().length > 0).forEach((head, index) => {
      const mark = kind + (index || '');
      const box = pick(head, sel.switch)[0] || null;
      const input = box && (box.matches('input') ? box : box.querySelector('input'));
      const root = box && box.closest('.Switch__root');
      let checked = false, disabled = false;
      if (box) {
        const aria = box.getAttribute('aria-checked');
        checked = aria !== null ? aria === 'true' : !!(input && input.checked);
        disabled = box.getAttribute('data-disabled') === 'true' || box.getAttribute('aria-disabled') === 'true'
          || !!(input && input.disabled) || !!(root && /disabled-true/.test(root.className));
        box.setAttribute('data-story-check', mark);
      }
      const area = head.nextElementSibling;
      const results = area && area.matches('.status-wrapper, .copyright')
        ? [...area.querySelectorAll('.status-result, .tool-tip')] : [];
      const current = results.find(shown) || null;
      let state = 'none';
      if (current) {
        const cls = current.classList;
        if (cls.contains('status-checking')) state = 'checking';
        else if (cls.contains('status-success') || cls.contains('success')) state = 'success';
        else if (cls.contains('status-warn') || cls.contains('warning')) state = 'warn';
        else if (cls.contains('status-error')) state = 'error';
        else if (cls.contains('tool-tip')) state = current.querySelector('.icon-container') ? 'checking' : 'ready';
        else state = results.filter(el => el.classList.contains('status-ready')).indexOf(current) > 0 ? 'unavailable' : 'ready';
      }
      const retry = state === 'error' ? current.querySelector('.text-link') : null;
      if (retry) retry.setAttribute('data-story-retry', mark);
      const title = head.querySelector('.headline, .switch-text');
      out.push({kind, mark, label: clean((title || head).innerText).slice(0, 80), hasSwitch: !!box, checked, disabled,
                state, retry: !!retry, text: current ? clean(current.innerText).slice(0, 160) : ''});
    });
  }
  return out;
}"""
CHECK_NAMES = {'music': 'авторские права на музыку', 'lite': 'быстрая проверка контента'}
CHECK_STATES = {'checking': 'идёт', 'success': 'пройдена', 'warn': 'есть замечания', 'error': 'ошибка TikTok',
                'unavailable': 'недоступна', 'off': 'не включилась', 'idle': 'не началась'}


def read_checks(run):
    """Состояние каждой проверки из блока «Проверки» (их одна или две; блока может не быть вовсе)."""
    arg = {'music': as_list(run.S.get('checkMusic') or []), 'lite': as_list(run.S.get('checkLite') or []),
           'switch': as_list(run.S.get('checkSwitch') or [])}
    found = []
    for frame in list(run.page.frames):
        try:
            found.extend(frame.evaluate(CHECKS_JS, arg) or [])
        except Exception:  # noqa: BLE001 — фрейм мог исчезнуть
            continue
    return found


def tap_marked(run, attribute, mark):
    item = run.find(f'[{attribute}="{mark}"]')
    if item:
        try:
            run.tap(item)
        except Cancelled:
            raise
        except Exception:  # noqa: BLE001 — попробуем на следующем круге
            pass


def tiktok_checks(run):
    """Включает все проверки TikTok и ждёт, пока закончится «Идет проверка…» у каждой.

    Возвращает итог по каждой проверке: success / warn / error / unavailable / off / idle.
    Пустой список — блока «Проверки» на странице нет. None — пока ждали, ролик опубликовали в окне сами.
    """
    started = time.time()
    end = started + CHECKS_TIMEOUT
    clicks, clicked, retries, idle = {}, {}, {}, {}
    seen, calm, last = 0.0, 0, 0.0
    while True:
        run.check()
        if tiktok_success(run):
            return None
        run.guard()
        now = time.time()
        checks = read_checks(run)
        if not checks:
            if now - (seen or started) > (30 if seen else CHECKS_APPEAR):
                return []
            time.sleep(0.5)
            continue
        seen = now
        waiting, done = [], []
        for item in checks:
            key = item['mark']
            if item['hasSwitch'] and not item['checked']:
                idle.pop(key, None)
                if item['disabled']:  # лимит проверок на сегодня или проверка недоступна аккаунту
                    done.append({**item, 'state': 'unavailable'})
                elif clicks.get(key, 0) >= 3 and now - clicked.get(key, 0) > 3:
                    done.append({**item, 'state': 'off'})
                else:
                    if clicks.get(key, 0) < 3 and now - clicked.get(key, 0) > 3:
                        tap_marked(run, 'data-story-check', key)
                        clicks[key], clicked[key] = clicks.get(key, 0) + 1, time.time()
                    waiting.append({**item, 'state': 'checking'})
            elif item['state'] == 'checking':
                idle.pop(key, None)
                waiting.append(item)
            elif item['state'] in ('success', 'warn', 'unavailable'):
                done.append(item)
            elif item['state'] == 'error':
                if item['retry'] and retries.get(key, 0) < CHECK_RETRIES:
                    if now - clicked.get(key, 0) > 3:  # «Произошла ошибка. Повторить попытку»
                        tap_marked(run, 'data-story-retry', key)
                        retries[key], clicked[key] = retries.get(key, 0) + 1, time.time()
                    waiting.append({**item, 'state': 'checking'})
                else:
                    done.append(item)
            elif now - idle.setdefault(key, now) > CHECK_START:  # включена, но так и не началась
                done.append({**item, 'state': 'idle'})
            else:
                waiting.append({**item, 'state': 'checking'})
        if not waiting:
            calm += 1
            if calm >= 2:  # статус не «моргнул»: два чтения подряд проверки закончены
                return done
        else:
            calm = 0
            if now - last > 20:
                parts = [f'{CHECK_NAMES.get(c["kind"], c["label"])} — {CHECK_STATES.get(c["state"], c["state"])}'
                         for c in [*waiting, *done]]
                run.say(f'TikTok проверяет ролик ({"; ".join(parts)}) · {int((now - started) // 60)} мин. '
                        'Публикуем только после окончания проверки, обычно это до 10 минут', 0.8)
                last = now
        if now > end:
            raise Fail(f'TikTok не закончил проверку ролика за {CHECKS_TIMEOUT // 60} минут — ролик не опубликован, нажмите «Повторить»')
        time.sleep(1)


def checks_report(results):
    """(замечания TikTok, заметки для итогового сообщения)."""
    warns, notes = [], []
    for item in results:
        name = CHECK_NAMES.get(item['kind'], item['label'])
        if item['state'] == 'warn':
            warns.append(f'{name}: {item["text"] or "есть замечания"}')
        elif item['state'] == 'error':
            notes.append(f'Проверка «{name}» не выполнена: TikTok ответил ошибкой.')
        elif item['state'] == 'unavailable':
            notes.append(f'Проверка «{name}» сейчас недоступна' + (f' («{item["text"]}»)' if item['text'] else '') + '.')
        elif item['state'] in ('off', 'idle'):
            notes.append(f'Проверка «{name}» не запустилась.')
    passed = sum(1 for item in results if item['state'] == 'success')
    if passed and passed == len(results):
        notes.insert(0, 'Проверки TikTok пройдены.' if passed > 1 else 'Проверка TikTok пройдена.')
    elif passed:
        notes.insert(0, f'Проверок TikTok пройдено: {passed} из {len(results)}.')
    if warns:
        notes.append('Замечания TikTok — ' + '; '.join(warns))
    return warns, notes


# --- кнопка «Опубликовать» -------------------------------------------------- #
CANCEL_JS = """el => {
  const footer = el.closest('.common-modal-footer') || el.parentElement;
  const other = footer && [...footer.querySelectorAll('button')].find(button => button !== el);
  if (other) other.click();
  return !!other;
}"""


def toast_text(run):
    """Всплывающее сообщение сайта — например, причина, по которой публикация не прошла."""
    for item in run.find_all(', '.join(as_list(run.S.get('toast') or [])) or 'toast'):
        try:
            text = squash(item.inner_text(timeout=2000))
        except Exception:  # noqa: BLE001
            continue
        if text:
            return text[:200]
    return ''


def tiktok_post(run):
    """Нажимает «Опубликовать» и ждёт подтверждения.

    Если TikTok спрашивает «Продолжить публикацию?» — значит, проверка ещё идёт: агент отвечает
    «Отмена», ждёт окончания проверки и нажимает снова. В обход проверки ролик не публикуется.
    """
    deadline = time.time() + CHECKS_TIMEOUT
    while True:
        post = run.wait('post', 30, 'Не нашли кнопку «Опубликовать» в TikTok Studio')
        ready = time.time() + 60
        while not enabled(post):
            run.check()
            if time.time() > ready:
                raise Fail('Кнопка «Опубликовать» в TikTok Studio неактивна — проверьте форму в режиме «Я — в окне на ПК»')
            time.sleep(0.5)
        run.tap(post)
        end, toast, early = time.time() + POST_TIMEOUT, '', None
        while not tiktok_success(run):
            run.check()
            began = time.time()
            run.guard()
            if time.time() - began > 5:  # решали капчу — это время не в счёт
                end += time.time() - began
            early = run.find('postNow')
            if early:
                break
            toast = toast_text(run) or toast
            if time.time() > end:
                raise Fail('TikTok не подтвердил публикацию за 3 минуты' + (f'. Сообщение сайта: «{toast}»' if toast else '')
                           + '. Прежде чем повторять, посмотрите в TikTok Studio, не опубликован ли ролик')
            time.sleep(0.5)
        if not early:
            return
        try:
            if not early.evaluate(CANCEL_JS):
                run.page.keyboard.press('Escape')
        except Exception:  # noqa: BLE001
            pass
        if time.time() > deadline:
            raise Fail(f'TikTok не закончил проверку ролика за {CHECKS_TIMEOUT // 60} минут — ролик не опубликован, нажмите «Повторить»')
        run.say('TikTok ответил, что проверка ещё идёт — ждём её окончания, в обход проверки не публикуем…', 0.9)
        began = time.time()
        if tiktok_checks(run) is None:
            return
        if time.time() - began < POST_RECHECK:  # проверку агент не видит, а TikTok её ещё ведёт — спрашиваем не чаще
            run.sleep(POST_RECHECK)


def tiktok(run, task, path):
    run.say('Открываем TikTok Studio и проверяем сессию…', 0.1)
    run.goto(run.site['upload'])
    field = run.wait('fileInput', 90, 'Не нашли поле загрузки в TikTok Studio', visible=False)
    name = tiktok_name(run)
    run.say(f'Сессия TikTok действительна{" (" + name + ")" if name else ""} — загружаем ролик целиком…', 0.12)
    field.set_input_files(str(path))
    run.wait('caption', 180, 'TikTok не открыл форму с описанием')
    manual = task.get('confirm') == 'manual'
    notes = []
    caption, limit = clean_caption(task.get('caption')), caption_limit(run)
    if len(caption.encode('utf-16-le')) // 2 > limit:
        caption = clip(caption, limit).rstrip()
        notes.append(f'Описание сокращено до {limit} символов — больше TikTok не принимает.')
    fill_caption(run, caption, manual, notes)
    privacy = task.get('privacy') or 'everyone'
    if not tiktok_privacy(run, privacy):
        if privacy != 'everyone' and not manual:
            raise Fail('Не удалось выбрать «Кто может смотреть» — включите режим «Проверю и опубликую сам»')
        notes.append('Выберите «Кто может смотреть» вручную.' if manual else
                     'Не удалось проверить «Кто может смотреть» — осталось значение TikTok по умолчанию.')
    if task.get('aigc') and not tiktok_aigc(run):
        notes.append('Метку «Создано ИИ» поставить не удалось — включите её в TikTok Studio.')
    if tiktok_hd(run) is False:
        notes.append('«Загрузки в высоком качестве» включить не удалось.')
    posted = tiktok_wait_upload(run)
    warns, results = [], []
    if not posted:
        if caption_match(caption_text(run), squash(caption)) == 'no':
            fill_caption(run, caption, manual, notes)  # форма могла перерисоваться после загрузки
        run.say('Файл загружен — включаем проверки TikTok и ждём их окончания (обычно до 10 минут)…', 0.75)
        results = tiktok_checks(run)
        posted = results is None
        warns, report = checks_report(results or [])
        notes.extend(report)
    if posted:
        run.say('TikTok уже подтвердил публикацию', 0.98)
        manual = True
    elif warns and not manual and run.browser.config.get('unattended'):
        # На сервере некому решить, публиковать ли ролик с замечаниями TikTok.
        raise Fail(f'TikTok нашёл замечания при проверке ({"; ".join(warns)}). На сервере такие ролики агент не публикует — '
                   'опубликуйте его с ПК, чтобы посмотреть замечания в окне браузера')
    elif manual or warns:
        lead = ('Всё заполнено, проверки TikTok закончены' if results else 'Всё заполнено') \
            + ' — проверьте и нажмите «Опубликовать» в окне на ПК.'
        if not manual:
            lead = ('TikTok нашёл замечания при проверке, поэтому агент не публикует сам: посмотрите их '
                    'в окне на ПК и нажмите «Опубликовать» (ждём 30 минут).')
        run.say(' '.join([lead, *notes]), 0.95)
        end = time.time() + MANUAL_TIMEOUT
        while not tiktok_success(run):
            run.check()
            if time.time() > end:
                raise Fail(('' if manual else f'TikTok нашёл замечания при проверке ({"; ".join(warns)}). ')
                           + 'За 30 минут публикацию так и не подтвердили')
            time.sleep(1)
        manual = True
    else:
        run.say('Проверки TikTok закончены — публикуем…' if results else 'Публикуем в TikTok…', 0.95)
        tiktok_post(run)
    url = TIKTOK_URL + name.lstrip('@') if name else None
    return {'url': url, 'account': name, 'manual': manual, 'note': ' '.join(notes)}


def publish(api, task, config):
    platform, jid = task['platform'], task['jid']
    channel = task.get('channel') if task.get('channel') in (platform, platform + '2') else platform  # youtube2 / tiktok2 — второй аккаунт
    base = f'/api/agent/publish/{jid}/{channel}'
    reporter = Reporter(api, base + '/progress', 3)
    work = HERE / 'publish-work' / jid
    work.mkdir(parents=True, exist_ok=True)
    shot, result, failure = None, None, None
    say(f'Публикация в {NAMES[platform]}: {squash(task.get("title") or task.get("caption") or jid)[:80]}')
    try:
        path, _meta = prepare(api, task, reporter, work)
        with Browser(platform, config, channel) as browser:
            run = Run(browser, platform, reporter)
            run.diagnostic_context = {'kind': 'publish', 'id': jid, 'channel': channel}
            try:
                result = (youtube if platform == 'youtube' else tiktok)(run, task, path)
            except Exception as error:
                if not isinstance(error, Cancelled):
                    shot = browser.screenshot()
                    saved = browser.save_page()
                    if saved:
                        say(f'Страница на момент ошибки сохранена: {saved}')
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
    channel = task.get('channel') if task.get('channel') in (platform, platform + '2') else platform
    label = NAMES[platform] + (' 2' if channel.endswith('2') else '')
    server = task.get('where') == 'server'
    say(f'{label}: ' + {'login': 'вход', 'check': 'проверка сессии', 'logout': 'выход', 'transfer': 'перенос сессии на сервер'}.get(kind, kind)
        + (' (браузер сервера)' if server else ''))
    try:
        if kind == 'login':
            result = login(platform, config, reporter, channel)
        elif kind == 'check':
            reporter.set('Проверяем сессию в браузере сервера…' if server else 'Проверяем сессию в браузере на ПК…')
            result = check(platform, config, reporter, channel)
        elif kind == 'transfer':
            result = transfer(platform, config, reporter, channel)
        else:
            result = logout(platform, config, channel)
    except Exception as error:  # noqa: BLE001
        traceback.print_exc()
        result = {'state': 'error', 'message': f'Ошибка агента: {str(error)[:300] or type(error).__name__}'}
    finally:
        reporter.close()
    say(f'{label}: {result.get("message") or ("вход выполнен " + (result.get("account") or "")).strip()}')
    reporter.post(path, {**result, 'final': True})
    return {k: v for k, v in result.items() if k != 'storage'}


def transfer(platform, config, reporter, profile=None):
    """Перенос сессии на сервер: открываем профиль ПК без окна, проверяем вход и отдаём cookies и
    localStorage сайта. Дальше сервер публикует и прогревает в своём браузере, даже когда ПК выключен."""
    channel = profile or platform
    if not profile_dir(channel, config).exists():
        return {'state': 'none', 'message': 'На этом ПК ещё не входили — сначала нажмите «Войти»'}
    reporter.set('Готовим сессию для сервера: проверяем вход в профиле ПК…')
    try:
        with Browser(platform, {**config, 'publishHeadless': True}, channel) as browser:
            name = probe_session(Run(browser, platform, reporter))
            storage = browser.ctx.storage_state()
    except LoginNeeded as error:
        return {'state': 'expired', 'message': str(error)}
    except Fail as error:
        return {'state': 'error', 'message': str(error)}
    origins = [o for o in storage.get('origins') or [] if any(part in o.get('origin', '') for part in ('tiktok', 'youtube', 'google'))]
    return {'state': 'ok', 'account': name, 'message': 'Сессия передана на сервер',
            'storage': {'cookies': storage.get('cookies') or [], 'origins': origins}}


def refuse(api, task, message):
    """Задачу нельзя выполнить (например, не готов браузер): понятная ошибка вместо падения посреди работы."""
    kind = task.get('kind')
    platform = task.get('platform') if task.get('platform') in NAMES else 'tiktok'
    channel = task.get('channel') if task.get('channel') in (platform, platform + '2') else platform
    if kind == 'publish':
        path, body = f'/api/agent/publish/{task["jid"]}/{channel}/fail', {'reason': '', 'message': message}
    elif kind == 'warmup':
        path, body = f'/api/agent/warmup/{task["id"]}/fail', {'reason': '', 'message': message}
    elif kind in ('login', 'check', 'logout', 'transfer'):
        path, body = f'/api/agent/publish/command/{task["id"]}', {'final': True, 'state': 'error', 'message': message[:400]}
    else:
        return
    say(message)
    try:
        api.json('POST', path, body, timeout=60)
    except Exception as error:  # noqa: BLE001
        say(f'Не удалось сообщить об ошибке серверу: {error}')


def handle(api, task, config):
    """Точка входа для render_agent.py: задача из heartbeat (publish / login / check / logout / warmup)."""
    if task.get('kind') == 'publish':
        return publish(api, task, config)
    if task.get('kind') == 'warmup':
        return warmup(api, task, config)
    if task.get('kind') in ('login', 'check', 'logout', 'transfer') and task.get('platform') in NAMES:
        return command(api, task, config)
    say(f'Неизвестная задача публикации: {task.get("kind")}')
    return None


# --------------------------------------------------------------------------- #
# Прогрев TikTok: лента «Для вас» глазами обычного зрителя
# --------------------------------------------------------------------------- #
WATCH_KINDS = ('skip', 'half', 'full', 'halfPlus')
WATCH_NAMES = {'skip': 'пропуск', 'half': 'до середины', 'full': 'целиком', 'halfPlus': 'дальше середины'}
DEFAULT_RULES = {'skip': 30, 'half': 25, 'full': 25, 'halfPlus': 20, 'like': 40, 'comment': 15}
UNKNOWN_DURATION = 15.0  # если плеер не сообщил длину ролика


def plan_watch(duration, rules=None, rng=random, max_watch=240, max_video_duration=30):
    """Сколько смотреть ролик и что с ним сделать. Всё случайно, но по-человечески:

    пропуск — 1–2,5 с; «до середины» — около 50 %; «целиком» — до конца и чуть больше;
    «дальше середины» — половина плюс случайная часть второй половины. Лайк и комментарий
    бывают только у роликов, досмотренных дальше середины: лайк — после середины, комментарий
    (он всегда с лайком) — через пару секунд после лайка."""
    # Ограничение на длину всего ролика важнее вероятностей просмотра и реакций.
    # Проверяем исходную длительность до подстановки UNKNOWN_DURATION (в том числе > часа).
    if (not isinstance(duration, bool) and isinstance(duration, (int, float))
            and math.isfinite(duration) and duration > max_video_duration):
        return {'kind': 'skip', 'duration': duration, 'seconds': 0.0, 'like': False, 'comment': False,
                'likeAt': None, 'commentAt': None, 'tooLong': True}
    rules = {**DEFAULT_RULES, **(rules or {})}
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 1 <= duration <= 3600:
        duration = UNKNOWN_DURATION
    weights = [max(0.0, float(rules.get(kind) or 0)) for kind in WATCH_KINDS]
    kind = rng.choices(WATCH_KINDS, weights=weights)[0] if sum(weights) else 'full'
    if kind == 'skip':
        seconds = min(duration, rng.uniform(1.0, 2.5))
    elif kind == 'half':
        seconds = duration * rng.uniform(0.47, 0.53)
    elif kind == 'full':
        seconds = duration + rng.uniform(0.3, 1.2)
    else:
        seconds = duration * (0.5 + rng.uniform(0.05, 0.5))
    seconds = min(seconds, float(max_watch))
    plan = {'kind': kind, 'duration': round(duration, 2), 'seconds': round(seconds, 2), 'like': False, 'comment': False,
            'likeAt': None, 'commentAt': None}
    half = duration / 2
    if kind in ('full', 'halfPlus') and seconds > half + 1:
        roll = rng.uniform(0, 100)
        comment = roll < rules['comment']
        like = comment or roll < rules['comment'] + rules['like']
        if like:
            plan['like'] = True
            plan['likeAt'] = round(rng.uniform(half + 0.3, max(half + 0.5, seconds - (3.5 if comment else 0.6))), 2)
        if comment:
            plan['comment'] = True
            plan['commentAt'] = round(min(seconds - 0.2, plan['likeAt'] + rng.uniform(1.0, 3.0)), 2)
    return plan


# Ролик на экране: больше всего видимой площади. Его карточку помечаем [data-warmup-item],
# ссылку берём из адреса страницы (просмотр одного ролика) или из карточки в ленте.
CURRENT_JS = r"""() => {
  const vh = innerHeight, vw = innerWidth;
  let best = null, area = 0;
  for (const v of document.querySelectorAll('video')) {
    const r = v.getBoundingClientRect();
    const a = Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0)) * Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0));
    if (a > area) { best = v; area = a; }
  }
  document.querySelectorAll('[data-warmup-item]').forEach(el => el.removeAttribute('data-warmup-item'));
  document.querySelectorAll('[data-warmup-video]').forEach(el => el.removeAttribute('data-warmup-video'));
  if (!best) return null;
  best.setAttribute('data-warmup-video', '');
  // feed-video — только плеер, реакции и автор находятся рядом с ним. closest со всеми
  // вариантами сразу выбирал внутренний плеер и терял кнопки и ссылку на ролик.
  // В полноэкранной ленте плеер и общая панель реакций живут в anchoring-player-column.
  const anchored = best.closest('[data-e2e="anchoring-player-column"]');
  const article = best.closest('article, [data-e2e="recommend-list-item-container"]');
  const card = anchored || article
    || best.closest('[class*="DivItemContainer"]') || best.closest('[data-e2e="feed-video"]')
    || best.parentElement?.parentElement?.parentElement || best.parentElement;
  card.setAttribute('data-warmup-item', '');
  const wrap = best.closest('[id^="xgwrapper-"]') || card.querySelector('[id^="xgwrapper-"]');
  const id = wrap && (wrap.id.match(/(\d{8,})$/) || [])[1];
  const meta = anchored?.querySelector('[data-e2e="anchoring-chrome-host"]') || article || card;
  const shownId = meta.querySelector('[data-more-menu-item-id]')?.getAttribute('data-more-menu-item-id');
  if (id && shownId && id !== shownId) return null; // общая панель ещё относится к предыдущему ролику
  const clean = h => { const u = new URL(h, location.href); return u.origin + u.pathname; };
  let url = /^\/@[^/]+\/video\/\d+/.test(location.pathname) ? clean(location.href) : '';
  if (!url) {
    const links = [...card.querySelectorAll('a[href*="/video/"]')];
    const link = id ? links.find(a => (a.getAttribute('href') || '').split('?')[0].endsWith('/video/' + id)) : links[0];
    if (link) url = clean(link.getAttribute('href'));
  }
  if (!url) {
    // Плеер TikTok: id="xgwrapper-<n>-<id ролика>", автор — ссылка на профиль /@ник.
    // Не берём автора из всей колонки: там есть предварительно загруженные ролики и LIVE.
    const author = meta.querySelector('[data-e2e="video-author-uniqueid"], a[href^="/@"]:not([href*="/live"]):not([href*="/video/"])');
    const name = author && ((author.getAttribute('href') || '').match(/^\/@([^/?]+)/) || [null, (author.textContent || '').trim()])[1];
    if (id && name) url = location.origin + '/@' + name.replace(/^@/, '') + '/video/' + id;
  }
  return {url, key: url || best.currentSrc || best.src || '', duration: isFinite(best.duration) ? best.duration : 0,
          ready: best.readyState, paused: best.paused, time: best.currentTime};
}"""
PLAY_JS = """() => { const v = document.querySelector('video[data-warmup-video]'); if (!v || !v.paused) return;
  v.play().catch(() => { v.muted = true; v.play().catch(() => {}); }); }"""
SCROLL_NEXT_JS = """() => { const cards = [...document.querySelectorAll('video')];
  const current = document.querySelector('video[data-warmup-video]'); const i = cards.indexOf(current);
  const next = cards[i + 1]; if (!next) return false; next.scrollIntoView({behavior: 'smooth', block: 'center'}); return true; }"""
LIKED_JS = """el => { const b = el.closest('button, [role="button"]') || el;
  const v = b.getAttribute('aria-pressed') ?? el.getAttribute('aria-pressed'); return v === null ? null : v === 'true'; }"""


def current_video(run, wait=4.0):
    """Ролик на экране: {url, key, duration, …}; ждём, пока плеер узнает длительность."""
    end = time.time() + wait
    info = None
    while True:
        run.check()
        try:
            info = run.page.evaluate(CURRENT_JS)
        except Exception:  # noqa: BLE001 — страница перерисовывается
            info = None
        if (info and info.get('duration')) or time.time() > end:
            return info
        time.sleep(0.3)


def warmup_issue(run, message):
    """Неудачная реакция видна в журнале и итогах, а не превращается молча в нулевой счётчик."""
    warnings = getattr(run, 'warmup_warnings', None)
    if warnings is None:
        warnings = run.warmup_warnings = []
    if message not in warnings and len(warnings) < 5:
        warnings.append(message)
        run.say(message)
        if run.reporter:
            run.reporter.update(warnings=list(warnings))
    return False


class WarmupReaction:
    """Подтверждение конкретной реакции по завершённому запросу сайта, без хранения cookies."""

    def __init__(self, run, kind, video_id, text=None):
        self.run, self.kind, self.video_id, self.text = run, kind, video_id, text
        self.path = '/api/commit/item/digg/' if kind == 'like' else '/api/comment/publish/'
        origin = urllib.parse.urlsplit(run.page.url)
        self.origin = (origin.scheme, origin.netloc)
        self.pending, self.outcome, self.processing = [], {}, False
        self.listeners = {'request': self.requested, 'requestfinished': self.finished, 'requestfailed': self.failed}

    def __enter__(self):
        for event, listener in self.listeners.items():
            self.run.page.on(event, listener)
        return self

    def __exit__(self, *exc):
        for event, listener in self.listeners.items():
            self.run.page.remove_listener(event, listener)

    def record(self, phase):
        self.run.browser.record(self.kind, phase=phase, videoId=self.video_id, **self.outcome)

    def requested(self, request):
        target = urllib.parse.urlsplit(request.url)
        if ((target.scheme, target.netloc) != self.origin or target.path != self.path or request.method != 'POST'):
            return
        fields = urllib.parse.parse_qs(target.query)
        fields.update(urllib.parse.parse_qs(request.post_data or ''))
        if fields.get('aweme_id', fields.get('item_id')) != [self.video_id]:
            return
        if self.kind == 'like' and fields.get('type') != ['1']:
            return
        if self.kind == 'comment' and fields.get('text') != [self.text]:
            return
        self.pending.append(request)
        self.record('request')

    def finished(self, request):
        if request not in self.pending or self.outcome or self.processing:
            return
        self.processing = True
        result = {'accepted': False}
        try:
            response = request.response()
            result['httpStatus'] = response.status
            result['contentType'] = response.headers.get('content-type', '')[:120]
            body = response.body()
            result['bodyBytes'] = len(body)
            data = json.loads(body)
            code = data.get('status_code')
            result['statusCode'] = debug_text(code)[:80] if isinstance(code, str) else code if type(code) is int else None
            result['statusMessage'] = debug_text(data.get('status_msg', ''))[:250]
            accepted = response.ok and type(code) is int and code == 0
            if self.kind == 'like':
                state = data.get('is_digg')
                result['isDigg'] = state if type(state) is int and state in (0, 1) else None
                # В клиенте TikTok is_digg === запрошенному type означает откат через 3 с.
                result['accepted'] = accepted and state in (None, 0, '0', False)
            else:
                comment = data.get('comment') or {}
                cid = str(comment.get('cid') or '')
                result['commentId'] = cid if re.fullmatch(r'[1-9]\d{0,39}', cid) else None
                result['accepted'] = bool(accepted and result['commentId']
                    and comment.get('text') == self.text
                    and str(comment.get('aweme_id', self.video_id)) == self.video_id)
        except Exception as error:  # noqa: BLE001 — пустой/не-JSON ответ не подтверждает реакцию
            result.update(error='invalid-response', errorType=type(error).__name__, errorDetail=debug_text(error)[:300])
        self.outcome.update(result)
        self.record('response')

    def failed(self, request):
        if request in self.pending and not self.outcome:
            self.outcome.update(accepted=False, error='request-failed', errorDetail=debug_text(request.failure))
            self.record('response')

    def warning(self):
        result = self.outcome
        detail = f"HTTP {result.get('httpStatus', '—')}, код {result.get('statusCode', '—')}"
        if result.get('bodyBytes') == 0:
            detail += ', пустой ответ'
        name = 'Лайк' if self.kind == 'like' else 'Комментарий'
        return f'{name} не подтверждён TikTok ({detail})'


def warmup_like(run):
    """Считаем лайк только после ответа API, а не оптимистичного сердечка в DOM."""
    run.check()
    run.guard()
    video = current_video(run, wait=0)
    url = (video or {}).get('url', '')
    item = run.find('warmupLike')
    if not item:
        return warmup_issue(run, 'Лайк не поставлен: не найдена кнопка у текущего ролика')
    match = re.search(r'/video/(\d+)$', url)
    if not match:
        return warmup_issue(run, 'Лайк не поставлен: не удалось определить текущий ролик')
    video_id = match[1]
    attempts = getattr(run, 'warmup_like_attempts', None)
    if attempts is None:
        attempts = run.warmup_like_attempts = set()
    if video_id in attempts:
        return False  # не повторяем сомнительный клик после комментария
    try:
        state = item.evaluate(LIKED_JS)
        if state is True:
            return False
        if state is None:
            return warmup_issue(run, 'Лайк не поставлен: неизвестно текущее состояние кнопки')
        attempts.add(video_id)
        with WarmupReaction(run, 'like', video_id) as reaction:
            # Один клик: повтор при сетевой ошибке может снять уже принятый лайк.
            item.click(timeout=4000)
            end = time.time() + 8
            confirmed_at = None
            while time.time() < end:
                run.check()
                run.page.wait_for_timeout(200)
                run.guard()
                if reaction.outcome and not reaction.outcome['accepted']:
                    return warmup_issue(run, reaction.warning())
                current = current_video(run, wait=0)
                if not current or current.get('url') != url:
                    return warmup_issue(run, 'Лайк не подтверждён: текущий ролик изменился')
                if reaction.outcome.get('accepted') and item.evaluate(LIKED_JS) is True:
                    confirmed_at = confirmed_at or time.time()
                    if time.time() - confirmed_at >= 3.2:
                        reaction.record('confirmed')
                        return True
                else:
                    confirmed_at = None
            reaction.record('unconfirmed')
            return warmup_issue(run, 'Лайк не подтверждён: нет успешного ответа TikTok и активного сердечка')
    except Fail:
        raise
    except Exception:  # noqa: BLE001
        run.check()
        run.guard()
        return warmup_issue(run, 'Лайк не поставлен: кнопка недоступна или страница изменилась')


def warmup_comment(run, text):
    """Недоступный комментарий — предупреждение, а не обрыв всего прогрева."""
    try:
        return _warmup_comment(run, text)
    except Fail:
        raise  # отмена, закрытый браузер и необходимость входа остаются причинами остановки
    except Exception:  # noqa: BLE001 — поле/кнопка могут исчезнуть или перестать отвечать
        run.check()
        run.guard()  # капча или истёкшая сессия не должны превращаться в обычный пропуск
        return warmup_issue(run, 'Комментарий не подтверждён: поле ввода или кнопка недоступны; прогрев продолжается')


def _warmup_comment(run, text):
    """Комментарий — ссылка на текущее видео. Если поле комментариев закрыто — открываем его."""
    run.check()
    run.guard()
    initial = current_video(run, wait=0)
    field = run.find('warmupCommentInput')
    if not field:
        opener = run.find('warmupCommentOpen')
        if not opener:
            return warmup_issue(run, 'Комментарий не отправлен: не найдена кнопка комментариев у текущего ролика')
        opener.click(timeout=4000)
        end = time.time() + 8
        while not field and time.time() < end:
            run.check()
            run.guard()
            time.sleep(0.4)
            field = run.find('warmupCommentInput')
    if not field:
        return warmup_issue(run, 'Комментарий не отправлен: TikTok не открыл поле ввода')
    # Draft.js поддерживает fill: Playwright фокусирует именно редактор и вставляет
    # текст через input. Клик по его центру в ленте TikTok может зависнуть на 15 с
    # из-за перекрытия/перерисовки; глобальная клавиатура тогда получает неверный фокус.
    run.browser.record('comment', phase='fill', url=debug_url(run.page.url))
    field.fill(text, timeout=5000)
    if (field.inner_text(timeout=1000) or '').strip() != text.strip():
        return warmup_issue(run, 'Комментарий не отправлен: TikTok не принял текст в поле ввода')
    run.sleep(random.uniform(0.6, 1.4))
    run.guard()
    post = run.find('warmupCommentPost')
    if not post or not enabled(post):
        return warmup_issue(run, 'Комментарий не отправлен: кнопка отправки недоступна')
    video = current_video(run, wait=0)
    url = (video or {}).get('url', '')
    if not initial or initial.get('url') != url:
        return warmup_issue(run, 'Комментарий не отправлен: текущий ролик изменился')
    match = re.search(r'/video/(\d+)$', url)
    if not match:
        return warmup_issue(run, 'Комментарий не отправлен: не удалось определить текущий ролик')
    attempts = getattr(run, 'warmup_comment_attempts', None)
    if attempts is None:
        attempts = run.warmup_comment_attempts = set()
    key = (match[1], text)
    if key in attempts:
        return False
    attempts.add(key)
    with WarmupReaction(run, 'comment', match[1], text) as reaction:
        run.browser.record('comment', phase='submit', videoId=match[1])
        post.click(timeout=4000)
        end = time.time() + 10
        while time.time() < end:
            run.check()
            run.page.wait_for_timeout(200)
            run.guard()
            if reaction.outcome:
                if not reaction.outcome['accepted']:
                    return warmup_issue(run, reaction.warning())
                current = current_video(run, wait=0)
                if not current or current.get('url') != url:
                    return warmup_issue(run, 'Комментарий не подтверждён: текущий ролик изменился')
                if not (field.inner_text(timeout=1000) or '').strip():
                    reaction.record('confirmed')
                    return True
        reaction.record('unconfirmed')
        return warmup_issue(run, 'Комментарий не подтверждён: нет успешного ответа TikTok и очищенного поля ввода')


def next_video(run, key, seen=()):
    """Следующий ролик: стрелка вниз, кнопка «следующий», прокрутка карточки, колесо мыши.
    Засчитывается только новый ролик: вернуться к уже просмотренному (лента дёрнулась назад) — не успех."""
    seen = set(seen) | {key}
    try:
        run.page.evaluate('() => document.activeElement && document.activeElement.blur()')
    except Exception:  # noqa: BLE001
        pass
    steps = [lambda: run.page.keyboard.press('ArrowDown'),
             lambda: run.tap(run.find('warmupNext')) if run.find('warmupNext') else None,
             lambda: run.page.evaluate(SCROLL_NEXT_JS),
             lambda: run.page.mouse.wheel(0, 900)]
    for step in steps * 2:  # два круга: лента могла «дёрнуться» назад
        try:
            step()
        except Cancelled:
            raise
        except Exception:  # noqa: BLE001 — пробуем следующий способ
            continue
        end = time.time() + 3
        while time.time() < end:
            run.check()
            time.sleep(0.3)
            info = current_video(run, wait=0)
            if info and info.get('key') and info['key'] not in seen:
                return True
    raise Fail('Лента TikTok не листается — сайт поменял вёрстку (селекторы warmup* в selectors.json)')


def open_feed(run, config):
    run.goto(config.get('warmupFeed') or run.site['feed'])
    run.sleep(2)
    run.guard()
    name = tiktok_name(run)
    if not name and run.find('warmupLoggedOut'):
        raise LoginNeeded('TikTok: сессия истекла — войдите заново')
    end = time.time() + 30
    while not current_video(run, wait=0):
        run.check()
        run.guard()
        if time.time() > end:
            raise Fail('Лента TikTok не загрузилась за 30 с')
        # В ленте встречаются фото без video. Переходим к следующей публикации,
        # не выдавая время ожидания фотографии за просмотр видеоролика.
        next_button = run.find('warmupNext')
        if next_button and enabled(next_button):
            run.tap(next_button)
            run.sleep(1)
        time.sleep(0.5)
    return name


def watch(run, plan, stats, deadline, limits, url):
    """Смотрит ролик по плану; лайк и комментарий — в назначенные секунды. Возвращает фактическое время."""
    start = time.time()
    actions = []
    if plan['like'] and stats['likes'] < limits.get('likes', 60):
        actions.append((plan['likeAt'], 'like'))
    if plan['comment'] and url and stats['comments'] < limits.get('comments', 10):
        actions.append((plan['commentAt'], 'comment'))
    elif plan['comment'] and not url:
        warmup_issue(run, 'Комментарий пропущен: не удалось определить ссылку на текущий ролик')
    liked = False
    for moment, action in actions + [(plan['seconds'], 'end')]:
        wait = start + moment - time.time()
        if wait > 0:
            run.sleep(max(0.0, min(wait, deadline - time.time())))
        if time.time() >= deadline:
            break
        if action == 'like':
            liked = warmup_like(run)
            stats['likes'] += int(liked)
        elif action == 'comment':
            if warmup_comment(run, url):
                stats['comments'] += 1
                # Комментарий всегда вместе с лайком: если лайк не поставили раньше — ставим сейчас.
                if not liked and stats['likes'] < limits.get('likes', 60):
                    stats['likes'] += int(warmup_like(run))
    return time.time() - start


def warmup(api, task, config):
    """Сеанс прогрева: листаем ленту до автоотключения или команды «стоп» с сервера."""
    sid = task['id']
    channel = task.get('channel') if task.get('channel') in ('tiktok', 'tiktok2') else 'tiktok'
    label = NAMES['tiktok'] + (' 2' if channel == 'tiktok2' else '')
    base = f'/api/agent/warmup/{sid}'
    reporter = Reporter(api, base + '/progress', 5)
    rules, limits = task.get('rules') or {}, task.get('limits') or {}
    deadline = time.time() + float(task.get('seconds') or 1800)
    stats = {'videos': 0, 'skip': 0, 'half': 0, 'full': 0, 'halfPlus': 0, 'likes': 0, 'comments': 0, 'watchedSeconds': 0.0}
    failure, reason = None, ''
    warnings = []
    rng = random.Random()
    seen = set()  # ролики этого сеанса: к ним не возвращаемся
    say(f'{label}: прогрев на {round((deadline - time.time()) / 60)} мин')
    try:
        with Browser('tiktok', config, channel) as browser:
            run = Run(browser, 'tiktok', reporter)
            run.warmup_warnings = warnings
            run.diagnostic_context = {'kind': 'warmup', 'id': sid, 'channel': channel,
                                      'rules': rules, 'limits': limits, 'stats': stats, 'phase': 'open_feed'}
            run.say(f'{label}: открываем ленту «Для вас»')
            open_feed(run, config)
            while True:
                if time.time() >= deadline:
                    reason = 'Время вышло (автоотключение)'
                    break
                run.check()
                run.guard()
                info = current_video(run)
                if not info or not info.get('key'):
                    raise Fail('Не удалось определить текущий ролик TikTok — просмотр и реакции не засчитаны')
                max_duration = limits.get('maxVideoDuration', 30)
                plan = plan_watch(info.get('duration'), rules, rng, limits.get('maxWatch', 240), max_duration)
                run.diagnostic_context.update(video=info, plan=plan, phase='watch')
                url = info.get('url') or ''
                seen.add(info.get('key'))
                likes, comments = stats['likes'], stats['comments']
                reporter.update(stats=dict(stats), url=url)
                if plan.get('tooLong'):
                    run.say(f'{label}: ролик {stats["videos"] + 1} — сразу пропущен: '
                            f'длительность {plan["duration"]:g} с больше лимита {max_duration:g} с')
                    watched = 0.0
                else:
                    try:
                        run.page.evaluate(PLAY_JS)
                    except Exception:  # noqa: BLE001
                        pass
                    run.say(f'{label}: ролик {stats["videos"] + 1} — {WATCH_NAMES[plan["kind"]]} ({plan["seconds"]:.0f} с из {plan["duration"]:.0f})')
                    watched = watch(run, plan, stats, deadline, limits, url)
                stats['videos'] += 1
                stats[plan['kind']] += 1
                stats['watchedSeconds'] = round(stats['watchedSeconds'] + watched, 1)
                done = [text for text, flag in (('лайк', stats['likes'] > likes), ('комментарий', stats['comments'] > comments)) if flag]
                if done:
                    say(f'{label}: {" и ".join(done)} — {url}')
                reporter.update(stats=dict(stats), url=url)
                if time.time() >= deadline:
                    continue
                if not plan.get('tooLong'):
                    run.sleep(rng.uniform(0.4, 1.8))  # длинные ролики листаем без задержки
                run.diagnostic_context['phase'] = 'next_video'
                next_video(run, info.get('key'), seen)
    except Cancelled:
        reason = reporter.reason or 'Остановлено'
    except LoginNeeded as error:
        failure = {'reason': 'login', 'message': str(error)}
    except Fail as error:
        failure = {'reason': error.reason, 'message': str(error)}
    except Exception as error:  # noqa: BLE001 — любая ошибка должна дойти до приложения
        traceback.print_exc()
        text = str(error).strip().splitlines()[0][:300] if str(error).strip() else type(error).__name__
        failure = {'reason': '', 'message': f'Ошибка агента: {text}'}
    finally:
        reporter.close()
    summary = f'роликов {stats["videos"]}, лайков {stats["likes"]}, комментариев {stats["comments"]}'
    if failure:
        say(f'{label}: прогрев прерван — {failure["message"]} ({summary})')
        reporter.post(base + '/fail', {**failure, 'stats': stats, 'warnings': warnings})
    else:
        say(f'{label}: прогрев закончен — {reason}; {summary}')
        reporter.post(base + '/done', {'reason': reason, 'stats': stats, 'warnings': warnings})
    return stats, failure
