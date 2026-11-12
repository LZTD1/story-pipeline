"""Браузер для экспорта видео, публикации и прогрева: проверка и установка Playwright и Chromium.

Один файл на сервере и в агенте на ПК (входит в архив агента). Перед каждым действием с браузером
вызывается ensure(): если чего-то не хватает — ставим сами, а если не получилось — DependencyMissing
с понятным текстом и командами, которые нужно выполнить.

Что ставится автоматически:
  * Python-пакет playwright нужной версии — в виртуальное окружение (агент на ПК) или, если сервер
    запущен системным Python, в отдельную папку server/.pydeps (pip --target): права root не нужны,
    системный Python не меняется (PEP 668);
  * браузер Chromium — `python -m playwright install chromium` (в домашнюю папку пользователя);
  * системные библиотеки Chromium на Linux — `playwright install-deps chromium`, только если процесс
    запущен от root или есть sudo без пароля; иначе — инструкция для администратора.
Google Chrome (нужен для воспроизведения роликов TikTok при прогреве на сервере: Chromium без
H.264/AAC) ставится так же, только при root/sudo, и не обязателен."""
import importlib
import importlib.metadata
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

PLAYWRIGHT_VERSION = '1.64.1'
HERE = Path(__file__).resolve().parent
DEPS_DIR = HERE / '.pydeps'
WINDOWS = os.name == 'nt'
LOCK = threading.RLock()          # одна проверка/установка за раз (может идти минуты)
STATE_LOCK = threading.Lock()     # короткий: чтение состояния не ждёт установку
STATE = {'status': 'unknown', 'message': '', 'fix': [], 'playwright': '', 'chromium': '', 'chrome': '', 'checkedAt': 0}
CHECK_TTL = 600  # успешная проверка действует 10 минут — не запускаем браузер перед каждым действием


class DependencyMissing(RuntimeError):
    """Не хватает зависимости, поставить автоматически не получилось. fix — команды для исправления."""

    def __init__(self, message, fix=()):
        super().__init__(message)
        self.fix = list(fix)

    def text(self):
        return str(self) + (' Как исправить: ' + ' ; '.join(self.fix) if self.fix else '')


def in_venv():
    return sys.prefix != getattr(sys, 'base_prefix', sys.prefix)


def activate():
    """Пакеты из server/.pydeps видны этому процессу и дочерним (python -m playwright …)."""
    if DEPS_DIR.is_dir() and str(DEPS_DIR) not in sys.path:
        sys.path.insert(0, str(DEPS_DIR))
        importlib.invalidate_caches()


def child_env():
    env = dict(os.environ)
    if DEPS_DIR.is_dir():
        env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(DEPS_DIR), env.get('PYTHONPATH', '')]))
    return env


def python_cmd():
    if in_venv():
        return f'"{sys.executable}"'  # агент на ПК: Python из его .venv
    return 'py -3.12' if WINDOWS else 'python3'


def playwright_version():
    activate()
    try:
        importlib.import_module('playwright')
        return importlib.metadata.version('playwright')
    except Exception:  # noqa: BLE001 — нет пакета или повреждён
        return ''


def _run(args, timeout, log=None, env=None):
    if log:
        log('  $ ' + ' '.join(str(a) for a in args))
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, env=env or child_env())


PROBE = '''import os, sys
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    path = os.environ.get("STORY_CHROMIUM") or p.chromium.executable_path
    print(path)
    if not os.path.exists(path):
        sys.exit(3)
    browser = p.chromium.launch(executable_path=path, headless=True, args=["--no-sandbox"] if hasattr(os, "geteuid") and os.geteuid() == 0 else [])
    page = browser.new_page(); page.set_content("<p>ok</p>"); browser.close()
'''


def probe_chromium(log=None):
    """(путь, ошибка): Chromium Playwright установлен и запускается? Проверка — отдельным процессом."""
    try:
        result = _run([sys.executable, '-c', PROBE], 120, log)
    except (OSError, subprocess.SubprocessError) as error:
        return '', f'{type(error).__name__}: {error}'
    path = (result.stdout or '').strip().splitlines()[-1:] or ['']
    if result.returncode == 0:
        return path[0], ''
    if result.returncode == 3:
        return '', 'Chromium для Playwright не скачан'
    lines = [line for line in (result.stderr or '').splitlines() if line.strip()]
    detail = next((line for line in lines if 'error' in line.lower() or 'missing' in line.lower()), lines[-1] if lines else '')
    return '', detail.strip()[:400] or f'код выхода {result.returncode}'


def chrome_path():
    """Google Chrome из системы (на сервере нужен прогреву TikTok: в Chromium нет кодеков H.264/AAC)."""
    candidates = []
    if WINDOWS:
        for env in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
            if os.environ.get(env):
                candidates.append(Path(os.environ[env]) / 'Google' / 'Chrome' / 'Application' / 'chrome.exe')
    candidates += [Path('/opt/google/chrome/chrome'), Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')]
    for name in ('google-chrome', 'google-chrome-stable'):
        if shutil.which(name):
            candidates.append(Path(shutil.which(name)))
    return next((str(path) for path in candidates if path.exists()), '')


def can_admin():
    """Можно ли ставить системные пакеты: root или sudo без пароля (только Linux)."""
    if WINDOWS or platform.system() != 'Linux':
        return None
    if os.geteuid() == 0:
        return []
    sudo = shutil.which('sudo')
    if sudo and subprocess.run([sudo, '-n', 'true'], capture_output=True, timeout=10).returncode == 0:
        return [sudo, '-n', 'env', f'PYTHONPATH={child_env().get("PYTHONPATH", "")}']
    return None


def target_hint():
    return f'--target {DEPS_DIR}' if not in_venv() else ''


PIP_ZIPAPP = 'https://bootstrap.pypa.io/pip/pip.pyz'  # официальный pip одним файлом — если в системном Python нет pip


def pip_command(log=None):
    """pip этого Python, а если его нет (часто на Ubuntu без python3-pip) — официальный pip.pyz."""
    try:
        if _run([sys.executable, '-m', 'pip', '--version'], 60).returncode == 0:
            return [sys.executable, '-m', 'pip']
    except (OSError, subprocess.SubprocessError):
        pass
    zipapp = HERE / '.pip.pyz'
    if not zipapp.is_file():
        import urllib.request
        if log:
            log('  в этом Python нет pip — скачиваем официальный pip.pyz')
        request = urllib.request.Request(PIP_ZIPAPP, headers={'User-Agent': 'StoryPipeline'})
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
        partial = zipapp.with_suffix('.part')
        partial.write_bytes(data)
        partial.replace(zipapp)
    return [sys.executable, str(zipapp)]


def install_playwright(log=None):
    """pip install playwright: в venv агента — как обычно, на сервере с системным Python — в server/.pydeps."""
    detail, result = '', None
    try:
        command = [*pip_command(log), 'install', '--disable-pip-version-check', '-q', f'playwright=={PLAYWRIGHT_VERSION}']
        if not in_venv():
            DEPS_DIR.mkdir(parents=True, exist_ok=True)
            command += ['--target', str(DEPS_DIR), '--upgrade']  # --target не трогает системный Python (PEP 668)
        result = _run(command, 900, log)
        detail = ((result.stderr or result.stdout or '').strip().splitlines() or [''])[-1]
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        detail = f'{type(error).__name__}: {error}'
    if result is None or result.returncode != 0:
        fix = [f'{python_cmd()} -m pip install {target_hint()} playwright=={PLAYWRIGHT_VERSION}'.replace('  ', ' ')]
        if not WINDOWS:
            fix.insert(0, 'sudo apt install -y python3-pip')
        raise DependencyMissing(f'Не удалось установить Python-пакет Playwright. {detail[:300]}', fix)
    importlib.invalidate_caches()
    activate()


def install_chromium(log=None):
    try:
        result = _run([sys.executable, '-m', 'playwright', 'install', 'chromium'], 1800, log)
    except (OSError, subprocess.SubprocessError) as error:
        raise DependencyMissing(f'Не удалось скачать Chromium для Playwright: {error}',
                                [f'{python_cmd()} -m playwright install chromium']) from error
    if result.returncode != 0:
        detail = ((result.stderr or result.stdout or '').strip().splitlines() or [''])[-1]
        raise DependencyMissing(f'Не удалось скачать Chromium для Playwright: {detail[:300]}',
                                [f'{python_cmd()} -m playwright install chromium'])


def install_system_libs(what='chromium', log=None):
    """Системные библиотеки Chromium (или Google Chrome) на Linux — только с root / sudo без пароля."""
    prefix = can_admin()
    action = ['install-deps', 'chromium'] if what == 'chromium' else ['install', 'chrome']
    manual = f'sudo PYTHONPATH={DEPS_DIR} {python_cmd()} -m playwright {" ".join(action)}' if not in_venv() \
        else f'sudo {sys.executable} -m playwright {" ".join(action)}'
    if prefix is None:
        raise DependencyMissing('Для установки системных пакетов браузера нужны права администратора', [manual])
    result = _run([*prefix, sys.executable, '-m', 'playwright', *action], 1800, log)
    if result.returncode != 0:
        detail = ((result.stderr or result.stdout or '').strip().splitlines() or [''])[-1]
        raise DependencyMissing(f'Не удалось установить системные пакеты браузера: {detail[:300]}', [manual])


def snapshot():
    with STATE_LOCK:
        return dict(STATE, fix=list(STATE['fix']))


def _set(**values):
    with STATE_LOCK:
        STATE.update(values)
        return dict(STATE, fix=list(STATE['fix']))


def ensure(install=True, log=None, want_chrome=False, force=False):
    """Playwright и рабочий Chromium (и, если want_chrome=True, попытка поставить Google Chrome).

    Возвращает snapshot(). DependencyMissing — не хватает и поставить не удалось (текст + команды)."""
    log = log or (lambda text: print(text, flush=True))
    current = snapshot()
    if not force and current['status'] == 'ok' and time.time() - current['checkedAt'] < CHECK_TTL and (current['chrome'] or not want_chrome):
        return current
    with LOCK:
        current = snapshot()  # пока ждали, другой поток мог всё проверить и поставить
        if not force and current['status'] == 'ok' and time.time() - current['checkedAt'] < CHECK_TTL and (current['chrome'] or not want_chrome):
            return current
        _set(status='checking', message='Проверяем Playwright и браузер…')
        try:
            version = playwright_version()
            if version and version != PLAYWRIGHT_VERSION and install:
                log(f'Playwright {version} — ставим версию {PLAYWRIGHT_VERSION}, как у сервера и агента')
                _set(status='installing', message=f'Обновляем Playwright до {PLAYWRIGHT_VERSION}…')
                install_playwright(log)
                version = playwright_version()
            if not version:
                if not install:
                    raise DependencyMissing('Не установлен Python-пакет Playwright',
                                            [f'{python_cmd()} -m pip install {target_hint()} playwright=={PLAYWRIGHT_VERSION}'.replace('  ', ' ')])
                log('Нет Playwright — устанавливаем автоматически (один раз, 1–3 минуты)…')
                _set(status='installing', message='Устанавливаем Playwright (один раз, 1–3 минуты)…')
                install_playwright(log)
                version = playwright_version()
                if not version:
                    raise DependencyMissing('Playwright установлен, но не импортируется этим Python',
                                            [f'{python_cmd()} -m pip install {target_hint()} playwright=={PLAYWRIGHT_VERSION}'.replace('  ', ' ')])
            path, error = probe_chromium()
            if not path and install and 'не скачан' in error:
                log('Нет Chromium для Playwright — скачиваем (один раз, ~150 МБ)…')
                _set(status='installing', message='Скачиваем Chromium для Playwright (один раз, ~150 МБ)…')
                install_chromium(log)
                path, error = probe_chromium()
            if not path and install and not WINDOWS and error:
                log('Chromium не запускается — ставим системные библиотеки…')
                _set(status='installing', message='Ставим системные библиотеки Chromium…')
                install_system_libs('chromium', log)
                path, error = probe_chromium()
            if not path:
                fix = [f'{python_cmd()} -m playwright install chromium']
                if not WINDOWS:
                    fix.append(f'sudo PYTHONPATH={DEPS_DIR} {python_cmd()} -m playwright install-deps chromium' if not in_venv()
                               else f'sudo {sys.executable} -m playwright install-deps chromium')
                raise DependencyMissing(f'Chromium для Playwright не запускается: {error}', fix)
            chrome = chrome_path() or ''
            if want_chrome and install and not chrome and not WINDOWS and can_admin() is not None:
                try:
                    log('Ставим Google Chrome (ролики TikTok в Chromium без кодеков не воспроизводятся)…')
                    _set(status='installing', message='Ставим Google Chrome…')
                    install_system_libs('chrome', log)
                    chrome = chrome_path() or ''
                except DependencyMissing as error:
                    log(f'Google Chrome не поставлен: {error.text()}')
            return _set(status='ok', message='', fix=[], playwright=version, chromium=path, chrome=chrome, checkedAt=time.time())
        except DependencyMissing as error:
            _set(status='error', message=str(error), fix=error.fix, checkedAt=time.time())
            raise
        except (OSError, subprocess.SubprocessError) as error:
            missing = DependencyMissing(f'Проверка браузера не удалась: {error}', [f'{python_cmd()} -m playwright install chromium'])
            _set(status='error', message=str(missing), fix=missing.fix, checkedAt=time.time())
            raise missing from error


def prepare_async(want_chrome=False):
    """Проверка (и установка) в фоне при запуске сервера: к первому действию браузер уже готов."""
    def run():
        try:
            ensure(want_chrome=want_chrome)
        except DependencyMissing as error:
            print('Браузер для экспорта и публикации не готов: ' + error.text(), flush=True)
        except Exception as error:  # noqa: BLE001
            print(f'Проверка браузера: {type(error).__name__}: {error}', flush=True)
    threading.Thread(target=run, daemon=True, name='browser-runtime').start()


def summary():
    """Коротко для heartbeat агента и API: что готово, что нет и как исправить."""
    state = snapshot()
    return {'status': state['status'], 'ok': state['status'] == 'ok', 'message': state['message'][:400],
            'fix': state['fix'][:4], 'playwright': state['playwright'], 'chromium': bool(state['chromium']),
            'chrome': bool(state['chrome']), 'checkedAt': state['checkedAt']}


if __name__ == '__main__':
    try:
        print(ensure(force=True, want_chrome='--chrome' in sys.argv))
    except DependencyMissing as failure:
        raise SystemExit(failure.text())
