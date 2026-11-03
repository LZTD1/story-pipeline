"""Project-local speech-first drafts and immutable animation audio snapshots."""
import hashlib
import json
import math
import subprocess
import tempfile

import speech_speed


def settings(api, sid):
    row = api.story_row(sid)
    if not row:
        raise ValueError('Проект не найден')
    return json.loads(row['settings_json'])


def save(api, sid, value):
    api.store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?',
                (json.dumps(value, ensure_ascii=False), api.now(), sid))


def fingerprint(draft):
    return hashlib.sha256(json.dumps({k: draft.get(k) for k in ('cues', 'assign', 'tracks')},
                                    sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def duration(audio):
    with tempfile.NamedTemporaryFile(suffix='.mp3', dir='/tmp/opencode') as file:
        file.write(audio)
        file.flush()
        result = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
                                         'format=duration', '-of', 'default=nw=1:nk=1', file.name], timeout=30)
    value = float(result)
    if not 0 < value < 3600:
        raise ValueError('Не удалось определить длительность озвучки')
    return value


def script_hash(body):
    return hashlib.sha256(' '.join(str(body or '').split()).encode()).hexdigest()[:16]


def cues_from_script(api, body):
    return [dict(key=f'c{i+1}', text=text, start=0, end=0) for i, text in enumerate(api.split_cues(body))]


def script_changed(api, sid, part, draft):
    """Сценарий части поменялся после того, как из него собрали реплики."""
    source = api.latest_final(sid, part)
    if not source or not draft.get('cues'):
        return False
    if draft.get('source'):
        return draft['source'] != script_hash(source['body'])
    # Старые черновики без отметки: сравниваем сам текст реплик со сценарием.
    flat = lambda items: ''.join(''.join(items).split())
    return flat(c['text'] for c in draft['cues']) != flat(api.split_cues(source['body']))


def snapshot(api, sid, part):
    state = settings(api, sid)
    draft = state.get('speechDrafts', {}).get(str(part), {})
    cues, elapsed, tracks = [], 0.0, []
    for cue in draft.get('cues', []):
        track = draft.get('tracks', {}).get(cue['key'], {})
        voice = draft.get('assign', {}).get(cue['key'])
        length = track.get('duration')
        if (track.get('text') != cue['text'] or track.get('voice') != voice or
                not isinstance(length, (int, float)) or not math.isfinite(length) or length <= 0):
            raise ValueError('Сначала озвучьте все актуальные реплики выбранной части')
        row = api.store.one('SELECT id FROM voicetracks WHERE id=? AND story_id=? AND part=? AND voice_id=? AND raw=? AND ok=1',
                            (track['id'], sid, part, voice, cue['text']))
        if not row:
            raise ValueError('Аудиодорожка не найдена. Повторите озвучку')
        end = elapsed + track['duration']
        cues.append(dict(key=cue['key'], text=cue['text'], start=round(elapsed, 6), end=round(end, 6)))
        tracks.append(dict(track, key=cue['key']))
        elapsed = end + 0.15
    if not cues:
        raise ValueError('Сначала подготовьте и озвучьте реплики')
    return dict(cues=cues, tracks=tracks, duration=round(elapsed + 0.35, 6), fingerprint=fingerprint(draft))


def attach(api, sid, aid, snapshot):
    """Copy audio bytes to the new animation; later draft edits cannot alter it."""
    state = settings(api, sid)
    assign = {}
    for track in snapshot['tracks']:
        row = api.store.one('SELECT * FROM voicetracks WHERE id=? AND story_id=?', (track['id'], sid))
        audio = api.store.one('SELECT audio FROM voice_audio WHERE track_id=?', (row['id'],))
        if not audio:
            raise ValueError('Аудио снимка не найдено')
        cur = api.store.x('INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at) VALUES (?,?,?,?,?,?,?,?,?,1,?)',
                          (sid, row['part'], aid, track['key'], row['voice_id'], row['model'], row['stressed'], row['raw'], row['bytes'], api.now()))
        api.store.x('INSERT INTO voice_audio(track_id,audio) VALUES (?,?)', (cur.lastrowid, audio['audio']))
        assign[track['key']] = track['voice']
    state.setdefault('voiceAssignments', {})[str(aid)] = assign
    state.setdefault('speechSnapshots', {})[str(aid)] = snapshot['fingerprint']
    save(api, sid, state)


def post(api, handler, sid, action, data):
    if action == 'workflow':
        mode = data.get('mode')
        if mode not in ('animation-first', 'voice-first'):
            raise ValueError('Неизвестный порядок этапов')
        with api.store.lock:
            state = settings(api, sid)
            state['workflowMode'] = mode
            save(api, sid, state)
        return handler.ok({'mode': mode})
    part = data.get('part')
    if isinstance(part, bool) or not isinstance(part, int) or not 1 <= part <= 1000:
        raise ValueError('Выберите часть')
    with api.store.lock:
        state = settings(api, sid)
        draft = state.setdefault('speechDrafts', {}).setdefault(str(part), {'cues': [], 'assign': {}, 'tracks': {}})
        if action == 'prepare':
            source = api.latest_final(sid, part)
            if not source:
                raise ValueError('Сначала утвердите сценарий этой части')
            if not draft['cues']:
                draft['cues'] = cues_from_script(api, source['body'])
                draft['source'] = script_hash(source['body'])
        elif action == 'reload':
            # Заново из утверждённого сценария: реплики пересобираются, вся озвучка части сбрасывается.
            source = api.latest_final(sid, part)
            if not source:
                raise ValueError('Сначала утвердите сценарий этой части')
            voices = set(draft['assign'].values())
            single = next(iter(voices)) if len(voices) == 1 and len(draft['assign']) >= len(draft['cues']) else None
            cues = cues_from_script(api, source['body'])
            if not cues:
                raise ValueError('В сценарии нет текста для реплик')
            draft.update(cues=cues, tracks={}, source=script_hash(source['body']),
                         assign={c['key']: single for c in cues} if single else {})
        elif action == 'split':
            new_cues, new_assign, new_tracks = [], {}, {}
            used = {c['key'] for c in draft['cues']}
            for cue in draft['cues']:
                parts = api.split_speech_chunk(cue['text'])
                for i, text in enumerate(parts):
                    key = cue['key'] if i == 0 else f'{cue["key"]}_split{i}'
                    if i:
                        while key in used:
                            key += '_1'
                        used.add(key)
                    new_cues.append(dict(key=key, text=text, start=0, end=0))
                    if cue['key'] in draft['assign']:
                        new_assign[key] = draft['assign'][cue['key']]
                    if len(parts) == 1 and cue['key'] in draft['tracks']:
                        new_tracks[key] = draft['tracks'][cue['key']]
            draft.update(cues=new_cues, assign=new_assign, tracks=new_tracks)
        elif action == 'save':
            cues, assign = data.get('cues'), data.get('assign')
            known = {row['id'] for row in api.store.q('SELECT id FROM voices')}
            if (not isinstance(cues, list) or not 1 <= len(cues) <= 1000 or
                    any(not isinstance(c, dict) or not isinstance(c.get('key'), str) or
                        not isinstance(c.get('text'), str) or not c['text'].strip() or len(c['text']) > 12000 for c in cues) or
                    len({c['key'] for c in cues}) != len(cues) or not isinstance(assign, dict) or
                    any(v not in known for v in assign.values())):
                raise ValueError('Некорректные реплики или голоса')
            draft['cues'] = [dict(key=c['key'], text=c['text'].strip(), start=0, end=0) for c in cues]
            draft['assign'] = assign
        elif action != 'tts':
            raise ValueError('Неизвестное действие')
        save(api, sid, state)
        captured = json.loads(json.dumps(draft))
    if action == 'tts':
        key = data.get('key')
        cue = next((c for c in captured['cues'] if c['key'] == key), None)
        voice = captured['assign'].get(key)
        if not cue or not voice:
            raise ValueError('Назначьте голос реплике')
        model = data.get('model') or api.get_settings()['fishModel']
        if model not in api.FISH_MODELS:
            raise ValueError('Выберите модель Fish Audio')
        speed = float(captured.get('speed', 1))
        original = api.call_fish_tts(cue['text'], voice, model)
        audio = speech_speed.tempo(original, speed)
        length = duration(audio)
        print(f'[{api.now()}] speech synthesized story={sid} part={part} cue={key} duration={length:.3f}s bytes={len(audio)} model={model}', flush=True)
        with api.store.lock:
            state = settings(api, sid)
            draft = state['speechDrafts'][str(part)]
            current = next((c for c in draft['cues'] if c['key'] == key), None)
            if current != cue or draft['assign'].get(key) != voice:
                raise ValueError('Реплика изменилась во время озвучки. Повторите генерацию')
            if float(draft.get('speed', 1)) != speed:
                raise ValueError('Скорость речи изменилась во время озвучки. Повторите генерацию')
            cur = api.store.x('INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at) VALUES (?,?,NULL,?,?,?,?,?,?,1,?)',
                              (sid, part, key, voice, model, cue['text'], cue['text'], len(audio), api.now()))
            speech_speed.write(api.store, cur.lastrowid, original, audio)
            draft['tracks'][key] = dict(id=cur.lastrowid, text=cue['text'], voice=voice, model=model, duration=length, speed=speed)
            save(api, sid, state)
    return handler.ok({'draft': draft, 'fingerprint': fingerprint(draft), 'scriptChanged': script_changed(api, sid, part, draft)})
