"""Story Studio — агент рендера видео на ПК.

Запуск: start-agent.bat (или .venv\\Scripts\\python render_agent.py).
Быстрый запуск после перезагрузки: cd /d "%USERPROFILE%\\StoryStudioRender" && start-agent.bat
Агент сам обращается к серверу: забирает задание «Собрать видео на ПК», рисует
кадры тем же кодом, что и сервер (video_export.py), склеивает MP4, проверяет его
и сохраняет только на этом компьютере — в «Видео\\StoryStudio». На сервер видео
не загружается: приложение узнаёт лишь, что ролик готов и куда он сохранён.
Также публикует ролики в YouTube Shorts и TikTok через браузер на этом ПК (publish_agent.py).
Нужны Python 3.10+, FFmpeg в PATH и `python -m playwright install chromium`."""
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import video_export as video  # noqa: E402

PROTOCOL = 1
CONFIG = HERE / 'agent.json'
JOBS = HERE / 'jobs'
UPDATE_EXIT = 3  # start-agent.bat перезапускает агента после самообновления
# Файлы, по которым считается версия агента. Список один на сервер и на ПК (agent_hub.AGENT_FILES берёт его
# отсюда): если бы сервер считал версию по другому набору файлов, версии не совпали бы никогда и агент
# обновлялся бы по кругу.
FILES = ('render_agent.py', 'video_export.py', 'shorts.py', 'publish_agent.py', 'browser_runtime.py')
UPDATE_STATE = HERE / 'update-state.json'  # до какой версии сервера агент обновлялся последний раз
UPDATE_RETRY = 10 * 60  # не совпала версия после обновления — следующая попытка не раньше чем через 10 минут


def say(text):
    print(time.strftime('[%H:%M:%S] ') + text, flush=True)


def version():
    digest = hashlib.sha256()
    for name in FILES:  # недостающий файл = другая версия → агент докачает его сам
        path = HERE / name
        digest.update(path.read_bytes() if path.exists() else b'')
    return digest.hexdigest()[:12]


def gpu_name():
    try:
        out = subprocess.run(['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
        return out.stdout.strip().splitlines()[0] if out.returncode == 0 and out.stdout.strip() else ''
    except (OSError, subprocess.SubprocessError):
        return ''


class Api:
    def __init__(self, server, key):
        self.server, self.key = server.rstrip('/'), key

    def call(self, method, path, body=None, *, timeout=60, length=None, ctype='application/json'):
        headers = {'Authorization': 'Bearer ' + self.key, 'User-Agent': 'StoryStudioAgent/' + str(PROTOCOL)}
        data = body
        if isinstance(body, (dict, list)):
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        if data is not None:
            headers['Content-Type'] = ctype
            headers['Content-Length'] = str(length if length is not None else len(data))
        request = urllib.request.Request(self.server + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            try:
                message = json.loads(error.read().decode('utf-8')).get('error')
            except (ValueError, OSError):
                message = None
            error.msg = message or error.msg
            raise

    def json(self, method, path, body=None, **options):
        raw = self.call(method, path, body, **options)
        return json.loads(raw.decode('utf-8')) if raw else {}


class Reporter:
    """Прогресс уходит на сервер в фоне, чтобы сеть не тормозила рисование кадров."""

    def __init__(self, api, jid, total):
        self.api, self.jid, self.total = api, jid, total
        self.state = {'completedFrames': 0, 'message': 'ПК: готовим сборку'}
        self.cancelled = False
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def check(self):
        if self.cancelled:
            raise InterruptedError('Сборка отменена в приложении')

    def set(self, **values):
        with self.lock:
            self.state.update(values)
        self.check()

    def note(self, message):
        """Сообщение без проверки отмены: видео уже сохранено, отменять нечего."""
        with self.lock:
            self.state['message'] = message

    def frames(self, done, fps=None, eta=None):
        self.set(completedFrames=done, renderFps=fps, etaSeconds=eta, message=video.progress_message(done, self.total, eta, 'ПК: '))
        percent = video.percent(done, self.total)
        if percent != getattr(self, 'printed', -1) and percent % 10 == 0:
            self.printed = percent
            say(f'  кадры {done}/{self.total} · {percent}%' + (f' · осталось ≈ {video.clock(eta)}' if eta is not None else ''))

    def send(self):
        with self.lock:
            body = dict(self.state)
        try:
            reply = self.api.json('POST', f'/api/agent/jobs/{self.jid}/progress', body, timeout=20)
            if reply.get('cancel'):
                self.cancelled = True
        except urllib.error.HTTPError as error:
            if error.code in (404, 409):
                self.cancelled = True
        except (OSError, ValueError):
            pass  # временный сбой сети: сервер ждёт до 90 секунд

    def loop(self):
        while not self.stop.wait(2):
            self.send()

    def close(self):
        self.stop.set()


def extract(data, target):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for member in archive.namelist():
            path = (target / member).resolve()
            if not str(path).startswith(str(target.resolve())):
                raise ValueError('Некорректный пакет задания')
        archive.extractall(target)


def save_result(result, output_dir, filename):
    """Переносит проверенный MP4 в папку готовых видео; одноимённый файл не затирается."""
    output_dir.mkdir(parents=True, exist_ok=True)
    final = output_dir / filename
    if final.exists():
        final = final.with_name(f'{final.stem}-{time.strftime("%Y%m%d-%H%M%S")}{final.suffix}')
    shutil.move(str(result), str(final))
    return final


def report_done(api, jid, saved, total, reporter):
    """Сообщает серверу только итог (путь, размер, число кадров) — сам MP4 остаётся на ПК."""
    body = {'path': str(saved), 'file': saved.name, 'size': saved.stat().st_size, 'frames': total}
    reporter.note(f'ПК: видео сохранено — {saved}')
    for attempt in range(1, 7):
        try:
            return api.json('POST', f'/api/agent/jobs/{jid}/done', body, timeout=30)
        except urllib.error.HTTPError as error:
            if error.code in (404, 409):
                say('  в приложении сборку уже отменили — видео всё равно сохранено на этом компьютере')
                return None
            raise
        except (OSError, ValueError) as error:
            say(f'  не удалось сообщить серверу о готовности ({error}); попытка {attempt}/6')
            time.sleep(5 * attempt)
    say('  сервер не ответил: видео сохранено на этом компьютере, но приложение пока об этом не знает')
    return None


def process(api, job, workers, output_dir):
    jid, total = job['id'], job['totalFrames']
    work = JOBS / jid
    work.mkdir(parents=True, exist_ok=True)
    say(f'Задание {jid}: история {job.get("storyId")}, часть {job.get("part")}, {total} кадров ({total / video.FPS:.1f} с)')
    reporter = Reporter(api, jid, total)
    try:
        extract(api.call('GET', f'/api/agent/jobs/{jid}/bundle', timeout=600), work)
        payload = json.loads((work / 'input.json').read_text('utf-8'))
        engine_file = work / 'engine.json'
        previous = json.loads(engine_file.read_text(encoding='utf-8')).get('engine') if engine_file.exists() else None

        def on_engine(engine):
            engine_file.write_text(json.dumps({'engine': engine}), encoding='utf-8')
            reporter.set(renderEngine=engine, message='ПК: рисуем кадры')
            say('  режим: ' + ('прямое кодирование H.264' if engine == 'webcodecs-h264' else 'покадровые снимки'))

        started = time.monotonic()
        engine = video.render_frames(work, payload, total, runtime_dir=work / 'web', check=reporter.check,
                                     progress=reporter.frames, previous_engine=previous, on_engine=on_engine, workers=workers)
        say(f'  кадры готовы за {time.monotonic() - started:.0f} с, склеиваем MP4')
        reporter.set(completedFrames=total, message='ПК: склеиваем видео и звук')
        result = work / 'result.mp4'
        video.encode_final(work, total, engine, result, check=reporter.check)
        reporter.set(message='ПК: проверяем готовый файл')
        video.verify_output(result, total)
        reporter.check()
        saved = save_result(result, output_dir, job.get('filename') or f'{jid}.mp4')
        say(f'Готово: видео сохранено на этом компьютере — {saved}')
        report_done(api, jid, saved, total, reporter)
        shutil.rmtree(work, ignore_errors=True)
    except Exception as error:  # noqa: BLE001
        if reporter.cancelled or isinstance(error, InterruptedError):
            say('Сборка отменена в приложении. Готовые фрагменты сохранены для продолжения.')
            return
        traceback.print_exc()
        say('Ошибка: ' + str(error))
        try:
            api.json('POST', f'/api/agent/jobs/{jid}/fail', {'message': str(error)[:1500]}, timeout=30)
        except (OSError, ValueError):
            pass
    finally:
        reporter.close()


def update_stuck(target, now=None):
    """Агент недавно уже обновлялся до этой версии сервера, а версии всё равно не совпали.
    Обновляться снова бессмысленно: получился бы бесконечный круг «обновление → перезапуск»."""
    try:
        state = json.loads(UPDATE_STATE.read_text('utf-8'))
        return state.get('target') == target and 0 <= (now or time.time()) - float(state.get('at') or 0) < UPDATE_RETRY
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def self_update(api, target=''):
    """Скачивает файлы агента с сервера и перезапускается (start-agent.bat ждёт код UPDATE_EXIT)."""
    data = api.call('GET', '/api/agent/package', timeout=120)
    changed = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if name == 'agent.json' or '/' in name or '\\' in name or name.startswith('.'):
                continue  # настройки и профили браузера не трогаем
            content, path = archive.read(name), HERE / name
            # Файл без изменений не переписываем: start-agent.bat в этот момент выполняется.
            if not path.exists() or path.read_bytes() != content:
                path.write_bytes(content)
                changed += 1
    try:
        UPDATE_STATE.write_text(json.dumps({'target': target, 'at': time.time()}), 'utf-8')
    except OSError:
        pass
    say(f'Агент обновлён до версии сервера {target} (файлов заменено: {changed}), перезапуск…'.replace('  ', ' '))
    raise SystemExit(UPDATE_EXIT)


def browser_ready(info=None):
    """Playwright и Chromium перед каждым заданием: нет — ставим сами (в .venv агента), не получилось —
    текст ошибки с командами (его увидят в приложении). Итог уходит на сервер в heartbeat."""
    try:
        import browser_runtime
    except ImportError:
        return None  # старый архив без модуля: обновится сам при следующем heartbeat
    try:
        browser_runtime.ensure(log=say)
        error = None
    except browser_runtime.DependencyMissing as failure:
        error = 'На ПК не готов браузер: ' + failure.text()
        say(error)
    if info is not None:
        info['deps'] = browser_runtime.summary()
    return error


def run_publish(api, task, config, info=None):
    """Вход / проверка / публикация / прогрев через браузер. Любая ошибка не должна останавливать рендер."""
    try:
        import publish_agent
    except Exception as error:  # noqa: BLE001
        say(f'Модуль публикации недоступен: {error}')
        time.sleep(10)
        return
    error = browser_ready(info)
    if error and task.get('kind') != 'logout':
        publish_agent.refuse(api, task, error)
        return
    try:
        publish_agent.handle(api, task, config)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        time.sleep(3)


def cleanup_old_jobs(days=7):
    if not JOBS.exists():
        return
    for path in JOBS.iterdir():
        try:
            if path.is_dir() and time.time() - path.stat().st_mtime > days * 86400:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def main():
    if not CONFIG.exists():
        say('Нет agent.json. Скачайте агент заново: «Настройки» → «Компьютер» → «Настроить компьютер».')
        return 1
    config = json.loads(CONFIG.read_text('utf-8'))
    missing = [tool for tool in ('ffmpeg', 'ffprobe') if not shutil.which(tool)]
    if missing:
        say('Не найден FFmpeg. Выполните: winget install -e --id Gyan.FFmpeg и откройте новое окно cmd.')
        return 1
    workers = int(config.get('workers') or 0) or max(1, min(8, (os.cpu_count() or 2) // 2))
    output_dir = Path(config.get('output') or Path.home() / 'Videos' / 'StoryStudio')
    api = Api(config['server'], config['token'])
    info = {'name': platform.node() or 'ПК', 'os': f'{platform.system()} {platform.release()}'.strip(), 'cpu': os.cpu_count() or 1,
            'workers': workers, 'gpu': gpu_name(), 'version': version(), 'protocol': PROTOCOL,
            'features': ['publish']}
    # Браузер для сборки и публикации: проверяем сразу, недостающее ставим сами (Playwright в .venv, Chromium).
    say('Проверяем Playwright и браузер…')
    if browser_ready(info) is None and 'deps' in info:
        say('Браузер готов: Playwright ' + (info['deps'].get('playwright') or '') + (', Chrome' if info['deps'].get('chrome') else ', Chromium'))
    cleanup_old_jobs()
    say(f'Агент рендера Story Studio {info["version"]} · сервер {api.server}')
    say(f'Потоков рендера: {workers} · готовые видео сохраняются сюда: {output_dir}')
    say('Ждём задания. Окно можно свернуть, но не закрывайте его во время сборки.')
    offline = stuck = False
    while True:
        try:
            reply = api.json('POST', '/api/agent/heartbeat', {**info, 'busy': None}, timeout=30)
            if offline:
                say('Связь с сервером восстановлена')
                offline = False
            if not reply.get('ok'):
                say(reply.get('error') or 'Сервер отклонил агента')
                time.sleep(30)
                continue
            if reply.get('agentVersion') and reply['agentVersion'] != info['version']:
                if update_stuck(reply['agentVersion']):
                    if not stuck:
                        stuck = True
                        say(f'Агент уже обновился, но его версия {info["version"]} не совпала с версией сервера '
                            f'{reply["agentVersion"]}. Повторим обновление через {UPDATE_RETRY // 60} мин. Если не поможет — '
                            'скачайте агент заново: «Настройки» → «Компьютер» → «Настроить компьютер» (шаг 2).')
                    time.sleep(10)  # остаёмся на связи: в приложении видно, что ПК в сети и ждёт обновления
                    continue
                self_update(api, reply['agentVersion'])
            if stuck or UPDATE_STATE.exists():
                stuck = False
                UPDATE_STATE.unlink(missing_ok=True)  # версии совпали: обновление прошло
            if reply.get('job'):
                error = browser_ready(info)
                if error:
                    try:
                        api.json('POST', f'/api/agent/jobs/{reply["job"]["id"]}/fail', {'message': error[:1500]}, timeout=30)
                    except (OSError, ValueError):
                        pass
                    time.sleep(10)
                else:
                    process(api, reply['job'], workers, output_dir)
            elif reply.get('publish'):
                run_publish(api, reply['publish'], config, info)
            else:
                time.sleep(3)
        except urllib.error.HTTPError as error:
            if error.code == 401:
                say('Ключ не подходит (его могли пересоздать). Скачайте агент заново: «Настройки» → «Компьютер» → «Настроить компьютер».')
                time.sleep(60)
            else:
                say(f'Сервер ответил ошибкой {error.code}: {error.msg}. Повтор через 10 с')
                time.sleep(10)
        except (urllib.error.URLError, OSError, ValueError) as error:
            if not offline:
                say(f'Нет связи с сервером ({error}). Повторяем каждые 10 с…')
                offline = True
            time.sleep(10)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say('Агент остановлен')
