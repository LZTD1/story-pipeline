"""Offline deterministic 1080p60 renderer. Jobs and lossless chunks survive restart."""
import copy
import base64
import json
import math
import re
import secrets
import shutil
import subprocess
import threading
import time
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


def folder(jid):
    return FOLDER / ('job-' + jid)


def read(jid):
    if not re.fullmatch(r'[a-f0-9]{24}', jid):
        raise ValueError('Некорректный ID экспорта')
    return json.loads((folder(jid) / 'job.json').read_text())


def update(jid, **patch):
    with LOCK:
        job = read(jid)
        if job['status'] == 'cancelled' and patch.get('status') not in ('queued', 'cancelled'):
            return job
        job.update(patch)
        path = folder(jid) / 'job.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(job, ensure_ascii=False))
        tmp.replace(path)
        return job


def probe(path):
    return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                              '-show_format', '-of', 'json', str(path)], timeout=30))


def checked(jid):
    if read(jid)['status'] == 'cancelled':
        raise InterruptedError('Экспорт отменён')


def start(api, sid, data):
    aid = data.get('animationId')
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
    (target / 'animation.html').write_text(anim['html'])
    tracks = []
    try:
        for cue in cues:
            tid = data.get('tracks', {}).get(cue['key'])
            if tid is None:
                continue
            row = api.store.one('SELECT * FROM voicetracks WHERE id=? AND story_id=? AND anim_id=? AND cue_key=? AND ok=1', (tid, sid, aid, cue['key']))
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
        (target / 'input.json').write_text(json.dumps(payload, ensure_ascii=False))
        job = dict(id=jid, storyId=sid, animationId=aid, status='queued', message='Ожидает серверный рендер',
                   completedFrames=0, totalFrames=math.ceil(duration * FPS), fps=FPS, width=WIDTH, height=HEIGHT)
        (target / 'job.json').write_text(json.dumps(job))
        threading.Thread(target=run, args=(jid, 0), daemon=True).start()
        return job
    except Exception:
        # Only this newly-created job directory belongs to this operation.
        shutil.rmtree(target)
        raise


def volume(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value <= 2:
        raise ValueError('Некорректная громкость')
    return value


def resume(jid):
    with LOCK:
        if jid in ACTIVE:
            raise ValueError('Дождитесь завершения остановки и повторите продолжение')
        job = read(jid)
        if job['status'] not in ('error', 'cancelled', 'interrupted'):
            raise ValueError('Эта задача не остановлена')
        attempt = job.get('attempt', 0) + 1
        update(jid, status='queued', attempt=attempt, message='Продолжение с готовых фрагментов')
    threading.Thread(target=run, args=(jid, attempt), daemon=True).start()
    return read(jid)


def restore():
    if not FOLDER.exists():
        return
    for path in FOLDER.glob('job-*/job.json'):
        job = json.loads(path.read_text())
        if job['status'] in ('queued', 'running'):
            update(job['id'], status='interrupted', message='Сервер перезапущен. Можно продолжить экспорт.')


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
            match = re.fullmatch(r'/api/stories/(\d+)/audio-files/(\d+)/([123])/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+\.wav)', url)
            if not match or int(match[1]) != job['storyId'] or match[1] != match[2] or int(match[3]) != payload['part']:
                raise ValueError('Некорректный музыкальный stem')
            source = ROOT / 'server' / 'generated_audio' / match[2] / match[3] / match[4] / match[5]
            shutil.copyfile(source, target / 'music.wav')
        elif music.get('notes'):
            import audio_ai
            audio_ai.validate({'variants': [{'name': 'Export', 'notes': music['notes']}] * 3, 'effects': []}, duration)
            audio_render.render_music(music['notes'], duration, target / 'music.wav')
        else:
            raise ValueError('Старый музыкальный проект: создайте новый вариант во вкладке «Аудио»')
        inputs.append({'file': 'music.wav', 'start': 0, 'volume': volume(project.get('musicVolume', .25))})
    effects = project.get('effects', [])
    if effects:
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


def run(jid, attempt=None):
    with WORKER:
        with LOCK:
            if attempt is not None and read(jid).get('attempt', 0) != attempt:
                return
            ACTIVE.add(jid)
        try:
            checked(jid)
            update(jid, status='running', message='Подготовка звука')
            target = folder(jid)
            payload = json.loads((target / 'input.json').read_text())
            mix_audio(jid, payload)
            render(jid, payload)
            checked(jid)
            update(jid, message='Сборка MP4 / H.264 / AAC')
            count = read(jid)['totalFrames']
            chunks = [target / f'chunk-{i:06d}.mkv' for i in range(0, count, CHUNK)]
            (target / 'concat.txt').write_text('\n'.join(f"file '{p.name}'\nduration {min(CHUNK, count - i * CHUNK) / FPS:.9f}" for i, p in enumerate(chunks)))
            output = FOLDER / (jid + '.mp4')
            direct = read(jid).get('renderEngine') == 'webcodecs-h264'
            video_options = ['-c:v', 'copy', '-r', str(FPS), '-video_track_timescale', '60000', '-bsf:v', 'setts=ts=N/(60*TB):duration=1/(60*TB)'] if direct else ['-c:v', 'libx264', '-preset', 'fast', '-crf', '17', '-pix_fmt', 'yuv420p', '-r', str(FPS), '-fps_mode', 'cfr']
            command = ['ffmpeg', '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', str(target / 'concat.txt'),
                       '-i', str(target / 'mix.wav'), '-map', '0:v', '-map', '1:a', *video_options, '-c:a', 'aac',
                       '-b:a', '320k', '-ar', '48000', '-t', str(count / FPS), '-movflags', '+faststart', str(output)]
            log = open(target / 'encode.log', 'wb')
            process = subprocess.Popen(command, stderr=log)
            try:
                while process.poll() is None:
                    checked(jid)
                    threading.Event().wait(.5)
                if process.returncode:
                    raise RuntimeError('FFmpeg: ' + (target / 'encode.log').read_text()[-1500:])
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
                log.close()
            checked(jid)
            update(jid, message='Проверка числа кадров и аудио')
            info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames', '-show_streams', '-of', 'json', str(output)], timeout=600))
            video = next(s for s in info['streams'] if s['codec_type'] == 'video')
            if (video['width'], video['height'], video['avg_frame_rate'], int(video['nb_read_frames'])) != (WIDTH, HEIGHT, '60/1', count):
                raise RuntimeError('Результат не прошёл проверку 1080p60 / числа кадров')
            if not any(s['codec_name'] == 'aac' for s in info['streams']):
                raise RuntimeError('В результате отсутствует AAC-аудио')
            update(jid, status='done', message='Готово: 1080×1920 · 60 FPS · MP4', url=f'/api/exports/{jid}.mp4', filename=f'story-{read(jid)["storyId"]}-1080p60.mp4')
            for path in chunks:
                path.unlink(missing_ok=True)
        except InterruptedError:
            pass
        except Exception as error:
            if read(jid)['status'] != 'cancelled':
                update(jid, status='error', message=str(error)[:2000])
        finally:
            with LOCK:
                ACTIVE.discard(jid)


def render(jid, payload):
    from playwright.sync_api import sync_playwright
    target = folder(jid)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
        try:
            context = browser.new_context(viewport={'width': 540, 'height': 960}, device_scale_factor=2,
                                          service_workers='block', accept_downloads=False)
            context.route('**/*', lambda route: route.abort())
            context.route_web_socket('**/*', lambda socket: socket.close())
            page = context.new_page()
            started = time.monotonic()
            rendered = 0
            last_report = 0
            def progress(index):
                nonlocal last_report
                checked(jid)
                now = time.monotonic()
                if now - last_report >= 1:
                    speed = (index - rendered) / max(.01, now - started)
                    remaining = max(0, (read(jid)['totalFrames'] - index) / max(.01, speed))
                    update(jid, completedFrames=index, renderFps=round(speed, 1), etaSeconds=round(remaining),
                           message=f'Кадры {index} / {read(jid)["totalFrames"]} · {speed:.1f} кадр/с · осталось ≈ {math.ceil(remaining / 60)} мин')
                    last_report = now
            page.expose_function('exportProgress', progress)
            page.set_default_timeout(30000)
            html = (target / 'animation.html').read_text()
            guard = '<script>' + (ROOT / 'web' / 'export-runtime.js').read_text() + '</script>'
            html = re.sub(r'<head\b[^>]*>', lambda m: m[0] + guard, html, count=1, flags=re.I) if re.search(r'<head\b', html, re.I) else guard + html
            # WebCodecs requires a secure context. Serve this single in-memory
            # document on a synthetic HTTPS origin; all external traffic is blocked.
            context.route('https://offline.story.invalid/', lambda route: route.fulfill(status=200, content_type='text/html', body=html))
            page.goto('https://offline.story.invalid/', wait_until='load')
            page.add_script_tag(content=(ROOT / 'web' / 'studio-runtime.js').read_text())
            page.evaluate('async () => { await document.fonts.ready; }')
            page.evaluate('(p) => window.setupOfflineExport(p)', payload)
            direct = page.evaluate('window.offlineDirectCanvas')
            engine = 'webcodecs-h264' if direct else 'screenshot-png'
            old_engine = read(jid).get('renderEngine', 'screenshot-png')
            if old_engine != engine:
                # Do not mix lossless PNG chunks with direct H.264 chunks.
                for chunk in target.glob('chunk-*.mkv'):
                    chunk.unlink()
            update(jid, renderEngine=engine, message='Прямое кодирование Canvas → H.264' if direct else 'SVG/DOM: совместимый покадровый рендер')
            count = read(jid)['totalFrames']
            for start in range(0, count, CHUNK):
                checked(jid)
                output = target / f'chunk-{start:06d}.mkv'
                end = min(start + CHUNK, count)
                if output.exists():
                    update(jid, completedFrames=end)
                    rendered = end
                    started = time.monotonic()
                    continue
                if shutil.disk_usage(target).free < 1024 ** 3:
                    raise RuntimeError('Недостаточно диска для экспорта. Готовые фрагменты сохранены.')
                temp = output.with_suffix('.partial.mkv')
                if direct:
                    raw = target / 'chunk.h264'
                    try:
                        encoded = page.evaluate('(p) => window.encodeOfflineChunk(p)', {'start': start, 'end': end, 'fps': FPS})
                        checked(jid)
                        raw.write_bytes(base64.b64decode(encoded))
                        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-fflags', '+genpts', '-r', str(FPS),
                                        '-i', str(raw), '-c:v', 'copy', str(temp)], check=True, capture_output=True, timeout=60)
                        temp.replace(output)
                        update(jid, completedFrames=end)
                    finally:
                        raw.unlink(missing_ok=True)
                        temp.unlink(missing_ok=True)
                    continue
                with open(target / 'render.log', 'wb') as log:
                    encoder = subprocess.Popen(['ffmpeg', '-y', '-v', 'error', '-f', 'image2pipe', '-framerate', str(FPS),
                                                '-vcodec', 'png', '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'ultrafast',
                                                '-crf', '0', '-pix_fmt', 'yuv444p', str(temp)], stdin=subprocess.PIPE, stderr=log)
                    try:
                        for index in range(start, end):
                            checked(jid)
                            page.evaluate('(t) => window.renderOfflineFrame(t)', index / FPS)
                            encoder.stdin.write(page.screenshot(type='png', animations='allow', timeout=30000))
                            if index % 30 == 0:
                                update(jid, completedFrames=index + 1, message=f'Кадры {index + 1} / {count} · 1080p60')
                        encoder.stdin.close()
                        if encoder.wait(timeout=120):
                            raise RuntimeError('Ошибка кодирования кадров: ' + (target / 'render.log').read_text()[-1000:])
                        temp.replace(output)
                        update(jid, completedFrames=end)
                    finally:
                        if encoder.poll() is None:
                            encoder.kill()
                            encoder.wait()
                        temp.unlink(missing_ok=True)
        finally:
            browser.close()
