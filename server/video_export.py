"""Офлайн-рендер 1080p60: детерминированные кадры; задания и фрагменты переживают перезапуск.

render_frames → encode_final → verify_output не зависят от job.json сервера. Тот же
файл копируется агенту рендера на ПК (render_agent.py), поэтому кадры, тайминги и
проверка результата одинаковы для «Сервер» и «Мой ПК».

Готовые MP4 на сервере не хранятся: сборка на ПК сохраняет ролик только на ПК, а
MP4 серверной сборки — временный файл, который удаляется сразу после скачивания
(или через SERVER_KEEP секунд, если его так и не скачали)."""
import copy
import base64
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

FPS = 60
TIME_EPSILON = 1e-7  # Floating-point retiming noise, not a real overlap.
WIDTH, HEIGHT = 1080, 1920
CHUNK = 300
LOCK = threading.RLock()
WORKER = threading.Semaphore(1)
ACTIVE = set()
ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / 'server' / 'exports'
TARGETS = ('server', 'pc')
PC_LEASE = 90  # секунд без вестей от ПК — сборка считается прерванной
SERVER_KEEP = 24 * 3600  # MP4 серверной сборки ждёт скачивания не дольше суток
STALE_WORK = 7 * 24 * 3600  # фрагменты остановленной сборки хранятся неделю для «Продолжить»
WAITING_PC = 'Ждём компьютер: запустите агент рендера на ПК'


def workers_from_env(default=1):
    """Параллельные браузеры для одного экспорта на сервере (STORY_EXPORT_WORKERS)."""
    try:
        return max(1, min(16, int(os.environ.get('STORY_EXPORT_WORKERS') or default)))
    except ValueError:
        return default


def clock(seconds):
    seconds = max(0, round(seconds))
    return 'меньше минуты' if seconds < 60 else f'{math.ceil(seconds / 60)} мин'


def percent(done, total):
    """90% шкалы — кадры, остальное — сборка MP4 и проверка (как в export-client.js)."""
    return min(90, int(done / max(1, total) * 90))


def progress_message(done, total, eta=None, prefix=''):
    text = f'{prefix}Собираем видео · {percent(done, total)}%'
    return text + (f' · осталось ≈ {clock(eta)}' if eta is not None else '')


def folder(jid):
    return FOLDER / ('job-' + jid)


def read(jid):
    if not re.fullmatch(r'[a-f0-9]{24}', jid):
        raise ValueError('Некорректный ID экспорта')
    return json.loads((folder(jid) / 'job.json').read_text(encoding='utf-8'))


def update(jid, **patch):
    with LOCK:
        job = read(jid)
        if job['status'] == 'cancelled' and patch.get('status') not in ('queued', 'cancelled'):
            return job
        job.update(patch)
        path = folder(jid) / 'job.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(job, ensure_ascii=False), encoding='utf-8')
        tmp.replace(path)
        return job


def probe(path):
    return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                              '-show_format', '-of', 'json', str(path)], timeout=30))


def checked(jid):
    if read(jid)['status'] == 'cancelled':
        raise InterruptedError('Экспорт отменён')


LANGS = ('ru', 'en')


def start(api, sid, data):
    aid = data.get('animationId')
    where = data.get('target') or 'server'
    if where not in TARGETS:
        raise ValueError('Некорректное место сборки')
    # Язык ролика: русская и английская версии собираются отдельными заданиями со своей озвучкой и субтитрами.
    lang = data.get('lang') or 'ru'
    if lang not in LANGS:
        raise ValueError('Некорректный язык ролика')
    anim = api.store.one('SELECT * FROM animations WHERE id=? AND story_id=?', (aid, sid))
    if not anim:
        raise ValueError('Сохранённая анимация не найдена')
    for key in ('tracks', 'voiceVolumes'):
        if not isinstance(data.get(key, {}), dict):
            raise ValueError('Некорректные настройки озвучки')
    if not isinstance(data.get('audioProject') or {}, dict) or not isinstance(data.get('subtitles') or {}, dict):
        raise ValueError('Некорректные настройки звука / субтитров')
    duration = data.get('duration')
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not .1 <= duration <= 3600:
        raise ValueError('Некорректная длительность')
    cues = data.get('cues', [])
    if not isinstance(cues, list) or len(cues) > 2000:
        raise ValueError('Некорректный таймлайн')
    last_end = 0
    for cue in cues:
        if not isinstance(cue, dict) or not isinstance(cue.get('key'), str) or not isinstance(cue.get('text'), str):
            raise ValueError('Некорректная реплика')
        a, b = cue.get('start'), cue.get('end')
        if any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in (a, b)) or not (a >= -TIME_EPSILON and a >= last_end - TIME_EPSILON and a < b and b <= duration + TIME_EPSILON):
            raise ValueError('Некорректные интервалы реплик')
        last_end = b
    segments = data.get('timeMap', [])
    if not isinstance(segments, list) or len(segments) > 2000:
        raise ValueError('Некорректная карта времени')
    prev_old = prev_new = 0
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError('Некорректная карта времени')
        values = [segment.get(k) for k in ('oldStart', 'oldEnd', 'start', 'end')]
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
            raise ValueError('Некорректная карта времени')
        a, b, c, d = values
        if not (a >= -TIME_EPSILON and a >= prev_old - TIME_EPSILON and a < b <= 3600 + TIME_EPSILON and c >= -TIME_EPSILON and c >= prev_new - TIME_EPSILON and c < d <= duration + TIME_EPSILON):
            raise ValueError('Некорректная карта времени')
        prev_old, prev_new = b, d
    # Snapshot everything; subsequent edits must not change a running export.
    jid = secrets.token_hex(12)
    target = folder(jid)
    target.mkdir(parents=True)
    (target / 'animation.html').write_text(anim['html'], encoding='utf-8')
    tracks = []
    try:
        for cue in cues:
            tid = data.get('tracks', {}).get(cue['key'])
            if tid is None:
                continue
            row = api.store.one('SELECT * FROM voicetracks WHERE id=? AND story_id=? AND anim_id=? AND cue_key=? AND ok=1 AND lang=?',
                                (tid, sid, aid, cue['key'], lang))
            if not row:
                raise ValueError('Выбранная озвучка не найдена')
            dest = target / f'voice-{row["id"]}.mp3'
            audio = api.store.one('SELECT audio FROM voice_audio WHERE track_id=?', (row['id'],))
            if not audio:
                raise ValueError('Исходный аудиофайл реплики отсутствует. Пересоздайте эту реплику.')
            dest.write_bytes(bytes(audio['audio']))
            tracks.append({'file': dest.name, 'start': cue['start'], 'speech': True, 'volume': volume(data.get('voiceVolumes', {}).get(cue['key'], 1))})
        payload = {k: copy.deepcopy(data.get(k)) for k in ('subtitles', 'audioProject')}
        payload.update(cues=cues, timeMap=segments, duration=duration, tracks=tracks, part=anim['part'])
        (target / 'input.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        job = dict(id=jid, storyId=sid, animationId=aid, part=anim['part'], lang=lang, target=where, status='queued',
                   message='В очереди на сборку' if where == 'server' else 'Готовим звук для сборки на компьютере',
                   completedFrames=0, totalFrames=math.ceil(duration * FPS), fps=FPS, width=WIDTH, height=HEIGHT,
                   createdAt=time.time())
        (target / 'job.json').write_text(json.dumps(job, ensure_ascii=False), encoding='utf-8')
        launch(jid, 0)
        return job
    except Exception:
        # Only this newly-created job directory belongs to this operation.
        shutil.rmtree(target)
        raise


def volume(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value <= 2:
        raise ValueError('Некорректная громкость')
    return value


def launch(jid, attempt):
    worker = prepare_pc if read(jid).get('target') == 'pc' else run
    threading.Thread(target=worker, args=(jid, attempt), daemon=True).start()


def resume(jid, where=None):
    with LOCK:
        if jid in ACTIVE:
            raise ValueError('Дождитесь завершения остановки и повторите продолжение')
        job = read(jid)
        # Ожидающую ПК задачу можно сразу передать серверу, не отменяя её.
        handover = job['status'] == 'waiting' and job.get('target') == 'pc' and where == 'server'
        if job['status'] not in ('error', 'cancelled', 'interrupted') and not handover:
            raise ValueError('Эта задача не остановлена')
        if where is not None and where not in TARGETS:
            raise ValueError('Некорректное место сборки')
        attempt = job.get('attempt', 0) + 1
        update(jid, status='queued', attempt=attempt, target=where or job.get('target', 'server'), agent=None,
               message='Продолжаем с места остановки')
    launch(jid, attempt)
    return read(jid)


def restore():
    if not FOLDER.exists():
        return
    for path in FOLDER.glob('job-*/job.json'):
        job = json.loads(path.read_text(encoding='utf-8'))
        # Сборку на ПК ведёт агент: она переживает перезапуск сервера (job.json на диске).
        if job.get('target') == 'pc' and job['status'] in ('waiting', 'running'):
            continue
        if job['status'] in ('queued', 'running'):
            update(job['id'], status='interrupted', message='Сервер перезапускался. Нажмите «Продолжить с места остановки».')
    prune()


def mix_audio(jid, payload):
    import audio_render
    target = folder(jid)
    duration = payload['duration']
    inputs = list(payload['tracks'])
    project = payload.get('audioProject') or {}
    music = next((v for v in project.get('variants', []) if v['id'] == project.get('selected')), None)
    if music:
        url = music.get('audioUrl')
        if url:
            # Only generated files belonging to this story/part are accepted.
            job = read(jid)
            match = re.fullmatch(r'/api/stories/(\d+)/audio-files/(\d+)/(\d+)/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+\.wav)', url)
            if not match or int(match[1]) != job['storyId'] or match[1] != match[2] or int(match[3]) != payload['part']:
                raise ValueError('Некорректный музыкальный stem')
            source = ROOT / 'server' / 'generated_audio' / match[2] / match[3] / match[4] / match[5]
            shutil.copyfile(source, target / 'music.wav')
        elif music.get('notes'):
            import audio_ai
            audio_ai.validate({'variants': [{'name': 'Export', 'notes': music['notes']}] * 3, 'effects': []}, duration)
            audio_render.render_music(music['notes'], duration, target / 'music.wav')
        else:
            raise ValueError('Старый музыкальный проект: создайте новый вариант на шаге «Музыка и эффекты»')
        inputs.append({'file': 'music.wav', 'start': 0, 'volume': volume(project.get('musicVolume', .25))})
    effects = project.get('effects', [])
    import sound_fx
    if effects and sound_fx.is_v2(project):
        # Эффекты v2: клипы ElevenLabs / Freesound / встроенного синтеза из кэша части, недостающие создаются заново.
        if not isinstance(effects, list) or len(effects) > 300:
            raise ValueError('Слишком много эффектов')
        mixed = sound_fx.mix_for_export(read(jid)['storyId'], payload['part'], project, payload.get('cues', []), duration,
                                        target / 'effects.wav', check=lambda: checked(jid))
        if mixed:
            inputs.append({'file': 'effects.wav', 'start': 0, 'volume': volume(project.get('effectsVolume', .5))})
    elif effects:
        if len(effects) > 200:
            raise ValueError('Слишком много эффектов')
        for e in effects:
            if (not e.get('layers') and e.get('type') not in ('hit', 'step', 'wind', 'bell', 'whoosh')) or not 0 <= float(e['time']) <= duration or not .05 <= float(e['duration']) <= 15:
                raise ValueError('Некорректный эффект')
            volume(e.get('volume', 1))
        if any('layers' in effect for effect in effects):
            import audio_ai
            audio_ai.validate({'effects': effects}, duration)
        audio_render.render_effects(effects, duration, target / 'effects.wav')
        inputs.append({'file': 'effects.wav', 'start': 0, 'volume': volume(project.get('effectsVolume', .5))})
    command = ['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
    filters, labels = [], ['[0:a]']
    for i, item in enumerate(inputs, 1):
        checked(jid)
        # Do not cut off speech if a client supplied stale cue lengths.
        length = float(probe(target / item['file'])['format']['duration'])
        if item.get('speech') and item['start'] + length > duration + .1:
            raise ValueError('Аудио выходит за конец ролика. Перезагрузите таймлайн перед экспортом.')
        command += ['-i', str(target / item['file'])]
        filters.append(f'[{i}:a]aresample=48000,volume={item["volume"]},adelay={round(item["start"] * 1000)}:all=1[a{i}]')
        labels.append(f'[a{i}]')
    filters.append(''.join(labels) + f'amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.95:latency=1[out]')
    command += ['-filter_complex', ';'.join(filters), '-map', '[out]', '-t', str(duration), '-c:a', 'pcm_s24le', str(target / 'mix.wav')]
    subprocess.run(command, check=True, capture_output=True, timeout=600)


def output_name(job):
    lang = job.get('lang')
    suffix = f'-{lang}' if lang in LANGS else ''  # старые задания без языка — прежнее имя файла
    return f'story-{job["storyId"]}-part{job.get("part") or 1}{suffix}-1080p60.mp4'


def result_path(jid):
    """Временный MP4 серверной сборки (только до скачивания)."""
    return FOLDER / f'{jid}.mp4'


def finish(jid, message, **extra):
    """Задание готово. Сборка на ПК оставляет ролик только на ПК — ссылки на сервере нет."""
    job = read(jid)
    now = time.time()
    patch = dict(status='done', message=message, completedFrames=job['totalFrames'], etaSeconds=0,
                 filename=output_name(job), finishedAt=now, **extra)
    if job.get('target') == 'pc':
        patch.update(url=None, expiresAt=None)
    else:
        patch.update(url=f'/api/exports/{jid}.mp4', expiresAt=now + SERVER_KEEP)
    job = update(jid, **patch)
    drop_work(jid)
    return job


def cleanup_chunks(target):
    for path in Path(target).glob('chunk-*'):
        path.unlink(missing_ok=True)


def drop_work(jid):
    """Звук, кадры и копия анимации нужны только во время сборки: остаются job.json и журналы."""
    target = folder(jid)
    if not target.is_dir():
        return
    for path in target.iterdir():
        if path.is_file() and path.name != 'job.json' and path.suffix != '.log':
            path.unlink(missing_ok=True)


def discard_result(jid, message):
    """Удаляет временный MP4 серверной сборки; задание остаётся «готово», но без ссылки."""
    with LOCK:
        try:
            job = read(jid)
            if job.get('url'):
                job = update(jid, url=None, expiresAt=None, message=message, removedAt=time.time())
        except (OSError, ValueError):
            job = None
        result_path(jid).unlink(missing_ok=True)
        return job


def downloaded(jid):
    return discard_result(jid, 'Видео скачано и удалено с сервера. Собрать заново можно в любой момент.')


def prune(now=None):
    """Удаляет MP4 с сервера: скачанные/просроченные результаты, загрузки старых версий и чужие файлы.

    Вызывается при запуске сервера и периодически."""
    if not FOLDER.exists():
        return 0
    now = now or time.time()
    keep, removed = set(), 0
    for path in FOLDER.glob('job-*/job.json'):
        try:
            job = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        jid = job.get('id') or ''
        if not re.fullmatch(r'[a-f0-9]{24}', jid):
            continue
        if job.get('status') in ('queued', 'running', 'waiting') or jid in ACTIVE:
            keep.add(result_path(jid).name)  # идёт сборка: FFmpeg пишет файл прямо сейчас
            continue
        live = job.get('status') == 'done' and job.get('target') != 'pc' and job.get('url') and result_path(jid).is_file()
        if live and (job.get('expiresAt') or (job.get('finishedAt') or 0) + SERVER_KEEP) > now:
            keep.add(result_path(jid).name)
            continue
        if job.get('status') == 'done':
            if result_path(jid).exists() or job.get('url'):
                discard_result(jid, 'Копия с сервера удалена — видео хранится на компьютере.' if job.get('target') == 'pc'
                               else 'Видео удалено с сервера: готовые ролики здесь не хранятся. Соберите заново, если нужно.')
                removed += 1
            if any(p.name != 'job.json' and p.suffix != '.log' for p in path.parent.iterdir()):
                drop_work(jid)
        elif job.get('status') in ('error', 'cancelled', 'interrupted') and now - (path.stat().st_mtime or now) > STALE_WORK:
            cleanup_chunks(path.parent)
    with LOCK:
        for path in list(FOLDER.glob('*.mp4')) + list(FOLDER.glob('*.webm')):
            if path.name not in keep and path.is_file():
                path.unlink(missing_ok=True)
                removed += 1
    return removed


def start_pruner(interval=600):
    def loop():
        while True:
            time.sleep(interval)
            try:
                prune()
            except Exception as error:  # noqa: BLE001 — уборка не должна ронять сервер
                print('[exports] prune failed:', error, flush=True)
    threading.Thread(target=loop, name='export-pruner', daemon=True).start()


def run(jid, attempt=None):
    """Сборка на сервере: звук → кадры → MP4 → проверка."""
    with WORKER:
        with LOCK:
            if attempt is not None and read(jid).get('attempt', 0) != attempt:
                return
            ACTIVE.add(jid)
        try:
            checked(jid)
            update(jid, status='running', message='Проверяем браузер для сборки…')
            browser_ready(jid)
            update(jid, message='Готовим звук')
            target = folder(jid)
            payload = json.loads((target / 'input.json').read_text(encoding='utf-8'))
            mix_audio(jid, payload)
            count = read(jid)['totalFrames']
            engine = render_job(jid, payload, count)
            checked(jid)
            update(jid, message='Склеиваем видео и звук', completedFrames=count)
            output = result_path(jid)
            encode_final(target, count, engine, output, check=lambda: checked(jid))
            checked(jid)
            update(jid, message='Проверяем готовый файл')
            verify_output(output, count)
            finish(jid, 'Готово: MP4 1080×1920, 60 кадров/с. Скачайте его — после скачивания файл удалится с сервера.')
        except InterruptedError:
            result_path(jid).unlink(missing_ok=True)
        except Exception as error:
            result_path(jid).unlink(missing_ok=True)
            if read(jid)['status'] != 'cancelled':
                update(jid, status='error', message=str(error)[:2000])
        finally:
            with LOCK:
                ACTIVE.discard(jid)


def browser_ready(jid):
    """Playwright и Chromium перед сборкой на сервере: нет — ставим сами (сообщение видно в задаче),
    не получилось — понятная ошибка с командами вместо «No module named 'playwright'»."""
    import browser_runtime
    state = browser_runtime.snapshot()
    if state['status'] != 'ok':
        update(jid, message='Проверяем и при необходимости устанавливаем Playwright и Chromium (один раз, до 5 минут)…')
    try:
        state = browser_runtime.ensure(log=lambda text: print(f'[export {jid}] {text}', flush=True))
    except browser_runtime.DependencyMissing as error:
        raise RuntimeError('На сервере не готов браузер для сборки: ' + error.text()
                           + ' Или соберите видео на ПК («Где собирать: Мой ПК»).') from error
    return state


def prepare_pc(jid, attempt=None):
    """Сборка на ПК: сервер сводит звук сам (файлы музыки и эффектов есть только здесь), затем ждёт агента."""
    with LOCK:
        if attempt is not None and read(jid).get('attempt', 0) != attempt:
            return
        ACTIVE.add(jid)
    try:
        checked(jid)
        update(jid, status='queued', message='Готовим звук для сборки на компьютере')
        payload = json.loads((folder(jid) / 'input.json').read_text(encoding='utf-8'))
        mix_audio(jid, payload)
        checked(jid)
        update(jid, status='waiting', message=WAITING_PC, waitingSince=time.time())
    except InterruptedError:
        pass
    except Exception as error:
        if read(jid)['status'] != 'cancelled':
            update(jid, status='error', message=str(error)[:2000])
    finally:
        with LOCK:
            ACTIVE.discard(jid)


def render_job(jid, payload, count):
    def progress(done, fps=None, eta=None):
        update(jid, completedFrames=done, renderFps=fps, etaSeconds=eta, message=progress_message(done, count, eta))

    def on_engine(engine):
        update(jid, renderEngine=engine, message='Рисуем кадры')

    return render_frames(folder(jid), payload, count, runtime_dir=ROOT / 'web', check=lambda: checked(jid),
                         progress=progress, previous_engine=read(jid).get('renderEngine'), on_engine=on_engine,
                         workers=workers_from_env())


def page_html(target, runtime_dir):
    html = (Path(target) / 'animation.html').read_text(encoding='utf-8')
    guard = '<script>' + (Path(runtime_dir) / 'export-runtime.js').read_text(encoding='utf-8') + '</script>'
    if re.search(r'<head\b', html, re.I):
        return re.sub(r'<head\b[^>]*>', lambda m: m[0] + guard, html, count=1, flags=re.I)
    return guard + html


def launch_browser(playwright):
    # 3D-стиль рисует через WebGL. Без видеокарты (сервер, виртуальная машина) Chromium должен
    # получить явное разрешение на программный рендер, иначе контекст WebGL не создаётся.
    options = {'headless': True, 'args': ['--disable-dev-shm-usage', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']}
    if os.environ.get('STORY_CHROMIUM'):
        options['executable_path'] = os.environ['STORY_CHROMIUM']
    return playwright.chromium.launch(**options)


class _Renderer:
    """Один изолированный браузер без сети. Кадр N всегда рисуется для времени N/60."""

    def __init__(self, ident, html, studio, payload, on_frame, fonts=None):
        self.ident, self.html, self.studio, self.payload, self.on_frame = ident, html, studio, payload, on_frame
        self.fonts = fonts or {}
        self.chunk_start = 0
        self.browser = self.page = None
        self.direct = False

    def open(self, playwright):
        self.browser = launch_browser(playwright)
        context = self.browser.new_context(viewport={'width': 540, 'height': 960}, device_scale_factor=2,
                                           service_workers='block', accept_downloads=False)
        context.route('**/*', lambda route: route.abort())
        context.route_web_socket('**/*', lambda socket: socket.close())
        # WebCodecs requires a secure context. Serve this single in-memory
        # document on a synthetic HTTPS origin; all external traffic is blocked.
        context.route('https://offline.story.invalid/', lambda route: route.fulfill(status=200, content_type='text/html', body=self.html))
        # Встроенные шрифты субтитров — одинаковые на сервере и на ПК.
        context.route('https://offline.story.invalid/fonts/*', self.font)
        page = context.new_page()
        page.expose_function('exportProgress', lambda index: self.on_frame(self, index))
        page.set_default_timeout(30000)
        page.goto('https://offline.story.invalid/', wait_until='load')
        page.add_script_tag(content=self.studio)
        page.evaluate('async () => { await document.fonts.ready; if (typeof StudioRuntime !== "undefined") await StudioRuntime.loadFonts?.(document); }')
        page.evaluate('(p) => window.setupOfflineExport(p)', self.payload)
        # Прямой путь только если кодек реально поддерживается (на части ПК H.264 в WebCodecs нет).
        self.direct = bool(page.evaluate('async () => !!window.offlineDirectCanvas && (typeof window.offlineDirectSupported !== "function" || await window.offlineDirectSupported())'))
        self.page = page

    def font(self, route):
        body = self.fonts.get(route.request.url.rsplit('/', 1)[-1])
        if body is None:
            return route.fulfill(status=404, body='')
        route.fulfill(status=200, content_type='font/woff', body=body)

    def close(self):
        if self.browser:
            self.browser.close()

    def chunk(self, target, start, end, check):
        output = target / f'chunk-{start:06d}.mkv'
        temp = target / f'chunk-{start:06d}.partial.mkv'
        self.chunk_start = start
        if self.direct:
            raw = target / f'chunk-{start:06d}.h264'
            try:
                encoded = self.page.evaluate('(p) => window.encodeOfflineChunk(p)', {'start': start, 'end': end, 'fps': FPS})
                check()
                raw.write_bytes(base64.b64decode(encoded))
                subprocess.run(['ffmpeg', '-y', '-v', 'error', '-fflags', '+genpts', '-r', str(FPS),
                                '-i', str(raw), '-c:v', 'copy', str(temp)], check=True, capture_output=True, timeout=120)
                temp.replace(output)
            finally:
                raw.unlink(missing_ok=True)
                temp.unlink(missing_ok=True)
            return
        log_path = target / f'render-{self.ident}.log'
        with open(log_path, 'wb') as log:
            encoder = subprocess.Popen(['ffmpeg', '-y', '-v', 'error', '-f', 'image2pipe', '-framerate', str(FPS),
                                        '-vcodec', 'png', '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'ultrafast',
                                        '-crf', '0', '-pix_fmt', 'yuv444p', str(temp)], stdin=subprocess.PIPE, stderr=log)
            try:
                for index in range(start, end):
                    check()
                    self.page.evaluate('(t) => window.renderOfflineFrame(t)', index / FPS)
                    encoder.stdin.write(self.page.screenshot(type='png', animations='allow', timeout=30000))
                    self.on_frame(self, index + 1)
                encoder.stdin.close()
                if encoder.wait(timeout=180):
                    raise RuntimeError('Ошибка кодирования кадров: ' + log_path.read_text(encoding='utf-8', errors='replace')[-1000:])
                temp.replace(output)
            finally:
                if encoder.poll() is None:
                    encoder.kill()
                    encoder.wait()
                temp.unlink(missing_ok=True)


def render_frames(target, payload, count, *, runtime_dir, check=lambda: None, progress=None,
                  previous_engine=None, on_engine=None, workers=1):
    """Рисует недостающие фрагменты chunk-XXXXXX.mkv (по CHUNK кадров) и возвращает движок рендера.

    Кадры не зависят друг от друга, поэтому фрагменты можно рисовать в нескольких
    браузерах параллельно; готовые фрагменты при продолжении не перерисовываются."""
    from playwright.sync_api import sync_playwright
    target = Path(target)
    html = page_html(target, runtime_dir)
    studio = (Path(runtime_dir) / 'studio-runtime.js').read_text(encoding='utf-8')
    fonts = {path.name: path.read_bytes() for path in sorted((Path(runtime_dir) / 'fonts').glob('*.woff'))}
    lock = threading.Lock()
    state = {'done': 0, 'inflight': {}, 'error': None, 'base': 0, 'last': 0.0, 'started': time.monotonic()}

    def report(force=False):
        if not progress:
            return
        now = time.monotonic()
        with lock:
            if not force and now - state['last'] < 1:
                return
            state['last'] = now
            done = min(count, state['done'] + sum(state['inflight'].values()))
            fresh = done - state['base']
        speed = fresh / max(.01, now - state['started'])
        eta = round((count - done) / speed) if speed > 0 and fresh >= 30 else None
        progress(done, fps=round(speed, 1), eta=eta)

    def on_frame(renderer, index):
        check()
        with lock:
            state['inflight'][renderer.ident] = max(0, index - renderer.chunk_start)
        report()

    def work(renderer):
        while True:
            with lock:
                if state['error'] or not queue:
                    return
                start = queue.popleft()
            check()
            if shutil.disk_usage(target).free < 1024 ** 3:
                raise RuntimeError('Недостаточно места на диске для сборки видео. Готовые фрагменты сохранены.')
            end = min(start + CHUNK, count)
            renderer.chunk(target, start, end, check)
            with lock:
                state['inflight'].pop(renderer.ident, None)
                state['done'] += end - start
            report(force=True)

    def extra(ident, direct):
        try:
            with sync_playwright() as playwright:
                renderer = _Renderer(ident, html, studio, payload, on_frame, fonts)
                try:
                    renderer.open(playwright)
                    if renderer.direct != direct:
                        raise RuntimeError('Потоки рендера выбрали разные режимы кодирования')
                    work(renderer)
                finally:
                    renderer.close()
        except BaseException as error:  # noqa: BLE001 — передаём ошибку основному потоку
            with lock:
                state['error'] = state['error'] or error

    with sync_playwright() as playwright:
        main = _Renderer(0, html, studio, payload, on_frame, fonts)
        try:
            main.open(playwright)
            engine = 'webcodecs-h264' if main.direct else 'screenshot-png'
            if previous_engine and previous_engine != engine:
                # Do not mix lossless PNG chunks with direct H.264 chunks.
                cleanup_chunks(target)
            if on_engine:
                on_engine(engine)
            pending = [start for start in range(0, count, CHUNK) if not (target / f'chunk-{start:06d}.mkv').exists()]
            queue = deque(pending)
            state['done'] = state['base'] = count - sum(min(CHUNK, count - start) for start in pending)
            state['started'] = time.monotonic()
            report(force=True)
            threads = [threading.Thread(target=extra, args=(i, main.direct), daemon=True)
                       for i in range(1, max(1, min(workers, len(pending))))]
            for thread in threads:
                thread.start()
            try:
                work(main)
            except BaseException as error:  # noqa: BLE001
                with lock:
                    state['error'] = state['error'] or error
            for thread in threads:
                thread.join()
        finally:
            main.close()
    if state['error']:
        raise state['error']
    return engine


def encode_final(target, count, engine, output, check=lambda: None):
    """Склеивает фрагменты и mix.wav в MP4 (H.264 + AAC 320k), ровно count кадров."""
    target = Path(target)
    chunks = [target / f'chunk-{i:06d}.mkv' for i in range(0, count, CHUNK)]
    missing = [path.name for path in chunks if not path.exists()]
    if missing:
        raise RuntimeError('Не хватает фрагментов видео: ' + ', '.join(missing[:3]))
    (target / 'concat.txt').write_text('\n'.join(f"file '{p.name}'\nduration {min(CHUNK, count - i * CHUNK) / FPS:.9f}" for i, p in enumerate(chunks)), encoding='utf-8')
    direct = engine == 'webcodecs-h264'
    video_options = ['-c:v', 'copy', '-r', str(FPS), '-video_track_timescale', '60000', '-bsf:v', 'setts=ts=N/(60*TB):duration=1/(60*TB)'] if direct else ['-c:v', 'libx264', '-preset', 'fast', '-crf', '17', '-pix_fmt', 'yuv420p', '-r', str(FPS), '-fps_mode', 'cfr']
    command = ['ffmpeg', '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', str(target / 'concat.txt'),
               '-i', str(target / 'mix.wav'), '-map', '0:v', '-map', '1:a', *video_options, '-c:a', 'aac',
               '-b:a', '320k', '-ar', '48000', '-t', str(count / FPS), '-movflags', '+faststart', str(output)]
    with open(target / 'encode.log', 'wb') as log:
        process = subprocess.Popen(command, stderr=log)
        try:
            while process.poll() is None:
                check()
                time.sleep(.5)
            if process.returncode:
                raise RuntimeError('FFmpeg: ' + (target / 'encode.log').read_text(encoding='utf-8', errors='replace')[-1500:])
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
    return output


def verify_output(path, count):
    """Та же проверка для сервера и ПК: 1080×1920, ровно 60 кадров/с, точное число кадров, есть AAC."""
    info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames', '-show_streams', '-of', 'json', str(path)], timeout=900))
    video = next((s for s in info.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video or (video.get('width'), video.get('height'), video.get('avg_frame_rate'), int(video.get('nb_read_frames') or -1)) != (WIDTH, HEIGHT, '60/1', count):
        raise RuntimeError('Результат не прошёл проверку 1080×1920, 60 кадров/с и числа кадров')
    if not any(s.get('codec_name') == 'aac' for s in info.get('streams', [])):
        raise RuntimeError('В результате отсутствует AAC-аудио')
    return info
