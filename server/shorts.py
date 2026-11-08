"""Правило YouTube Shorts и обрезка конца ролика. Общий модуль сервера и агента на ПК.

YouTube Shorts принимает вертикальные (или квадратные) ролики до 180 секунд. Если ролик
длиннее и пользователь согласился, в YouTube уходит копия без конца: видео без
перекодирования, звук с короткой затухающей концовкой. В TikTok всегда уходит исходник целиком.
Только стандартная библиотека; нужны ffmpeg и ffprobe в PATH.
"""
import json
import shutil
import subprocess
from pathlib import Path

SHORTS_MAX = 180.0   # YouTube Shorts: ролики до 3 минут
TRIM_MARGIN = 0.1    # запас на округление длительности контейнера
FADE = 0.4           # затухание звука в конце обрезанной копии, с


def clock(seconds):
    seconds = max(0, int(round(seconds)))
    return f'{seconds // 60}:{seconds % 60:02d}'


def shorts_plan(duration, limit=None):
    """Что уйдёт на каждую площадку. Shorts — до limit секунд, TikTok — всегда целиком."""
    limit = SHORTS_MAX if limit is None else float(limit)
    duration = float(duration)
    over = duration > limit + 1e-6
    return {'duration': duration, 'fits': not over, 'cut': max(0.0, duration - limit) if over else 0.0,
            'youtube': min(duration, limit - TRIM_MARGIN) if over else duration, 'tiktok': duration}


def probe_video(path):
    try:
        info = json.loads(subprocess.check_output(
            ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)], timeout=120))
    except (subprocess.SubprocessError, ValueError, OSError) as error:
        raise ValueError('Файл не похож на видео MP4') from error
    streams = info.get('streams') or []
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    if not video:
        raise ValueError('В файле нет видеодорожки')
    fmt = info.get('format') or {}
    if not any(name in (fmt.get('format_name') or '') for name in ('mp4', 'mov')):
        raise ValueError('Нужен файл MP4')
    duration = float(fmt.get('duration') or video.get('duration') or 0)
    if not duration > 0:
        raise ValueError('Не удалось определить длительность видео')
    width, height = int(video.get('width') or 0), int(video.get('height') or 0)
    rotation = 0
    for item in video.get('side_data_list') or []:
        rotation = int(float(item.get('rotation') or rotation))
    if abs(rotation) % 180 == 90:
        width, height = height, width
    return {'duration': round(duration, 3), 'width': width, 'height': height,
            'hasAudio': any(s.get('codec_type') == 'audio' for s in streams),
            'size': Path(path).stat().st_size}


def trim_end(source, output, seconds=None, fade=None, limit=None):
    """Копия без конца: первые seconds секунд. Видео не перекодируется, звук плавно затухает."""
    limit = SHORTS_MAX if limit is None else float(limit)
    meta = probe_video(source)
    seconds = float(limit - TRIM_MARGIN if seconds is None else seconds)
    if meta['duration'] <= seconds:
        shutil.copyfile(source, output)
        return probe_video(output)
    fade = min(FADE if fade is None else float(fade), seconds / 4)
    audio = ['-map', '0:a:0', '-af', f'afade=t=out:st={seconds - fade:.3f}:d={fade:.3f}',
             '-c:a', 'aac', '-b:a', '320k', '-ar', '48000'] if meta['hasAudio'] else []
    base = ['ffmpeg', '-y', '-v', 'error', '-i', str(source), '-map', '0:v:0', *audio, '-t', f'{seconds:.3f}']
    tail = ['-movflags', '+faststart', str(output)]
    try:
        subprocess.run([*base, '-c:v', 'copy', *tail], check=True, capture_output=True, timeout=900)
        result = probe_video(output)
        if result['duration'] <= limit:
            return result
    except (subprocess.SubprocessError, ValueError, OSError):
        pass
    # Запасной путь: перекодировать видео (если копирование потока не дало точной длины).
    subprocess.run([*base, '-c:v', 'libx264', '-preset', 'fast', '-crf', '17', '-pix_fmt', 'yuv420p', *tail],
                   check=True, capture_output=True, timeout=3600)
    result = probe_video(output)
    if result['duration'] > limit:
        raise RuntimeError(f'Не удалось обрезать ролик до {clock(limit)}')
    return result
