"""Скорость речи для всех реплик: от 1× до 2× с шагом 0,05 без смены высоты голоса (ffmpeg atempo).

Исходный звук Fish Audio хранится в voice_audio_original, ускоренный — в voice_audio,
поэтому плеер, таймлайн и экспорт получают уже ускоренную речь, а возврат к 1× не теряет качество.
"""
import json
import math
import subprocess
import tempfile
from pathlib import Path

MIN_SPEED, MAX_SPEED, STEP = 1.0, 2.0, 0.05


def normalize(value):
    try:
        speed = float(value)
    except (TypeError, ValueError):
        speed = math.nan
    steps = (speed - MIN_SPEED) / STEP if math.isfinite(speed) else math.nan
    if (isinstance(value, bool) or not MIN_SPEED - 1e-9 <= speed <= MAX_SPEED + 1e-9
            or abs(steps - round(steps)) > 1e-6):
        raise ValueError('Скорость речи: от 1× до 2× с шагом 0,05')
    return round(MIN_SPEED + round(steps) * STEP, 2)


def tempo(audio, speed):
    """Ускорить mp3 без изменения высоты голоса."""
    speed = normalize(speed)
    if speed == 1:
        return bytes(audio)
    with tempfile.TemporaryDirectory() as folder:
        src, dst = Path(folder) / 'in.mp3', Path(folder) / 'out.mp3'
        src.write_bytes(bytes(audio))
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(src), '-filter:a', f'atempo={speed:g}',
                        '-c:a', 'libmp3lame', '-q:a', '2', str(dst)], check=True, timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return dst.read_bytes()


def source(store, track_id):
    """Исходный (неускоренный) звук реплики."""
    row = (store.one('SELECT audio FROM voice_audio_original WHERE track_id=?', (track_id,))
           or store.one('SELECT audio FROM voice_audio WHERE track_id=?', (track_id,)))
    return bytes(row['audio']) if row else None


def write(store, track_id, original, audio):
    """Сохранить звук реплики: audio — то, что слышно, original — исходник Fish Audio."""
    store.x('INSERT OR REPLACE INTO voice_audio(track_id,audio) VALUES (?,?)', (track_id, audio))
    if bytes(audio) == bytes(original):
        store.x('DELETE FROM voice_audio_original WHERE track_id=?', (track_id,))
    else:
        store.x('INSERT OR REPLACE INTO voice_audio_original(track_id,audio) VALUES (?,?)', (track_id, original))
    store.x('UPDATE voicetracks SET bytes=? WHERE id=?', (len(audio), track_id))


def key(item, lang='ru'):
    """Русские значения — под id, английские — под «id:en» (как во всех словарях истории)."""
    return str(item) if lang == 'ru' else f'{item}:{lang}'


def stored(state, part, aid, lang='ru'):
    if aid:
        return float(state.get('voiceSpeeds', {}).get(key(aid, lang), 1))
    return float(state.get('speechDrafts', {}).get(key(part, lang), {}).get('speed', 1))


def change(api, sid, data, measure):
    """Применить скорость ко всем репликам выбранной части (озвучка сначала) или ролика."""
    speed = normalize(data.get('speed'))
    aid, part = data.get('animationId'), data.get('part')
    lang = data.get('lang') or 'ru'
    if lang not in ('ru', 'en'):
        raise ValueError('Неизвестный язык озвучки')
    if aid is not None and (isinstance(aid, bool) or not isinstance(aid, int)):
        raise ValueError('Некорректный ролик')
    if aid is None and (isinstance(part, bool) or not isinstance(part, int) or not 1 <= part <= 1000):
        raise ValueError('Выберите часть')
    with api.store.lock:
        row = api.story_row(sid)
        if not row:
            raise ValueError('Проект не найден')
        state = json.loads(row['settings_json'])
        if aid is not None:
            if not api.store.one('SELECT id FROM animations WHERE id=? AND story_id=?', (aid, sid)):
                raise ValueError('Ролик не найден')
            if any(state.get('speechSnapshots', {}).get(key(aid, item)) for item in ('ru', 'en')):
                raise ValueError('Ролик собран под готовую озвучку: меняйте скорость на шаге «Озвучка» — ролик подстроится сам')
            state.setdefault('voiceSpeeds', {})[key(aid, lang)] = speed
            ids = [r['id'] for r in api.store.q('SELECT id FROM voicetracks WHERE story_id=? AND anim_id=? AND ok=1 AND lang=?', (sid, aid, lang))]
        else:
            draft = state.setdefault('speechDrafts', {}).setdefault(key(part, lang), {'cues': [], 'assign': {}, 'tracks': {}})
            draft['speed'] = speed
            ids = [t['id'] for t in draft.get('tracks', {}).values()]
        api.store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?',
                    (json.dumps(state, ensure_ascii=False), api.now(), sid))
        sources = {tid: source(api.store, tid) for tid in ids}
    # ffmpeg работает вне блокировки базы.
    ready = {}
    for tid, original in sources.items():
        if original is None:
            continue
        audio = tempo(original, speed)
        ready[tid] = (original, audio, measure(audio) if aid is None else None)
    with api.store.lock:
        state = json.loads(api.story_row(sid)['settings_json'])
        if stored(state, part, aid, lang) != speed:
            return state, False  # пользователь уже выбрал другую скорость
        for tid, (original, audio, _) in ready.items():
            write(api.store, tid, original, audio)
        if aid is None:
            draft = state['speechDrafts'][key(part, lang)]
            for track in draft.get('tracks', {}).values():
                if track.get('id') in ready:
                    track['duration'] = ready[track['id']][2]
                    track['speed'] = speed
            api.store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?',
                        (json.dumps(state, ensure_ascii=False), api.now(), sid))
    return state, True
